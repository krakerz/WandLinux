"""Decky Loader backend for WandLinux.

Bridges the Quick Access Menu frontend to the WandLinux Python package/CLI:
- Detects running Proton/umu games
- Checks setup & runtime health (WandLinux, WeMod build, protontricks, umu-run)
- Inspects, patches, and restores mscorlib.dll in a game's prefix
- Attaches WeMod into a running game as the logged-in desktop/Deck user
"""

from __future__ import annotations

import asyncio
import importlib
import importlib.util
import json
import math
import os
import pwd
import re
import shutil
import struct
import subprocess
import sys
from pathlib import Path
from typing import Any

_PLUGIN_DIR = Path(__file__).resolve().parent


def _load_updater():
    spec = importlib.util.spec_from_file_location(
        "wandlinux_decky_updater", _PLUGIN_DIR / "updater.py"
    )
    if spec is None or spec.loader is None:
        raise ImportError(f"Could not load updater from {_PLUGIN_DIR / 'updater.py'}")
    mod = importlib.util.module_from_spec(spec)
    sys.modules["wandlinux_decky_updater"] = mod
    spec.loader.exec_module(mod)
    return mod


_updater = _load_updater()

try:
    import decky  # type: ignore[import-not-found]
except ImportError:  # pragma: no cover - local unit tests
    decky = None


def _target_user() -> tuple[str, Path, int]:
    """Return (username, home_dir, uid) for the active Steam/Deck user."""
    user = getattr(decky, "DECKY_USER", None) or os.environ.get("SUDO_USER") or os.environ.get("USER") or ""
    home_env = getattr(decky, "DECKY_USER_HOME", None)
    if user:
        try:
            pw = pwd.getpwnam(user)
            return pw.pw_name, Path(home_env or pw.pw_dir), pw.pw_uid
        except KeyError:
            pass
    home = Path(home_env) if home_env else Path.home()
    return user or home.name, home, os.getuid()


def _ensure_wandlinux_importable(user_home: Path) -> bool:
    """Add likely WandLinux locations to sys.path and try importing wandlinux."""
    candidates = [
        Path(__file__).resolve().parent.parent,
        user_home / ".local/lib/wandlinux",
        Path("/usr/local/lib/wandlinux"),
    ]
    for cand in candidates:
        if (cand / "wandlinux" / "__init__.py").is_file() and str(cand) not in sys.path:
            sys.path.insert(0, str(cand))
    try:
        import wandlinux  # noqa: F401
        return True
    except ImportError:
        return False


def _find_wandlinux_bin(user_home: Path) -> str | None:
    """Locate the wandlinux executable (PATH or user ~/.local/bin)."""
    found = shutil.which("wandlinux")
    if found:
        return found
    for cand in (
        user_home / ".local/bin/wandlinux",
        Path(__file__).resolve().parent.parent / "bin/wandlinux",
        Path("/usr/local/bin/wandlinux"),
    ):
        if cand.is_file() and os.access(cand, os.X_OK):
            return str(cand)
    return None


_IGNORED_DISPLAY_PROCS = frozenset({
    "protontricks",
    "srt-bwrap",
    "pv-adverb",
    "srt-launcher-service",
})

_HELPER_EXES = frozenset({
    "explorer.exe",
    "services.exe",
    "winedevice.exe",
    "plugplay.exe",
    "svchost.exe",
    "rpcss.exe",
    "lsass.exe",
    "csrss.exe",
    "winlogon.exe",
    "smss.exe",
    "spoolsv.exe",
    "tabtip.exe",
    "conhost.exe",
    "start.exe",
    "wineboot.exe",
    "rundll32.exe",
    "steam.exe",
    "steamwebhelper.exe",
    "winemenubuilder.exe",
    "cmd.exe",
    "wemod.exe",
    "wemodauxiliaryservice.exe",
    "wand.exe",
    "squirrel.exe",
    "update.exe",
    "unitycrashhandler64.exe",
    "unitycrashhandler32.exe",
    "crashpad_handler.exe",
})


_GAME_DISPLAY_ENV = ("DISPLAY", "WAYLAND_DISPLAY", "XAUTHORITY")


def _running_game_env(appid: str = "", prefix_path: str = "") -> dict[str, str]:
    """Find display env vars (DISPLAY, WAYLAND_DISPLAY, XAUTHORITY) from the running game."""
    norm_pfx = prefix_path.rstrip("/") if prefix_path else ""
    try:
        entries = os.listdir("/proc")
    except OSError:
        return {}
    fallback_env: dict[str, str] = {}
    for pid in entries:
        if not pid.isdigit():
            continue
        try:
            raw = Path(f"/proc/{pid}/environ").read_bytes()
            cmd_raw = Path(f"/proc/{pid}/cmdline").read_bytes()
        except OSError:
            continue
        argv = [a.decode("utf-8", "ignore") for a in cmd_raw.split(b"\x00") if a]
        if not argv:
            continue
        proc_names = [a.replace("\\", "/").rsplit("/", 1)[-1].lower() for a in argv[:2]]
        if any(name in _IGNORED_DISPLAY_PROCS for name in proc_names):
            continue
        exe_name = proc_names[0]

        env_map: dict[str, str] = {}
        for item in raw.split(b"\x00"):
            if b"=" in item:
                k, v = item.split(b"=", 1)
                env_map[k.decode("utf-8", "ignore")] = v.decode("utf-8", "ignore")
        if not env_map.get("DISPLAY"):
            continue

        matched = False
        if appid and (
            env_map.get("SteamAppId") == appid
            or env_map.get("STEAM_COMPAT_APP_ID") == appid
        ):
            matched = True
        elif norm_pfx:
            compat = env_map.get("STEAM_COMPAT_DATA_PATH", "").rstrip("/")
            wine_pfx = env_map.get("WINEPREFIX", "").rstrip("/")
            if norm_pfx in (compat, f"{compat}/pfx", wine_pfx):
                matched = True
        if not matched:
            continue

        found = {k: env_map[k] for k in _GAME_DISPLAY_ENV if env_map.get(k)}
        if exe_name.endswith(".exe") and exe_name not in _HELPER_EXES:
            return found
        if not fallback_env:
            fallback_env = found
    return fallback_env


def _running_game_display(appid: str = "", prefix_path: str = "") -> str | None:
    """Find DISPLAY (e.g. :1 in gamescope) from the running game's /proc/*/environ."""
    return _running_game_env(appid, prefix_path).get("DISPLAY")


_PASS_ENV = (
    "HOME",
    "XDG_DATA_HOME",
    "XDG_RUNTIME_DIR",
    "DBUS_SESSION_BUS_ADDRESS",
    "DISPLAY",
    "WAYLAND_DISPLAY",
    "XAUTHORITY",
    "STEAM_COMPAT_DATA_PATH",
    "STEAM_COMPAT_CLIENT_INSTALL_PATH",
)


def _as_user_cmd(user: str, uid: int, cmd: list[str], env: dict[str, str]) -> list[str]:
    """Wrap cmd with runuser when running as root, preserving session env vars."""
    if os.geteuid() == 0 and user and os.getuid() != uid:
        assignments = [f"{k}={env[k]}" for k in _PASS_ENV if env.get(k)]
        if assignments:
            return ["runuser", "-u", user, "--", "env", *assignments, *cmd]
        return ["runuser", "-u", user, "--", *cmd]
    return cmd


_ATTACH_NOISE_PREFIXES = (
    "protontricks (warning):",
    "pressure-vessel-wrap",
    "fontconfig error:",
    "[1/4]",
    "[2/4]",
    "[3/4]",
    "[4/4]",
    "mscorlib [",
    "shared login:",
    "window bounds:",
    "steam libraries:",
    "auto-quit:",
    "umu:",
)

_SPECIFIC_ERROR_RE = re.compile(
    r"(?:^protontricks \(error\):|^\w*error:|wine client error:|permission denied|not found|no such file|cannot find)",
    re.IGNORECASE,
)


def _summarize_attach_error(output: str) -> str:
    """Pick the most informative error line for Steam's single-line toast."""
    lines = [line.strip() for line in output.splitlines() if line.strip()]
    if not lines:
        return ""
    specific = next(
        (
            line
            for line in reversed(lines)
            if not line.lower().startswith("error: wemod exited immediately")
            and not line.lower().startswith(_ATTACH_NOISE_PREFIXES)
            and _SPECIFIC_ERROR_RE.search(line)
        ),
        None,
    )
    if specific:
        return specific
    error_lines = [line for line in lines if line.lower().startswith("error:")]
    if error_lines:
        return error_lines[-1]
    meaningful = [
        line for line in lines if not line.lower().startswith(_ATTACH_NOISE_PREFIXES)
    ]
    return meaningful[-1] if meaningful else lines[-1]


def _user_env(user_home: Path, uid: int) -> dict[str, str]:
    """Environment dict pointing HOME/XDG/display vars at the real user session."""
    env = os.environ.copy()
    # Decky Loader is a PyInstaller binary: its LD_LIBRARY_PATH points at bundled
    # libraries. Host programs must not load those (a system python3 of the same
    # minor version picks up the bundled libpython and dies on startup).
    # PyInstaller keeps the pre-launch value, if any, in LD_LIBRARY_PATH_ORIG.
    env.pop("LD_LIBRARY_PATH", None)
    orig_lib_path = env.pop("LD_LIBRARY_PATH_ORIG", None)
    if orig_lib_path:
        env["LD_LIBRARY_PATH"] = orig_lib_path
    env["HOME"] = str(user_home)
    env.setdefault("XDG_DATA_HOME", str(user_home / ".local/share"))
    env.setdefault("XDG_RUNTIME_DIR", f"/run/user/{uid}")
    if "DBUS_SESSION_BUS_ADDRESS" not in env:
        bus = Path(env["XDG_RUNTIME_DIR"]) / "bus"
        if bus.exists():
            env["DBUS_SESSION_BUS_ADDRESS"] = f"unix:path={bus}"
    if not env.get("WAYLAND_DISPLAY"):
        runtime = Path(env["XDG_RUNTIME_DIR"])
        for candidate in ("gamescope-0", "wayland-0", "wayland-1"):
            if (runtime / candidate).is_socket():
                env["WAYLAND_DISPLAY"] = candidate
                break
    if not env.get("DISPLAY"):
        # Common gamescope / Xorg defaults on SteamOS
        if Path("/tmp/.X11-unix/X0").exists():
            env["DISPLAY"] = ":0"
        elif Path("/tmp/.X11-unix/X1").exists():
            env["DISPLAY"] = ":1"
    return env


def _init_proton_prefix(
    compat: Path,
    proton_dir: Path,
    steam_root: Path,
    user: str,
    user_home: Path,
    uid: int,
) -> tuple[bool, str]:
    """Initialize a Proton prefix by running `proton run cmd /c exit`."""
    proton_bin = proton_dir / "proton"
    if not proton_bin.is_file():
        return False, f"proton script not found in {proton_dir}"

    env = _user_env(user_home, uid)
    env["STEAM_COMPAT_DATA_PATH"] = str(compat)
    env["STEAM_COMPAT_CLIENT_INSTALL_PATH"] = str(steam_root)
    run_cmd = _as_user_cmd(user, uid, [str(proton_bin), "run", "cmd", "/c", "exit"], env)

    log_path = user_home / ".local/state/wandlinux/decky-init-prefix.log"
    try:
        _mkdir_as_user(log_path.parent, user, uid)
        with log_path.open("w", encoding="utf-8", errors="replace") as log_f:
            if os.geteuid() == 0 and uid != 0:
                os.fchown(log_f.fileno(), uid, _user_gid(user, uid))
            proc = subprocess.run(
                run_cmd,
                env=env,
                stdin=subprocess.DEVNULL,
                stdout=log_f,
                stderr=subprocess.STDOUT,
                timeout=120,
                check=False,
            )
    except (OSError, subprocess.TimeoutExpired) as e:
        return False, str(e)

    if proc.returncode == 0 and (compat / "pfx" / "drive_c").is_dir():
        return True, ""

    output = ""
    try:
        output = log_path.read_text(encoding="utf-8", errors="replace").strip()
        if len(output) > 500:
            output = output[-500:]
    except OSError:
        pass
    return False, output or f"proton exited {proc.returncode}"


def _plugin_version() -> str | None:
    try:
        pkg = json.loads((Path(__file__).resolve().parent / "package.json").read_text())
        ver = pkg.get("version")
        return str(ver) if ver else None
    except Exception:  # noqa: BLE001
        return None


def _find_shortcut_by_exe(steam_root: Path, exe_path: str) -> int | None:
    """Return the 32-bit shortcut AppID whose Exe in shortcuts.vdf matches exe_path."""
    target = exe_path.strip().strip('"')
    if not target:
        return None
    userdata = steam_root / "userdata"
    if not userdata.is_dir():
        return None
    for vdf in userdata.glob("*/config/shortcuts.vdf"):
        try:
            data = vdf.read_bytes()
        except OSError:
            continue
        # Each shortcut entry starts with \x00<index>\x00 and holds \x02appid\x00<4B> and \x01Exe\x00<str>\x00.
        appids = [(m.start(), struct.unpack("<I", m.group(1))[0]) for m in re.finditer(rb"\x02appid\x00([\x00-\xff]{4})", data)]
        for idx, (pos, appid) in enumerate(appids):
            end = appids[idx + 1][0] if idx + 1 < len(appids) else len(data)
            chunk = data[pos:end]
            m = re.search(rb"\x01[Ee]xe\x00([^\x00]+)\x00", chunk)
            if m:
                exe = m.group(1).decode("utf-8", "ignore").strip().strip('"')
                if exe == target:
                    return appid
    return None


def _inspect_mscorlib(pfx: Path) -> dict[str, Any]:
    """Inspect mscorlib.dll status in pfx without modifying files."""
    from wandlinux import patch

    for target in patch.target_files(pfx):
        if not target.is_file():
            continue
        try:
            data = target.read_bytes()
            ver = patch.read_version(data)
            ok = patch.version_ok(ver)
            has_bak = patch._find_backup(target) is not None  # noqa: SLF001
            return {
                "status": "patched" if ok else "unpatched",
                "version": patch.fmt_version(ver),
                "has_backup": has_bak,
                "path": str(target),
            }
        except (patch.PatchError, OSError) as e:
            return {
                "status": "error",
                "version": "",
                "has_backup": False,
                "path": str(target),
                "error": str(e),
            }
    return {"status": "missing", "version": "", "has_backup": False, "path": ""}


def _is_custom_prefix_path(prefix_path: str) -> bool:
    return bool(prefix_path) and "/compatdata/" not in prefix_path.replace("\\", "/")


def _resolve_prefix(appid: str = "", prefix_path: str = "", steam_root: Path | None = None) -> Path:
    from wandlinux import prefix

    if _is_custom_prefix_path(prefix_path):
        return prefix.resolve_wine_prefix(prefix_path)
    if appid:
        return prefix.find_prefix(appid, steam_root, prefix_path or None)
    if prefix_path:
        return prefix.resolve_wine_prefix(prefix_path)
    raise prefix.PrefixError("appid or prefix_path is required")


_WAND_VERSION_RE = re.compile(r'^__version__\s*=\s*["\']([^"\']+)["\']', re.MULTILINE)


def _read_installed_wandlinux_version(user_home: Path) -> str | None:
    init_file = user_home / ".local/lib/wandlinux/wandlinux/__init__.py"
    if init_file.is_file():
        try:
            text = init_file.read_text(encoding="utf-8", errors="replace")
            m = _WAND_VERSION_RE.search(text)
            if m:
                return m.group(1).strip()
        except OSError:
            pass
    if _ensure_wandlinux_importable(user_home):
        try:
            import wandlinux

            ver = getattr(wandlinux, "__version__", None)
            return str(ver) if ver else None
        except ImportError:
            return None
    return None


def _wandlinux_install_info(user_home: Path) -> tuple[str | None, bool]:
    local_init = user_home / ".local/lib/wandlinux/wandlinux/__init__.py"
    bin_path = _find_wandlinux_bin(user_home)
    can_update = local_init.is_file() or bin_path is None
    return _read_installed_wandlinux_version(user_home), can_update


def _config_path(user_home: Path, uid: int) -> Path:
    env = _user_env(user_home, uid)
    xdg_cfg = env.get("XDG_CONFIG_HOME")
    base = Path(xdg_cfg).expanduser() if xdg_cfg else user_home / ".config"
    return base / "wandlinux" / "config.json"


def _read_config(user_home: Path, uid: int) -> dict[str, Any]:
    cfg = _config_path(user_home, uid)
    if not cfg.is_file():
        return {}
    try:
        data = json.loads(cfg.read_text(encoding="utf-8", errors="replace"))
        return data if isinstance(data, dict) else {}
    except (OSError, json.JSONDecodeError):
        return {}


def _user_gid(user: str, uid: int) -> int:
    if user:
        try:
            return pwd.getpwnam(user).pw_gid
        except KeyError:
            pass
    return uid


def _chown_path(path: Path, uid: int, gid: int) -> None:
    if os.geteuid() != 0 or uid == 0:
        return
    try:
        os.chown(path, uid, gid, follow_symlinks=False)
    except OSError:
        pass


def _missing_dirs(path: Path) -> list[Path]:
    missing: list[Path] = []
    cur = path
    while not cur.exists():
        missing.append(cur)
        parent = cur.parent
        if parent == cur:
            break
        cur = parent
    return missing


def _chown_created(missing: list[Path], uid: int, gid: int) -> None:
    if os.geteuid() != 0 or uid == 0 or not missing:
        return
    for created in reversed(missing):
        if created.exists():
            _chown_path(created, uid, gid)


def _mkdir_as_user(path: Path, user: str, uid: int) -> None:
    missing = _missing_dirs(path)
    path.mkdir(parents=True, exist_ok=True)
    if os.geteuid() == 0 and uid != 0 and missing:
        _chown_created(missing, uid, _user_gid(user, uid))


def _chown_patch_results(results: list[Any], user: str, uid: int) -> None:
    if os.geteuid() != 0 or uid == 0:
        return
    gid = _user_gid(user, uid)
    from wandlinux import patch

    for r in results:
        p = Path(r.path)
        _chown_path(p, uid, gid)
        bak = p.with_name(p.name + patch.BACKUP_SUFFIX)
        if bak.exists():
            _chown_path(bak, uid, gid)


def _write_config(user: str, user_home: Path, uid: int, data: dict[str, Any]) -> None:
    cfg = _config_path(user_home, uid)
    _mkdir_as_user(cfg.parent, user, uid)
    cfg.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    gid = _user_gid(user, uid)
    _chown_path(cfg.parent, uid, gid)
    _chown_path(cfg, uid, gid)


def _chown_tree(root: Path, uid: int, gid: int) -> None:
    if os.geteuid() != 0 or uid == 0:
        return
    for dirpath, dirnames, filenames in os.walk(root):
        _chown_path(Path(dirpath), uid, gid)
        for name in dirnames:
            _chown_path(Path(dirpath, name), uid, gid)
        for name in filenames:
            _chown_path(Path(dirpath, name), uid, gid)


class Plugin:
    def __init__(self) -> None:
        self._update: dict[str, Any] = {
            "latest": None,
            "decky_available": False,
            "decky_download_url": None,
            "decky_digest": None,
            "wandlinux_available": False,
            "wandlinux_download_url": None,
            "wandlinux_digest": None,
            "installed_decky_version": None,
            "installed_wandlinux_version": None,
            "error": None,
            "release_url": None,
            "release_notes": None,
        }
        self._local_notes_ver, self._local_notes = _updater.local_changelog(_PLUGIN_DIR)

    async def _main(self):
        _, user_home, uid = _target_user()
        _ensure_wandlinux_importable(user_home)
        _updater.clean_up_previous(_PLUGIN_DIR, user_home)
        cfg = _read_config(user_home, uid)
        raw_check = cfg.get("check_updates")
        check_enabled = raw_check if isinstance(raw_check, bool) else True
        if check_enabled:
            asyncio.create_task(asyncio.to_thread(self._check_update_sync, True))
        if decky:
            decky.logger.info("WandLinux Decky plugin loaded")

    async def _unload(self):
        if decky:
            decky.logger.info("WandLinux Decky plugin unloaded")

    async def health_check(self) -> dict[str, Any]:
        user, user_home, uid = _target_user()
        importable = _ensure_wandlinux_importable(user_home)
        bin_path = _find_wandlinux_bin(user_home)

        wemod_info: dict[str, Any] = {
            "ok": False,
            "name": None,
            "flavor": None,
            "supported": False,
            "path": None,
            "error": None,
        }
        steam_root: str | None = None
        wand_version: str | None = None

        if importable:
            import wandlinux
            from wandlinux import extract, prefix

            wand_version = getattr(wandlinux, "__version__", None)
            prev_xdg = os.environ.get("XDG_DATA_HOME")
            prev_home = os.environ.get("HOME")
            try:
                os.environ["HOME"] = str(user_home)
                os.environ["XDG_DATA_HOME"] = str(user_home / ".local/share")
                try:
                    shared = extract.find_shared_dir()
                    if not extract.is_populated(shared):
                        raise extract.ExtractError(f"WeMod not set up at {shared}")
                    flavor = extract.detect_flavor(shared)
                    wemod_info = {
                        "ok": True,
                        "name": shared.name,
                        "flavor": flavor,
                        "supported": flavor == "wemod",
                        "path": str(shared),
                        "error": None,
                    }
                except extract.ExtractError as e:
                    wemod_info["error"] = str(e)
                try:
                    steam_root = str(prefix.find_steam_root())
                except prefix.PrefixError:
                    steam_root = None
            finally:
                if prev_xdg is None:
                    os.environ.pop("XDG_DATA_HOME", None)
                else:
                    os.environ["XDG_DATA_HOME"] = prev_xdg
                if prev_home is None:
                    os.environ.pop("HOME", None)
                else:
                    os.environ["HOME"] = prev_home

        protontricks = shutil.which("protontricks-launch") or (
            str(user_home / ".local/bin/protontricks-launch")
            if (user_home / ".local/bin/protontricks-launch").is_file()
            else None
        )
        protontricks_source: str | None = None
        if protontricks:
            protontricks_source = "native"
            if importable:
                from wandlinux import launch

                if launch._is_flatpak_wrapper(protontricks):  # noqa: SLF001
                    protontricks_source = "flatpak"
        if not protontricks and shutil.which("flatpak"):
            fp_env = _user_env(user_home, uid)
            fp_cmd = _as_user_cmd(
                user, uid, ["flatpak", "info", "com.github.Matoking.protontricks"], fp_env
            )
            try:
                fp_res = subprocess.run(
                    fp_cmd,
                    env=fp_env,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    timeout=5,
                    check=False,
                )
                if fp_res.returncode == 0:
                    protontricks = "flatpak:com.github.Matoking.protontricks"
                    protontricks_source = "flatpak"
            except (OSError, subprocess.SubprocessError):
                pass
        umu_run = shutil.which("umu-run") or (
            str(user_home / ".local/bin/umu-run")
            if (user_home / ".local/bin/umu-run").is_file()
            else None
        )

        return {
            "user": user,
            "user_home": str(user_home),
            "uid": uid,
            "plugin_version": _plugin_version(),
            "standalone_prefix": str(user_home / ".local/share/wandlinux/prefix"),
            "wandlinux": {
                "ok": importable,
                "version": _read_installed_wandlinux_version(user_home) or wand_version,
                "bin": bin_path,
            },
            "wemod": wemod_info,
            "protontricks": protontricks,
            "protontricks_source": protontricks_source,
            "umu_run": umu_run,
            "steam_root": steam_root,
        }

    async def get_running_games(self) -> list[dict[str, Any]]:
        _, user_home, _ = _target_user()
        if not _ensure_wandlinux_importable(user_home):
            return []
        from wandlinux import prefix, targets

        prev_home = os.environ.get("HOME")
        try:
            os.environ["HOME"] = str(user_home)
            try:
                steam_root = prefix.find_steam_root()
            except prefix.PrefixError:
                steam_root = None
            running = targets.running_targets(steam_root=steam_root)
            out = []
            for t in running:
                out.append(
                    {
                        "name": t.name,
                        "kind": t.kind,
                        "appid": t.appid or "",
                        "prefix": str(t.prefix),
                        "wemod_running": t.wemod_running,
                        "exes": list(t.exes),
                        "mscorlib": _inspect_mscorlib(t.prefix),
                    }
                )
            return out
        finally:
            if prev_home is None:
                os.environ.pop("HOME", None)
            else:
                os.environ["HOME"] = prev_home

    async def get_prefix_status(self, appid: str = "", prefix_path: str = "") -> dict[str, Any]:
        _, user_home, _ = _target_user()
        if not _ensure_wandlinux_importable(user_home):
            return {"ok": False, "error": "wandlinux package not found"}
        prev_home = os.environ.get("HOME")
        try:
            os.environ["HOME"] = str(user_home)
            pfx = _resolve_prefix(appid, prefix_path)
            return {"ok": True, "prefix": str(pfx), "mscorlib": _inspect_mscorlib(pfx)}
        except Exception as e:  # noqa: BLE001
            return {"ok": False, "error": str(e)}
        finally:
            if prev_home is None:
                os.environ.pop("HOME", None)
            else:
                os.environ["HOME"] = prev_home

    async def patch_game(self, appid: str = "", prefix_path: str = "") -> dict[str, Any]:
        return await self._toggle_patch(appid, prefix_path, undo=False)

    async def unpatch_game(self, appid: str = "", prefix_path: str = "") -> dict[str, Any]:
        return await self._toggle_patch(appid, prefix_path, undo=True)

    async def _toggle_patch(self, appid: str, prefix_path: str, undo: bool) -> dict[str, Any]:
        user, user_home, uid = _target_user()
        if not _ensure_wandlinux_importable(user_home):
            return {"ok": False, "error": "wandlinux package not found"}
        from wandlinux import patch

        prev_home = os.environ.get("HOME")
        try:
            os.environ["HOME"] = str(user_home)
            pfx = _resolve_prefix(appid, prefix_path)
            fn = patch.unpatch_prefix if undo else patch.patch_prefix
            results = fn(pfx, dry_run=False)
            _chown_patch_results(results, user, uid)
            ok = any(r.status in ("patched", "already-ok", "restored") for r in results)
            return {
                "ok": ok,
                "results": [
                    {"path": str(r.path), "status": r.status, "message": r.message}
                    for r in results
                ],
                "mscorlib": _inspect_mscorlib(pfx),
            }
        except Exception as e:  # noqa: BLE001
            return {"ok": False, "error": str(e)}
        finally:
            if prev_home is None:
                os.environ.pop("HOME", None)
            else:
                os.environ["HOME"] = prev_home

    async def attach_game(
        self,
        appid: str = "",
        prefix_path: str = "",
        game_exe: str = "",
        shared_login: bool = True,
        autoquit: bool = True,
    ) -> dict[str, Any]:
        user, user_home, uid = _target_user()
        bin_path = _find_wandlinux_bin(user_home)
        if bin_path:
            cmd = [bin_path, "attach"]
        elif _ensure_wandlinux_importable(user_home):
            cmd = [sys.executable, "-m", "wandlinux", "attach"]
        else:
            return {"ok": False, "error": "wandlinux CLI not found"}

        use_prefix = _is_custom_prefix_path(prefix_path) or not appid
        if _is_custom_prefix_path(prefix_path):
            cmd += ["--prefix", str(prefix_path)]
        elif appid:
            cmd += ["--appid", str(appid)]
        elif prefix_path:
            cmd += ["--prefix", str(prefix_path)]
        else:
            return {"ok": False, "error": "appid or prefix_path is required"}

        if game_exe and use_prefix:
            cmd += ["--game-exe", game_exe]
        if not shared_login:
            cmd.append("--no-shared-login")
        if not autoquit:
            cmd.append("--no-autoquit")

        env = _user_env(user_home, uid)
        game_env = _running_game_env(str(appid), str(prefix_path))
        for key in _GAME_DISPLAY_ENV:
            if game_env.get(key):
                env[key] = game_env[key]
        run_cmd = _as_user_cmd(user, uid, cmd, env)

        log_dir = user_home / ".local/state/wandlinux"
        log_path: Path | None = None
        try:
            _mkdir_as_user(log_dir, user, uid)
            log_path = log_dir / "decky-attach.log"
            try:
                if log_path.is_file() and log_path.stat().st_size > 0:
                    os.replace(log_path, log_dir / "decky-attach.prev.log")
            except OSError:
                pass
            with log_path.open("w+", encoding="utf-8", errors="replace") as log_f:
                if os.geteuid() == 0 and uid != 0:
                    os.fchown(log_f.fileno(), uid, _user_gid(user, uid))
                proc = subprocess.run(
                    run_cmd,
                    env=env,
                    stdin=subprocess.DEVNULL,
                    stdout=log_f,
                    stderr=subprocess.STDOUT,
                    timeout=30,
                )
                log_f.seek(0)
                output = log_f.read().strip()
            return {
                "ok": proc.returncode == 0,
                "returncode": proc.returncode,
                "stdout": output,
                "stderr": "" if proc.returncode == 0 else _summarize_attach_error(output),
                "log": str(log_path),
            }
        except Exception as e:  # noqa: BLE001
            return {"ok": False, "error": str(e)}

    async def stop_wemod(self) -> dict[str, Any]:
        user, user_home, uid = _target_user()
        bin_path = _find_wandlinux_bin(user_home)
        if bin_path:
            cmd = [bin_path, "stop"]
        elif _ensure_wandlinux_importable(user_home):
            cmd = [sys.executable, "-m", "wandlinux", "stop"]
        else:
            return {"ok": False, "error": "wandlinux CLI not found"}

        env = _user_env(user_home, uid)
        run_cmd = _as_user_cmd(user, uid, cmd, env)
        try:
            proc = subprocess.run(
                run_cmd,
                env=env,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                timeout=15,
            )
            output = (proc.stdout or "").strip()
            return {
                "ok": proc.returncode == 0,
                "returncode": proc.returncode,
                "stdout": output,
                "stderr": "" if proc.returncode == 0 else _summarize_attach_error(output),
            }
        except Exception as e:  # noqa: BLE001
            return {"ok": False, "error": str(e)}

    async def export_diagnostics(self, appid: str = "") -> dict[str, Any]:
        user, user_home, uid = _target_user()
        bin_path = _find_wandlinux_bin(user_home)
        if bin_path:
            cmd = [bin_path, "diag"]
        elif _ensure_wandlinux_importable(user_home):
            cmd = [sys.executable, "-m", "wandlinux", "diag"]
        else:
            return {"ok": False, "error": "wandlinux CLI not found"}

        if appid:
            cmd += ["--appid", str(appid)]

        env = _user_env(user_home, uid)
        if appid:
            game_env = _running_game_env(str(appid))
            for key in _GAME_DISPLAY_ENV:
                if game_env.get(key):
                    env[key] = game_env[key]
        run_cmd = _as_user_cmd(user, uid, cmd, env)
        try:
            proc = subprocess.run(
                run_cmd,
                env=env,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                timeout=30,
            )
            output = (proc.stdout or "").strip()
            bundle_path = ""
            if proc.returncode == 0 and output:
                prefix_str = "debug bundle saved: "
                for line in output.splitlines():
                    if line.startswith(prefix_str):
                        bundle_path = line[len(prefix_str) :].strip()
                        break
                if not bundle_path:
                    bundle_path = output.splitlines()[-1].strip()
            return {
                "ok": proc.returncode == 0,
                "returncode": proc.returncode,
                "path": bundle_path,
                "stdout": output,
                "stderr": "" if proc.returncode == 0 else _summarize_attach_error(output),
            }
        except Exception as e:  # noqa: BLE001
            return {"ok": False, "error": str(e)}

    async def find_wemod_shortcut(self, exe_path: str = "") -> dict[str, Any]:
        """Look up an existing Steam shortcut matching exe_path in shortcuts.vdf."""
        _, user_home, _ = _target_user()
        if not _ensure_wandlinux_importable(user_home):
            return {"appid": None}
        from wandlinux import prefix

        prev_home = os.environ.get("HOME")
        os.environ["HOME"] = str(user_home)
        try:
            steam_root = prefix.find_steam_root()
            appid = _find_shortcut_by_exe(steam_root, exe_path)
            return {"appid": appid}
        except Exception:  # noqa: BLE001
            return {"appid": None}
        finally:
            if prev_home is None:
                os.environ.pop("HOME", None)
            else:
                os.environ["HOME"] = prev_home

    async def prepare_prefix(
        self,
        appid: str = "",
        prefix_path: str = "",
        shared_login: bool = True,
    ) -> dict[str, Any]:
        """Auto-patch mscorlib.dll and link shared login for a game or standalone prefix."""
        user, user_home, uid = _target_user()
        if not _ensure_wandlinux_importable(user_home):
            return {"ok": False, "error": "wandlinux package not importable"}
        from wandlinux import extract, patch, prefix, userdata

        prev_home = os.environ.get("HOME")
        prev_xdg = os.environ.get("XDG_DATA_HOME")
        os.environ["HOME"] = str(user_home)
        os.environ["XDG_DATA_HOME"] = str(user_home / ".local/share")
        try:
            default_tool: str | None = None
            default_proton: Path | None = None
            if not appid and not prefix_path:
                compat = user_home / ".local/share/wandlinux/prefix"
                _mkdir_as_user(compat, user, uid)
                pfx = compat / "pfx"
                steam_root: Path | None = None
                try:
                    steam_root = prefix.find_steam_root()
                except prefix.PrefixError:
                    steam_root = None
                if steam_root is not None:
                    default_tool, default_proton = prefix.default_steam_compat_tool(
                        steam_root
                    )
                if not (pfx / "drive_c").is_dir():
                    if default_proton and steam_root:
                        ok_init, err = _init_proton_prefix(
                            compat, default_proton, steam_root, user, user_home, uid
                        )
                        if not ok_init:
                            return {
                                "ok": False,
                                "error": f"Failed to initialize standalone prefix: {err}",
                                "compatdata": str(compat),
                                "prefix": str(pfx),
                                "initialized": False,
                                "proton_tool_name": default_tool,
                                "proton_name": default_proton.name,
                            }
                    else:
                        return {
                            "ok": True,
                            "compatdata": str(compat),
                            "prefix": str(pfx),
                            "initialized": False,
                            "proton_tool_name": default_tool,
                            "proton_name": None,
                            "mscorlib": None,
                        }
            else:
                pfx = _resolve_prefix(appid, prefix_path)

            results = patch.patch_prefix(pfx, dry_run=False)
            _chown_patch_results(results, user, uid)
            ok = any(r.status in ("patched", "already-ok") for r in results)
            if shared_login:
                app_dir = "WeMod"
                try:
                    shared = extract.find_shared_dir()
                    if extract.detect_flavor(shared) == "wand":
                        app_dir = "Wand"
                except extract.ExtractError:
                    pass
                is_root = os.geteuid() == 0 and uid != 0
                shared_dir = userdata.shared_userdata_dir(app_dir)
                roaming_list = userdata.roaming_dirs(pfx)
                missing_shared_parent = _missing_dirs(shared_dir.parent) if is_root else []
                missing_roaming = (
                    _missing_dirs(roaming_list[0]) if is_root and roaming_list else []
                )
                userdata.link_userdata(pfx, dry_run=False, app_dir=app_dir)
                if is_root:
                    gid = _user_gid(user, uid)
                    _chown_created(missing_shared_parent, uid, gid)
                    _chown_created(missing_roaming, uid, gid)
                    _chown_tree(shared_dir, uid, gid)
                    for roaming in roaming_list:
                        _chown_path(roaming, uid, gid)
                        _chown_path(roaming / app_dir, uid, gid)
            lib_vdf = pfx / "drive_c/Program Files (x86)/Steam/steamapps/libraryfolders.vdf"
            is_root = os.geteuid() == 0 and uid != 0
            missing_steamapps = _missing_dirs(lib_vdf.parent) if is_root else []
            prefix.sync_library_folders(pfx, dry_run=False)
            if is_root:
                gid = _user_gid(user, uid)
                _chown_created(missing_steamapps, uid, gid)
                _chown_path(lib_vdf, uid, gid)
            compat = pfx.parent if pfx.name == "pfx" else pfx
            proton_dir = prefix.proton_for_prefix(pfx)
            proton_name = (
                proton_dir.name
                if proton_dir
                else (default_proton.name if default_proton else None)
            )
            return {
                "ok": ok,
                "compatdata": str(compat),
                "prefix": str(pfx),
                "initialized": True,
                "proton_tool_name": default_tool,
                "proton_name": proton_name,
                "mscorlib": _inspect_mscorlib(pfx),
            }
        except Exception as e:  # noqa: BLE001
            return {"ok": False, "error": str(e)}
        finally:
            if prev_home is None:
                os.environ.pop("HOME", None)
            else:
                os.environ["HOME"] = prev_home
            if prev_xdg is None:
                os.environ.pop("XDG_DATA_HOME", None)
            else:
                os.environ["XDG_DATA_HOME"] = prev_xdg

    async def get_launch_option(self) -> dict[str, str]:
        _, user_home, _ = _target_user()
        wrapper = user_home / ".wandlinux"
        if wrapper.is_file() and os.access(wrapper, os.X_OK):
            return {"command": "~/.wandlinux %command%"}
        bin_path = _find_wandlinux_bin(user_home) or "wandlinux"
        return {"command": f"{bin_path} steam -- %command%"}

    async def get_settings(self) -> dict[str, Any]:
        _, user_home, uid = _target_user()
        data = _read_config(user_home, uid)
        delay: int | float = 5
        raw = data.get("launch_delay")
        if isinstance(raw, (int, float)) and not isinstance(raw, bool) and math.isfinite(raw):
            clamped = max(0.0, min(60.0, float(raw)))
            delay = int(clamped) if clamped.is_integer() else clamped
        raw_check = data.get("check_updates")
        check_updates = raw_check if isinstance(raw_check, bool) else True
        return {"ok": True, "launch_delay": delay, "check_updates": check_updates}

    async def set_launch_delay(self, seconds: float = 5) -> dict[str, Any]:
        user, user_home, uid = _target_user()
        try:
            raw_val = float(seconds)
        except (TypeError, ValueError):
            raw_val = 5.0
        if not math.isfinite(raw_val):
            raw_val = 5.0
        clamped = max(0.0, min(30.0, raw_val))
        val: int | float = int(clamped) if clamped.is_integer() else clamped

        data = _read_config(user_home, uid)
        data["launch_delay"] = val

        try:
            _write_config(user, user_home, uid, data)
        except OSError as e:
            return {"ok": False, "error": str(e)}
        return {"ok": True, "launch_delay": val}

    async def set_check_updates(self, enabled: bool = True) -> dict[str, Any]:
        user, user_home, uid = _target_user()
        val = bool(enabled)
        data = _read_config(user_home, uid)
        data["check_updates"] = val
        try:
            _write_config(user, user_home, uid, data)
        except OSError as e:
            return {"ok": False, "error": str(e)}
        return {"ok": True, "check_updates": val}

    def _update_state(self, user_home: Path, uid: int | None = None) -> dict[str, Any]:
        if uid is None:
            uid = _target_user()[2]
        wand_ver, can_update = _wandlinux_install_info(user_home)
        cfg = _read_config(user_home, uid)
        raw_check = cfg.get("check_updates")
        check_updates = raw_check if isinstance(raw_check, bool) else True
        u = self._update
        notes = u["release_notes"]
        decky_avail = bool(u["decky_available"])
        wand_avail = bool(u["wandlinux_available"] and can_update)
        return {
            "decky_current": _plugin_version(),
            "wandlinux_current": wand_ver,
            "wandlinux_can_update": can_update,
            "latest": u["latest"],
            "decky_available": decky_avail,
            "wandlinux_available": wand_avail,
            "available": bool(decky_avail or wand_avail),
            "installed_decky_version": u["installed_decky_version"],
            "installed_wandlinux_version": u["installed_wandlinux_version"],
            "error": u["error"],
            "check_updates": check_updates,
            "release_url": u["release_url"],
            "release_notes": notes or self._local_notes,
            "release_notes_version": (u["latest"] if notes else self._local_notes_ver)
            or _plugin_version(),
        }

    def _check_update_sync(self, silent: bool = False) -> tuple[bool, str | None]:
        _, user_home, _ = _target_user()
        wand_ver, _ = _wandlinux_install_info(user_home)
        try:
            res = _updater.check(_plugin_version(), wand_ver)
        except Exception as exc:  # noqa: BLE001
            err = str(exc)
            self._update["error"] = None if silent else err
            if decky:
                log_fn = getattr(decky.logger, "debug" if silent else "info", decky.logger.info)
                log_fn(f"Update check failed: {err}")
            return False, err

        self._update.update(
            {
                "latest": res["latest"],
                "decky_available": res["decky_available"],
                "decky_download_url": res["decky_download_url"],
                "decky_digest": res["decky_digest"],
                "wandlinux_available": res["wandlinux_available"],
                "wandlinux_download_url": res["wandlinux_download_url"],
                "wandlinux_digest": res["wandlinux_digest"],
                "error": None,
                "release_url": res["release_url"],
                "release_notes": res["release_notes"],
            }
        )
        return True, None

    async def get_update_state(self) -> dict[str, Any]:
        _, user_home, uid = _target_user()
        return self._update_state(user_home, uid)

    async def check_update(self, silent: bool = False) -> dict[str, Any]:
        ok, err = await asyncio.to_thread(self._check_update_sync, silent)
        _, user_home, uid = _target_user()
        return {"ok": ok, "error": err, "update": self._update_state(user_home, uid)}

    async def apply_update(self) -> dict[str, Any]:
        user, user_home, uid = _target_user()
        u = self._update
        if not u["decky_download_url"] and not u["wandlinux_download_url"]:
            ok, err = await asyncio.to_thread(self._check_update_sync, False)
            if not ok:
                return {
                    "ok": False,
                    "error": err,
                    "decky_updated": False,
                    "wandlinux_updated": False,
                    "installed_version": None,
                    "update": self._update_state(user_home, uid),
                }

        _, can_update = _wandlinux_install_info(user_home)
        errors: list[str] = []
        wand_updated = False
        decky_updated = False

        if u["wandlinux_available"]:
            if not can_update:
                errors.append(
                    "WandLinux is installed outside ~/.local/lib/wandlinux; update it manually"
                )
            elif u["wandlinux_download_url"]:
                env = _user_env(user_home, uid)

                def _run_install(script: Path) -> tuple[bool, str]:
                    if os.geteuid() == 0:
                        gid = uid
                        if user:
                            try:
                                gid = pwd.getpwnam(user).pw_gid
                            except KeyError:
                                pass
                        _chown_tree(script.parent.parent, uid, gid)
                    cmd = _as_user_cmd(user, uid, ["sh", str(script)], env)
                    try:
                        proc = subprocess.run(
                            cmd,
                            env=env,
                            stdin=subprocess.DEVNULL,
                            stdout=subprocess.PIPE,
                            stderr=subprocess.STDOUT,
                            text=True,
                            timeout=60,
                            check=False,
                        )
                    except (OSError, subprocess.TimeoutExpired) as exc:
                        return False, str(exc)
                    if proc.returncode != 0:
                        return False, (proc.stdout or "").strip() or f"exit {proc.returncode}"
                    importlib.invalidate_caches()
                    return True, ""

                try:
                    await asyncio.to_thread(
                        _updater.install_wandlinux,
                        u["wandlinux_download_url"],
                        user_home,
                        _run_install,
                        u["wandlinux_digest"],
                    )
                    wand_updated = True
                    u["wandlinux_available"] = False
                    u["installed_wandlinux_version"] = u["latest"]
                except Exception as exc:  # noqa: BLE001
                    errors.append(str(exc))

        if u["decky_available"] and u["decky_download_url"]:
            try:
                await asyncio.to_thread(
                    _updater.install_decky,
                    u["decky_download_url"],
                    _PLUGIN_DIR,
                    u["decky_digest"],
                )
                decky_updated = True
                u["decky_available"] = False
                u["installed_decky_version"] = u["latest"]
            except Exception as exc:  # noqa: BLE001
                errors.append(str(exc))

        err_msg = "; ".join(errors) if errors else None
        if err_msg and decky:
            decky.logger.error(f"Update failed: {err_msg}")
        u["error"] = err_msg
        ok = (not errors) and (wand_updated or decky_updated)
        return {
            "ok": ok,
            "error": err_msg,
            "decky_updated": decky_updated,
            "wandlinux_updated": wand_updated,
            "installed_version": u["installed_decky_version"] or u["installed_wandlinux_version"],
            "update": self._update_state(user_home, uid),
        }

    async def restart_decky(self) -> dict[str, Any]:
        if os.geteuid() != 0:
            return {
                "ok": False,
                "error": "Restart Decky requires root privileges; reinstall WandLinux once to enable it.",
            }
        _updater.restart_decky()
        return {"ok": True}

    async def copy_to_clipboard(self, text: str = "") -> dict[str, Any]:
        if not text:
            return {"ok": False, "error": "text is required"}
        user, user_home, uid = _target_user()
        env = _user_env(user_home, uid)

        candidates: list[list[str]] = []
        if env.get("WAYLAND_DISPLAY") and shutil.which("wl-copy"):
            candidates.append(["wl-copy", "--type", "text/plain"])
        if env.get("DISPLAY") and shutil.which("xclip"):
            candidates.append(["xclip", "-selection", "clipboard"])
        if env.get("DISPLAY") and shutil.which("xsel"):
            candidates.append(["xsel", "--clipboard", "--input"])

        last_err = "no clipboard utility available"
        for cmd in candidates:
            run_cmd = _as_user_cmd(user, uid, cmd, env)
            try:
                proc = subprocess.run(
                    run_cmd,
                    input=text,
                    text=True,
                    env=env,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.PIPE,
                    timeout=3,
                )
                if proc.returncode == 0:
                    return {"ok": True, "method": cmd[0]}
                last_err = proc.stderr.strip() or f"{cmd[0]} exited {proc.returncode}"
            except Exception as e:  # noqa: BLE001
                last_err = str(e)
        return {"ok": False, "error": last_err}
