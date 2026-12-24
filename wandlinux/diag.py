"""Anonymized diagnostics bundle builder for WandLinux."""

from __future__ import annotations

import ctypes
import io
import json
import os
import pwd
import re
import shutil
import stat
import subprocess
import sys
import tarfile
import tempfile
from collections.abc import Callable, Iterable
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from . import __version__, extract, launch, patch, prefix, targets, watch, x11

_GENERIC_USERNAMES = frozenset(
    {
        "user",
        "root",
        "steam",
        "game",
        "games",
        "home",
        "linux",
        "wine",
        "bin",
        "lib",
        "var",
        "tmp",
    }
)

_SAFE_OS_RELEASE_KEYS = ("NAME", "ID", "VERSION_ID", "VARIANT", "VARIANT_ID")
_SAFE_DESKTOP_KEYS = ("XDG_CURRENT_DESKTOP", "XDG_SESSION_TYPE", "DESKTOP_SESSION")
_SAFE_CONFIG_KEYS = ("launch_delay", "check_updates")

_PROC_KEYWORDS = (
    "wemod",
    "wand.exe",
    "wandlinux",
    "protontricks",
    "bwrap",
    "flatpak",
    "umu-run",
    "gamescope",
    "steam-runtime-launch-client",
    "reaper",
    "wineserver",
)

_ALLOWLIST_ENV = (
    "DISPLAY",
    "WAYLAND_DISPLAY",
    "XAUTHORITY",
    "XDG_SESSION_TYPE",
    "XDG_RUNTIME_DIR",
    "SteamAppId",
    "SteamGameId",
    "STEAM_COMPAT_APP_ID",
    "STEAM_COMPAT_DATA_PATH",
    "STEAM_COMPAT_CLIENT_INSTALL_PATH",
    "STEAM_COMPAT_INSTALL_PATH",
    "STEAM_COMPAT_TOOL_PATHS",
    "STEAM_COMPAT_MOUNTS",
    "PROTON_VERSION",
    "PROTONPATH",
    "PROTON_VERB",
    "PROTON_NO_FSYNC",
    "PROTON_NO_ESYNC",
    "PROTON_NO_NTSYNC",
    "PROTON_USE_WINED3D",
    "PROTON_USE_WOW64",
    "PROTON_LOG",
    "GAMEID",
    "WINEPREFIX",
    "WINEFSYNC",
    "WINEESYNC",
    "WINENTSYNC",
    "WINEDLLOVERRIDES",
    "WINEDEBUG",
    "WINE_LARGE_ADDRESS_AWARE",
    "DXVK_STATE_CACHE",
    "DXVK_HUD",
    "MANGOHUD",
    "ENABLE_VKBASALT",
    "OBS_VKCAPTURE",
    "VK_LOADER_LAYERS_DISABLE",
    "VK_LOADER_LAYERS_ALLOW",
    "ENABLE_GAMESCOPE_WSI",
    "DISABLE_LSFGVK",
    "DISABLE_LSFG",
    "WANDLINUX_D3D",
    "WANDLINUX_KEEP_LAYERS",
    "LD_PRELOAD",
)

_SAFE_ACF_KEYS = ("name", "installdir", "buildid", "StateFlags")
_TEMP_LOG_RE = re.compile(r"(wemod|wand|trainer|clr|dotnet|crash|error)", re.IGNORECASE)
_COREDUMP_RE = re.compile(
    r"(wine|proton|wemod|wand|gamescope|steam|srt-|pv-|bwrap|python|\.exe)", re.IGNORECASE
)
_USER_JOURNAL_RE = re.compile(
    r"(wandlinux|wemod|wand\.exe|wine|proton|gamescope|pressure-vessel|"
    r"srt-bwrap|steam-runtime|segfault|core dumped|oom-kill|out of memory|"
    r"killed process|traceback)",
    re.IGNORECASE,
)
_KERNEL_JOURNAL_RE = re.compile(
    r"(oom|killed process|segfault|traps:|ntsync|futex|amdgpu|gpu.*reset|hang)",
    re.IGNORECASE,
)
_TEXT_LOG_EXTS = frozenset({".log", ".txt", ".json"})
_TEMP_LIST_EXTS = frozenset({".log", ".txt", ".dmp"})
_SKIP_USERDATA_PARTS = frozenset(
    {"preferences", "local state", "network", "cookies", "local storage"}
)

_SECRET_KEYS = (
    r"(?:access[_-]?token|refresh[_-]?token|client[_-]?secret|api[_-]?key|"
    r"auth[_-]?key|session[_-]?id|installation[_-]?id|user[_-]?id|"
    r"password|passwd|credential|secret|token)"
)

_VAR_HOME_RE = re.compile(r"/var/home/[^/\s'\":;]+")
_HOME_RE = re.compile(r"/home/[^/\s'\":;]+")
_USERDATA_RE = re.compile(r"/userdata/\d+/")
_MUTTER_XAUTH_RE = re.compile(r"(\.mutter-Xwaylandauth\.)[A-Za-z0-9._-]+")
_XAUTH_RE = re.compile(r"(xauth_)[A-Za-z0-9._-]+")
_URL_CRED_RE = re.compile(r"(https?://)[^:@/\s]+:[^@/\s]+@")
_EMAIL_RE = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
_SECRET_HEADER_RE = re.compile(
    r"(?i)\b(authorization|cookie|set-cookie)(\s*:\s*)([^\r\n]+)"
)
_BEARER_RE = re.compile(r"(?i)\b(bearer\s+)[^\s'\",;}\]]+")
_SECRET_JSON_DQ_RE = re.compile(
    rf'(?i)(["\']?(?:[A-Za-z0-9_.-]*?{_SECRET_KEYS})["\']?\s*:\s*")([^"]*)(")'
)
_SECRET_JSON_SQ_RE = re.compile(
    rf"(?i)(['\"]?(?:[A-Za-z0-9_.-]*?{_SECRET_KEYS})['\"]?\s*:\s*')([^']*)(')"
)
_SECRET_COLON_RE = re.compile(
    rf"(?i)\b({_SECRET_KEYS}\s*:\s*)(?!\[REDACTED\])([^\s'\",;}}\]]+)"
)
_SECRET_EQ_RE = re.compile(
    rf"(?i)\b({_SECRET_KEYS}\s*=\s*)(?:\"[^\"]*\"|'[^']*'|[^\s'\",;&}}\]]+)"
)


def _resolve_identity(home_dir: Path | None = None) -> tuple[str, Path, int | None]:
    """Return (username, home_dir, uid) for anonymization defaults."""
    home = Path(home_dir) if home_dir is not None else Path.home()
    uid: int | None
    try:
        uid = os.getuid()
    except AttributeError:
        uid = None
    username = ""
    if uid is not None:
        try:
            username = pwd.getpwuid(uid).pw_name
        except KeyError:
            username = ""
    if not username:
        username = os.environ.get("USER") or home.name
    return username, home, uid


def anonymize_text(
    text: str,
    username: str = "",
    home_dir: str | Path | None = None,
    uid: int | None = None,
) -> str:
    """Scrub usernames, home paths, tokens, cookies, and Steam IDs from text.

    Preserves ``/var/home`` vs ``/home`` prefixes (when not matching ``home_dir``)
    and leaves dotted-quad version numbers (e.g. ``4.8.4084.0``) untouched.
    """
    if not text:
        return text

    out = text

    if home_dir is not None:
        candidates: list[str] = []
        raw_home = str(home_dir).rstrip("/")
        if raw_home and raw_home != "/":
            candidates.append(raw_home)
        try:
            resolved_home = str(Path(home_dir).resolve()).rstrip("/")
            if resolved_home and resolved_home != "/" and resolved_home not in candidates:
                candidates.append(resolved_home)
        except OSError:
            pass
        for cand in sorted(candidates, key=len, reverse=True):
            out = out.replace(cand, "~")

    out = _VAR_HOME_RE.sub("/var/home/<user>", out)
    out = _HOME_RE.sub("/home/<user>", out)

    if uid is not None:
        out = re.sub(rf"/run/user/{int(uid)}(?![0-9])", "/run/user/<uid>", out)

    out = _USERDATA_RE.sub("/userdata/<id>/", out)
    out = _MUTTER_XAUTH_RE.sub(r"\1<redacted>", out)
    out = _XAUTH_RE.sub(r"\1<redacted>", out)
    out = _URL_CRED_RE.sub(r"\1[REDACTED]@", out)
    out = _EMAIL_RE.sub("<email>", out)
    out = _SECRET_HEADER_RE.sub(r"\1\2[REDACTED]", out)
    out = _BEARER_RE.sub(r"\1[REDACTED]", out)
    out = _SECRET_JSON_DQ_RE.sub(r"\1[REDACTED]\3", out)
    out = _SECRET_JSON_SQ_RE.sub(r"\1[REDACTED]\3", out)
    out = _SECRET_COLON_RE.sub(r"\1[REDACTED]", out)
    out = _SECRET_EQ_RE.sub(r"\1[REDACTED]", out)

    if (
        username
        and len(username) >= 3
        and username.lower() not in _GENERIC_USERNAMES
    ):
        user_re = re.compile(rf"(?<![A-Za-z0-9_]){re.escape(username)}(?![A-Za-z0-9_])")
        out = user_re.sub("<user>", out)

    return out


def _anonymize_obj(
    obj: Any,
    username: str = "",
    home_dir: str | Path | None = None,
    uid: int | None = None,
) -> Any:
    if isinstance(obj, str):
        return anonymize_text(obj, username=username, home_dir=home_dir, uid=uid)
    if isinstance(obj, list):
        return [
            _anonymize_obj(item, username=username, home_dir=home_dir, uid=uid)
            for item in obj
        ]
    if isinstance(obj, tuple):
        return [
            _anonymize_obj(item, username=username, home_dir=home_dir, uid=uid)
            for item in obj
        ]
    if isinstance(obj, dict):
        return {
            str(k): _anonymize_obj(v, username=username, home_dir=home_dir, uid=uid)
            for k, v in obj.items()
        }
    return obj


def _read_os_release(path: Path = Path("/etc/os-release")) -> dict[str, str]:
    out: dict[str, str] = {}
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return out
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        if k in _SAFE_OS_RELEASE_KEYS:
            out[k] = v.strip().strip('"').strip("'")
    return out


def _inspect_mscorlib_readonly(pfx: Path) -> dict[str, Any]:
    for cand in patch.target_files(pfx):
        if cand.is_file():
            try:
                ver = patch.read_version(cand.read_bytes())
                ok = patch.version_ok(ver)
                return {
                    "status": "patched" if ok else "unpatched",
                    "version": patch.fmt_version(ver),
                }
            except (patch.PatchError, OSError) as e:
                return {"status": "error", "version": "", "error": str(e)}
    return {"status": "missing", "version": ""}


def _read_wrapper_script(pt_path: str, max_bytes: int = 8192) -> str | None:
    try:
        raw = Path(pt_path).read_bytes()
    except OSError:
        return None
    sample = raw[:1024]
    if b"\x00" in sample:
        return None
    if not (raw.startswith(b"#!") or launch._is_flatpak_wrapper(pt_path)):
        return None
    truncated = len(raw) > max_bytes
    text = raw[:max_bytes].decode("utf-8", errors="replace")
    if truncated:
        text += "\n... (truncated)\n"
    return text


def _flatpak_permissions() -> str | None:
    if shutil.which("flatpak") is None:
        return None
    try:
        res = subprocess.run(
            ["flatpak", "info", "--show-permissions", launch.PROTONTRICKS_FLATPAK_ID],
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            timeout=5,
            check=False,
        )
        if res.returncode == 0:
            return res.stdout.strip()
        return None
    except (OSError, subprocess.SubprocessError):
        return None


def _check_libx11() -> dict[str, Any]:
    try:
        ctypes.CDLL("libX11.so.6")
        return {"ok": True, "error": None}
    except OSError as e:
        return {"ok": False, "error": str(e)}


def _list_sockets(directory: Path, prefixes: tuple[str, ...] | None = None) -> list[str]:
    try:
        names = sorted(os.listdir(directory))
    except OSError:
        return []
    if prefixes is None:
        return names
    return [n for n in names if n.startswith(prefixes)]


def _fmt_mtime(mtime: float) -> str:
    return datetime.fromtimestamp(mtime, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _read_tail_text(path: Path, max_bytes: int) -> tuple[str, int, str, bool]:
    """Read tail of a text file -> (text, size, mtime_utc, truncated)."""
    st = path.stat()
    size = st.st_size
    mtime_utc = _fmt_mtime(st.st_mtime)
    truncated = size > max_bytes
    with path.open("rb") as f:
        if truncated:
            f.seek(size - max_bytes)
        raw = f.read(max_bytes)
    text = raw.decode("utf-8", errors="replace")
    if truncated:
        text = "... (truncated earlier output)\n" + text
    return text, size, mtime_utc, truncated


def _read_head_text(path: Path, max_bytes: int) -> tuple[str, bool]:
    """Read up to ``max_bytes`` from the start of a text file."""
    raw = path.read_bytes()
    truncated = len(raw) > max_bytes
    text = raw[:max_bytes].decode("utf-8", errors="replace")
    if truncated:
        text += "\n... (truncated)\n"
    return text, truncated


def _cap_section(text: str, max_bytes: int = 131072) -> str:
    raw = text.encode("utf-8", errors="replace")
    if len(raw) <= max_bytes:
        return text
    return raw[:max_bytes].decode("utf-8", errors="replace") + "\n... (truncated)\n"


def _run_cmd(cmd: list[str], timeout: float = 3.0) -> tuple[int | None, str]:
    try:
        res = subprocess.run(
            cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            timeout=timeout,
            check=False,
        )
        return res.returncode, res.stdout or ""
    except (OSError, subprocess.SubprocessError) as e:
        return None, f"unavailable ({type(e).__name__})"


def _data_home(home_dir: Path | None = None) -> Path:
    if home_dir is None:
        return extract.data_home()
    return Path(home_dir) / ".local/share/wandlinux"


def _list_wine_sockets(uid: int | None, tmp_dir: Path = Path("/tmp")) -> list[str]:
    if uid is None:
        return []
    wine_dir = tmp_dir / f".wine-{int(uid)}"
    return [f".wine-<uid>/{name}" for name in _list_sockets(wine_dir, ("server-",))]


def _list_wine_sockets_detail(
    uid: int | None, tmp_dir: Path = Path("/tmp")
) -> list[dict[str, Any]]:
    if uid is None:
        return []
    wine_dir = tmp_dir / f".wine-{int(uid)}"
    out: list[dict[str, Any]] = []
    for name in _list_sockets(wine_dir, ("server-",)):
        entry = wine_dir / name
        try:
            st = entry.lstat()
            out.append(
                {
                    "name": f".wine-<uid>/{name}",
                    "mtime_utc": _fmt_mtime(st.st_mtime),
                    "mode": oct(stat.S_IMODE(st.st_mode)),
                    "has_socket": (entry / "socket").exists(),
                }
            )
        except OSError:
            out.append({"name": f".wine-<uid>/{name}", "error": "unreadable"})
    return out


def _collect_wineservers(
    appid: str | None = None,
    *,
    procs: Iterable[tuple[int, tuple[str, ...]]] | None = None,
    read_environ: Callable[[int], dict[str, str]] | None = None,
) -> list[dict[str, Any]]:
    raw_procs = watch.processes() if procs is None else list(procs)
    env_reader = read_environ or _read_proc_environ
    out: list[dict[str, Any]] = []
    for pid, argv in raw_procs:
        if not argv or Path(argv[0]).name != "wineserver":
            continue
        env = env_reader(pid)
        ws_appid = env.get("SteamAppId") or env.get("STEAM_COMPAT_APP_ID") or ""
        if appid and ws_appid and ws_appid != str(appid):
            continue
        out.append(
            {
                "pid": pid,
                "ppid": _read_proc_ppid(pid) if procs is None else None,
                "steam_appid": ws_appid or None,
                "wine_prefix": env.get("WINEPREFIX") or env.get("STEAM_COMPAT_DATA_PATH") or None,
            }
        )
    return out


def _launcher_mode(
    pt_path: str | None,
    pt_is_fp: bool,
    fp_installed: bool,
    umu_path: str | None,
    slr_entry: str | None = None,
) -> str:
    if pt_path and not pt_is_fp:
        return "native-protontricks"
    if pt_is_fp or fp_installed:
        if slr_entry:
            return "slr-bypass-flatpak"
        return "umu-bypass-flatpak" if umu_path else "flatpak-protontricks"
    if slr_entry:
        return "slr-bypass-flatpak"
    return "umu-only" if umu_path else "missing"


def collect_summary(
    appid: str | None = None,
    *,
    home_dir: Path | None = None,
    state_dir: Path | None = None,
    config_path: Path | None = None,
) -> dict[str, Any]:
    """Collect read-only, anonymized environment and setup summary."""
    username, home, uid = _resolve_identity(home_dir)
    uname = os.uname()

    runtime_dir = os.environ.get("XDG_RUNTIME_DIR", "")
    xauth_raw = os.environ.get("XAUTHORITY", "")
    xauth_info: dict[str, Any] | None = None
    if xauth_raw:
        try:
            xa_exists = Path(xauth_raw).exists()
        except OSError:
            xa_exists = False
        xauth_info = {"path": xauth_raw, "exists": xa_exists}

    pt_path = shutil.which("protontricks-launch")
    pt_is_fp = launch._is_flatpak_wrapper(pt_path) if pt_path else False
    pt_script = _read_wrapper_script(pt_path) if pt_path else None
    fp_installed = launch.has_flatpak_protontricks()
    fp_perms = _flatpak_permissions() if fp_installed else None
    umu_path = shutil.which("umu-run")
    wineservers = _collect_wineservers(appid=appid)
    ws_keys = [
        (w.get("steam_appid") or "", w.get("wine_prefix") or "") for w in wineservers
    ]
    duplicate_ws = len(wineservers) > 1 and (
        len(ws_keys) != len(set(ws_keys)) or bool(appid)
    )

    steam_root: Path | None = None
    libraries: list[str] = []
    try:
        steam_root = prefix.find_steam_root()
        libraries = [str(p) for p in prefix.library_paths(steam_root)]
    except (prefix.PrefixError, OSError):
        steam_root = None

    shared_info: dict[str, Any] | None = None
    try:
        sdir = extract.find_shared_dir()
        flavor = extract.detect_flavor(sdir)
        shared_info = {
            "name": sdir.name,
            "flavor": flavor,
            "supported": flavor == "wemod",
            "path": str(sdir),
        }
    except (extract.ExtractError, OSError):
        shared_info = None

    cfg_out: dict[str, Any] = {}
    cfg_file = config_path if config_path is not None else watch.config_path()
    try:
        if cfg_file.is_file():
            loaded = json.loads(cfg_file.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                cfg_out = {k: loaded[k] for k in _SAFE_CONFIG_KEYS if k in loaded}
    except (OSError, ValueError):
        cfg_out = {}

    running_out: list[dict[str, Any]] = []
    running_targets_raw: list[Any] = []
    try:
        running_targets_raw = list(targets.running_targets(steam_root=steam_root))
        for t in running_targets_raw:
            running_out.append(
                {
                    "kind": t.kind,
                    "appid": t.appid,
                    "prefix": str(t.prefix),
                    "exes": list(t.exes),
                    "wemod_running": bool(t.wemod_running),
                    "mscorlib": _inspect_mscorlib_readonly(t.prefix),
                }
            )
    except OSError:
        running_out = []
        running_targets_raw = []

    slr_entry: str | None = None
    focus_id: str | None = str(appid) if appid else None
    focus_pfx: Path | None = None
    focus_proton: Path | None = None
    if steam_root is not None:
        try:
            if focus_id:
                for t in running_targets_raw:
                    if t.kind == "steam" and str(t.appid) == focus_id:
                        focus_pfx = t.prefix
                        break
                if focus_pfx is None:
                    try:
                        focus_pfx = prefix.find_prefix(focus_id, steam_root=steam_root)
                    except prefix.PrefixError:
                        focus_pfx = None
            else:
                for t in running_targets_raw:
                    if t.kind == "steam" and t.appid:
                        focus_id = str(t.appid)
                        focus_pfx = t.prefix
                        break
            if focus_id or focus_pfx is not None:
                focus_proton = prefix.resolve_proton(
                    appid=focus_id, wine_prefix=focus_pfx, steam_root=steam_root
                )
                if focus_proton is not None and (pt_is_fp or fp_installed or not pt_path):
                    entry = prefix.find_proton_runtime(focus_proton, steam_root=steam_root)
                    if entry is not None:
                        slr_entry = str(entry)
        except Exception:  # noqa: BLE001 - diagnostics must never fail
            slr_entry = None

    proton_version: str | None = None
    if focus_proton is not None:
        try:
            vfile = focus_proton / "version"
            if vfile.is_file():
                proton_version = vfile.read_text(encoding="utf-8", errors="replace").strip()
        except OSError:
            proton_version = None

    decky_version = _read_decky_version(home)

    raw: dict[str, Any] = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "wandlinux_version": __version__,
        "decky_plugin_version": decky_version,
        "python_version": sys.version.split()[0],
        "platform": {
            "sysname": uname.sysname,
            "release": uname.release,
            "machine": uname.machine,
        },
        "os_release": _read_os_release(),
        "desktop_env": {k: os.environ.get(k, "") for k in _SAFE_DESKTOP_KEYS},
        "display_env": {
            "DISPLAY": os.environ.get("DISPLAY", ""),
            "WAYLAND_DISPLAY": os.environ.get("WAYLAND_DISPLAY", ""),
            "XDG_RUNTIME_DIR": runtime_dir,
            "XAUTHORITY": xauth_info,
            "x11_sockets": _list_sockets(Path("/tmp/.X11-unix")),
            "wayland_sockets": (
                _list_sockets(Path(runtime_dir), ("wayland-", "gamescope-"))
                if runtime_dir
                else []
            ),
            "libx11": _check_libx11(),
        },
        "protontricks": {
            "path": pt_path,
            "is_flatpak_wrapper": pt_is_fp,
            "wrapper_script": pt_script,
            "flatpak_installed": fp_installed,
            "flatpak_permissions": fp_perms,
        },
        "umu_run": umu_path,
        "steam_runtime": slr_entry,
        "launcher_mode": _launcher_mode(pt_path, pt_is_fp, fp_installed, umu_path, slr_entry),
        "proton": {
            "path": str(focus_proton) if focus_proton is not None else None,
            "version": proton_version,
        },
        "wine_sockets": _list_wine_sockets(uid),
        "wine_sockets_detail": _list_wine_sockets_detail(uid),
        "wineservers": {
            "count": len(wineservers),
            "duplicate_warning": duplicate_ws,
            "instances": wineservers,
        },
        "steam": {
            "steam_root": str(steam_root) if steam_root else None,
            "libraries": libraries,
            "shared_dir": shared_info,
        },
        "config": cfg_out,
        "focus_appid": focus_id,
        "running_targets": running_out,
    }
    return _anonymize_obj(raw, username=username, home_dir=home, uid=uid)


def _format_summary_text(summary: dict[str, Any]) -> str:
    lines = [
        f"WandLinux Diagnostics ({summary.get('generated_at', '')})",
        f"Version: {summary.get('wandlinux_version', '')}",
    ]
    if summary.get("decky_plugin_version"):
        lines.append(f"Decky plugin: {summary.get('decky_plugin_version')}")
    lines.append(f"Python: {summary.get('python_version', '')}")
    plat = summary.get("platform") or {}
    lines.append(
        f"Platform: {plat.get('sysname', '')} {plat.get('release', '')} {plat.get('machine', '')}".strip()
    )
    osr = summary.get("os_release") or {}
    if osr:
        lines.append(
            "OS: "
            + " | ".join(f"{k}={v}" for k, v in osr.items() if v)
        )
    denv = summary.get("desktop_env") or {}
    lines.append(
        "Desktop: "
        + " | ".join(f"{k}={v or '<unset>'}" for k, v in denv.items())
    )
    disp = summary.get("display_env") or {}
    xa = disp.get("XAUTHORITY")
    xa_str = f"{xa['path']} (exists={xa['exists']})" if isinstance(xa, dict) else "<unset>"
    lines.append(
        f"Display: DISPLAY={disp.get('DISPLAY') or '<unset>'} "
        f"WAYLAND_DISPLAY={disp.get('WAYLAND_DISPLAY') or '<unset>'} "
        f"XDG_RUNTIME_DIR={disp.get('XDG_RUNTIME_DIR') or '<unset>'} "
        f"XAUTHORITY={xa_str}"
    )
    lines.append(f"X11 sockets: {', '.join(disp.get('x11_sockets') or []) or 'none'}")
    lines.append(f"Wayland sockets: {', '.join(disp.get('wayland_sockets') or []) or 'none'}")
    libx = disp.get("libx11") or {}
    lines.append(f"libX11.so.6: ok={libx.get('ok')} error={libx.get('error')}")
    pt = summary.get("protontricks") or {}
    lines.append(
        f"protontricks-launch: {pt.get('path') or 'missing'} "
        f"(flatpak_wrapper={pt.get('is_flatpak_wrapper')}, "
        f"flatpak_installed={pt.get('flatpak_installed')})"
    )
    lines.append(f"umu-run: {summary.get('umu_run') or 'missing'}")
    lines.append(f"Steam runtime: {summary.get('steam_runtime') or 'none'}")
    lines.append(f"Launcher mode: {summary.get('launcher_mode') or 'unknown'}")
    proton_info = summary.get("proton") or {}
    if isinstance(proton_info, dict) and proton_info.get("path"):
        ver = f" ({proton_info['version']})" if proton_info.get("version") else ""
        lines.append(f"Proton: {proton_info['path']}{ver}")
    ws_info = summary.get("wineservers") or {}
    ws_suffix = " (DUPLICATE WINESERVER!)" if ws_info.get("duplicate_warning") else ""
    lines.append(
        f"Wineservers: {ws_info.get('count', 0)}{ws_suffix} | "
        f"sockets: {', '.join(summary.get('wine_sockets') or []) or 'none'}"
    )
    steam = summary.get("steam") or {}
    lines.append(f"Steam root: {steam.get('steam_root') or 'not found'}")
    libs = steam.get("libraries") or []
    if libs:
        lines.append(f"Steam libraries ({len(libs)}): {', '.join(libs)}")
    sd = steam.get("shared_dir")
    if isinstance(sd, dict):
        lines.append(
            f"Shared dir: {sd.get('name')} flavor={sd.get('flavor')} "
            f"supported={sd.get('supported')} path={sd.get('path')}"
        )
    else:
        lines.append("Shared dir: not found")
    cfg = summary.get("config") or {}
    if cfg:
        lines.append("Config: " + ", ".join(f"{k}={v}" for k, v in cfg.items()))
    targets_list = summary.get("running_targets") or []
    lines.append(f"Running targets: {len(targets_list)}")
    for t in targets_list:
        ms = t.get("mscorlib") or {}
        lines.append(
            f"  - [{t.get('kind')}] appid={t.get('appid')} prefix={t.get('prefix')} "
            f"wemod={t.get('wemod_running')} exes={t.get('exes')} "
            f"mscorlib={ms.get('status')}:{ms.get('version')}"
        )
    hints = summary.get("crash_hints")
    if isinstance(hints, dict):
        lines.append(
            f"Crash hints: coredumps={hints.get('coredump_hits', 0)} "
            f"journal={hints.get('user_journal_hits', 0)} "
            f"kernel={hints.get('kernel_journal_hits', 0)} "
            f"wemod_crash={hints.get('wemod_crash_files', 0)} "
            f"crashpad={hints.get('crashpad_dumps', 0)}"
        )
    ud = summary.get("userdata")
    if isinstance(ud, dict) and ud:
        parts = []
        for name, info in sorted(ud.items()):
            if isinstance(info, dict):
                parts.append(
                    f"{name}(crash={len(info.get('crash_files') or [])}, "
                    f"crashpad={info.get('crashpad_count', 0)}, "
                    f"trainers={info.get('trainer_count', 0)})"
                )
        if parts:
            lines.append("WeMod userdata: " + ", ".join(parts))
    log_meta = summary.get("log_meta")
    if isinstance(log_meta, list):
        lines.append(f"Logs ({len(log_meta)}):")
        for item in log_meta:
            if isinstance(item, dict):
                trunc = " [truncated]" if item.get("truncated") else ""
                lines.append(
                    f"  - {item.get('name')} mtime={item.get('mtime_utc')} "
                    f"size={item.get('size')}{trunc}"
                )
    return "\n".join(lines) + "\n"


def _read_proc_ppid(pid: int) -> int | None:
    try:
        stat = Path(f"/proc/{pid}/stat").read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None
    rparen = stat.rfind(")")
    if rparen == -1:
        return None
    fields = stat[rparen + 2 :].split()
    if len(fields) >= 2 and fields[1].isdigit():
        return int(fields[1])
    return None


def _read_proc_environ(pid: int) -> dict[str, str]:
    try:
        raw = Path(f"/proc/{pid}/environ").read_bytes()
    except OSError:
        return {}
    out: dict[str, str] = {}
    for item in raw.split(b"\x00"):
        if b"=" in item:
            k, v = item.split(b"=", 1)
            out[k.decode("utf-8", "replace")] = v.decode("utf-8", "replace")
    return out


def collect_processes(
    appid: str | None = None,
    *,
    procs: Iterable[tuple[int, tuple[str, ...]] | tuple[int, int | None, tuple[str, ...]]] | None = None,
    read_environ: Callable[[int], dict[str, str]] | None = None,
    home_dir: Path | None = None,
) -> str:
    """Collect relevant processes with an allowlisted, anonymized env subset."""
    username, home, uid = _resolve_identity(home_dir)
    if procs is None:
        raw_procs = watch.processes()
        proc_items: list[tuple[int, int | None, tuple[str, ...]]] = [
            (pid, _read_proc_ppid(pid), argv) for pid, argv in raw_procs
        ]
    else:
        proc_items = []
        for item in procs:
            if len(item) == 2:
                pid, argv = item
                proc_items.append((pid, None, tuple(argv)))
            else:
                pid, ppid, argv = item
                proc_items.append((pid, ppid, tuple(argv)))

    env_reader = read_environ or _read_proc_environ
    appid_str = str(appid) if appid else ""
    blocks: list[str] = []

    for pid, ppid, argv in proc_items:
        cmdline = " ".join(argv)
        low = cmdline.lower()
        kw_match = any(kw in low for kw in _PROC_KEYWORDS)
        env: dict[str, str] | None = None
        appid_match = False
        prefix_env_match = False
        if not kw_match or appid_str:
            env = env_reader(pid)
            prefix_env_match = bool(
                env.get("STEAM_COMPAT_DATA_PATH") or env.get("WINEPREFIX")
            )
            if appid_str:
                appid_match = (
                    env.get("SteamAppId") == appid_str
                    or env.get("STEAM_COMPAT_APP_ID") == appid_str
                )
        if not kw_match and not appid_match and not prefix_env_match:
            continue
        if env is None:
            env = env_reader(pid)
        lines = [
            f"pid={pid} ppid={ppid if ppid is not None else '?'}",
            f"cmdline={cmdline}",
        ]
        subset = [f"  {k}={env[k]}" for k in _ALLOWLIST_ENV if k in env and env[k] != ""]
        if subset:
            lines.append("env:")
            lines.extend(subset)
        blocks.append("\n".join(lines))

    if not blocks:
        return "No matching processes found.\n"
    text = "\n\n".join(blocks) + "\n"
    return anonymize_text(text, username=username, home_dir=home, uid=uid)


def collect_x11_windows(sockets_dir: Path = Path("/tmp/.X11-unix")) -> str:
    """List mapped top-level X11 windows with numeric metadata and WM_CLASS (no titles)."""
    displays: list[str] = []
    if sockets_dir.is_dir():
        nums: list[int] = []
        try:
            for entry in sockets_dir.iterdir():
                if entry.name.startswith("X") and entry.name[1:].isdigit():
                    nums.append(int(entry.name[1:]))
        except OSError:
            nums = []
        displays = [f":{n}" for n in sorted(set(nums))]
    if not displays:
        env_disp = os.environ.get("DISPLAY", "")
        if not env_disp:
            return "X11 unavailable: DISPLAY is unset.\n"
        displays = [env_disp]

    sections: list[str] = []
    for disp_name in displays:
        lines = [f"=== DISPLAY={disp_name} ==="]
        opened = x11._open_display(disp_name)
        if opened is None:
            lines.append("X11 unavailable: could not load libX11.so.6 or open DISPLAY.")
            sections.append("\n".join(lines))
            continue
        lib, disp = opened
        prev_handler = lib.XSetErrorHandler(x11._IGNORE_XERROR)
        win_lines: list[str] = []
        try:
            a_pid = lib.XInternAtom(disp, b"_NET_WM_PID", 0)
            a_steam_game = lib.XInternAtom(disp, b"STEAM_GAME", 0)
            a_wm_state = lib.XInternAtom(disp, b"WM_STATE", 0)
            a_wm_class = lib.XInternAtom(disp, b"WM_CLASS", 0)
            for win in x11._top_level_windows(lib, disp):
                attrs = x11.XWindowAttributes()
                if not lib.XGetWindowAttributes(disp, win, ctypes.byref(attrs)):
                    continue
                if attrs.map_state == 0:
                    continue
                pid = x11._get_cardinal_prop(lib, disp, win, a_pid)
                steam_game = x11._get_cardinal_prop(lib, disp, win, a_steam_game)
                wm_state = x11._get_cardinal_prop(lib, disp, win, a_wm_state)
                wm_class = x11._get_string_list_prop(lib, disp, win, a_wm_class)
                wm_class_str = ",".join(wm_class) if wm_class else "None"
                win_lines.append(
                    f"wid=0x{win:x} pid={pid} wm_class={wm_class_str} "
                    f"STEAM_GAME={steam_game} WM_STATE={wm_state} "
                    f"size={attrs.width}x{attrs.height} "
                    f"override_redirect={attrs.override_redirect}"
                )
        finally:
            lib.XSetErrorHandler(prev_handler)
            lib.XCloseDisplay(disp)
        if not win_lines:
            lines.append("No mapped top-level X11 windows.")
        else:
            lines.extend(win_lines)
        sections.append("\n".join(lines))
    return "\n\n".join(sections) + "\n"


def _default_state_dir(home_dir: Path | None = None) -> Path:
    xdg = os.environ.get("XDG_STATE_HOME")
    if xdg and home_dir is None:
        return Path(xdg) / "wandlinux"
    base = Path(home_dir) if home_dir is not None else Path.home()
    return base / ".local/state/wandlinux"


def collect_logs_with_meta(
    state_dir: Path | None = None,
    max_files: int = 20,
    max_bytes: int = 262144,
    *,
    home_dir: Path | None = None,
) -> tuple[dict[str, str], list[dict[str, Any]]]:
    """Read and anonymize the newest ``*.log`` files plus metadata from ``state_dir``."""
    username, home, uid = _resolve_identity(home_dir)
    sdir = Path(state_dir) if state_dir is not None else _default_state_dir(home_dir)
    if not sdir.is_dir():
        return {}, []
    try:
        candidates = [p for p in sdir.iterdir() if p.is_file() and p.suffix == ".log"]
    except OSError:
        return {}, []
    candidates.sort(key=lambda p: p.stat().st_mtime, reverse=True)
    out: dict[str, str] = {}
    meta: list[dict[str, Any]] = []
    for p in candidates[:max_files]:
        try:
            text, size, mtime_utc, truncated = _read_tail_text(p, max_bytes)
        except OSError:
            continue
        out[p.name] = anonymize_text(text, username=username, home_dir=home, uid=uid)
        meta.append(
            {
                "name": p.name,
                "size": size,
                "mtime_utc": mtime_utc,
                "truncated": truncated,
            }
        )
    return out, meta


def collect_logs(
    state_dir: Path | None = None,
    max_files: int = 20,
    max_bytes: int = 262144,
    *,
    home_dir: Path | None = None,
) -> dict[str, str]:
    """Read and anonymize the newest ``*.log`` files from ``state_dir``."""
    logs, _ = collect_logs_with_meta(
        state_dir=state_dir,
        max_files=max_files,
        max_bytes=max_bytes,
        home_dir=home_dir,
    )
    return logs


def _read_decky_version(home: Path) -> str | None:
    pkg = home / "homebrew/plugins/WandLinux/package.json"
    try:
        if pkg.is_file():
            data = json.loads(pkg.read_text(encoding="utf-8", errors="replace"))
            if isinstance(data, dict) and isinstance(data.get("version"), str):
                return data["version"]
    except (OSError, ValueError):
        pass
    return None


def _symlink_status(path: Path) -> dict[str, Any]:
    try:
        is_sym = path.is_symlink()
        exists = path.exists()
        target = os.readlink(path) if is_sym else None
        return {
            "exists": exists,
            "is_symlink": is_sym,
            "target": target,
            "broken": is_sym and not exists,
        }
    except OSError as e:
        return {"exists": False, "is_symlink": False, "target": None, "error": str(e)}


def _parse_compat_tool_mapping(config_vdf: Path, appids: Iterable[str]) -> dict[str, str]:
    """Extract only CompatToolMapping.<appid>.name from Steam config.vdf."""
    out: dict[str, str] = {}
    try:
        if not config_vdf.is_file():
            return out
        text = config_vdf.read_text(encoding="utf-8", errors="replace")
        mapping = prefix._parse_vdf_section(text, "CompatToolMapping")
    except Exception:  # noqa: BLE001 - best effort
        return out
    if not isinstance(mapping, dict):
        return out
    for aid in appids:
        entry = mapping.get(str(aid))
        if isinstance(entry, dict) and isinstance(entry.get("name"), str):
            out[str(aid)] = entry["name"]
    return out


def _read_safe_acf_fields(acf_path: Path) -> dict[str, str]:
    out: dict[str, str] = {}
    try:
        text = acf_path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return out
    for key in _SAFE_ACF_KEYS:
        m = re.search(rf'"{re.escape(key)}"\s+"((?:[^"\\]|\\.)*)"', text)
        if m:
            out[key] = m.group(1).replace('\\"', '"').replace("\\\\", "\\")
    return out


def _read_toolmanifest_runtime_id(proton_dir: Path) -> str | None:
    tm = proton_dir / "toolmanifest.vdf"
    try:
        if not tm.is_file():
            return None
        text = tm.read_text(encoding="utf-8", errors="replace")
        m = re.search(r'"require_tool_appid"\s+"(\d+)"', text)
        return m.group(1) if m else None
    except OSError:
        return None


def collect_prefix_health(
    focus_appid: str | None,
    *,
    steam_root: Path | None = None,
    focus_pfx: Path | None = None,
    focus_proton: Path | None = None,
    home_dir: Path | None = None,
    steam_runtime: str | None = None,
) -> tuple[str, dict[str, Any]]:
    """Collect read-only, anonymized prefix, Proton, and Temp health details."""
    username, home, uid = _resolve_identity(home_dir)
    lines: list[str] = ["=== Prefix & Proton Health ==="]
    symlink_info: dict[str, Any] = {}

    if focus_appid:
        lines.append(f"focus_appid: {focus_appid}")
    else:
        lines.append("focus_appid: none")

    if focus_proton is not None:
        lines.append(f"resolved_proton: {focus_proton}")
        try:
            ver_file = focus_proton / "version"
            if ver_file.is_file():
                lines.append(
                    f"proton_version: {ver_file.read_text(encoding='utf-8', errors='replace').strip()}"
                )
        except OSError:
            pass
        req_id = _read_toolmanifest_runtime_id(focus_proton)
        if req_id:
            lines.append(f"toolmanifest.require_tool_appid: {req_id}")
    else:
        lines.append("resolved_proton: none")
    lines.append(f"steam_runtime: {steam_runtime or 'none'}")

    if steam_root is not None:
        want = ["0"]
        if focus_appid and focus_appid != "0":
            want.insert(0, str(focus_appid))
        ctm = _parse_compat_tool_mapping(steam_root / "config/config.vdf", want)
        if ctm:
            lines.append("CompatToolMapping:")
            for k, v in ctm.items():
                lines.append(f"  {k}: {v}")
        if focus_appid:
            try:
                for lib in prefix.library_paths(steam_root):
                    acf = lib / "steamapps" / f"appmanifest_{focus_appid}.acf"
                    if acf.is_file():
                        fields = _read_safe_acf_fields(acf)
                        if fields:
                            lines.append(f"appmanifest_{focus_appid}.acf:")
                            for k, v in fields.items():
                                lines.append(f"  {k}: {v}")
                        break
            except Exception:  # noqa: BLE001
                pass

    if focus_pfx is not None:
        compat_dir = focus_pfx.parent if focus_pfx.name == "pfx" else focus_pfx
        lines.append(f"prefix: {focus_pfx}")
        for fname, max_lines in (("version", 5), ("config_info", 80)):
            fpath = compat_dir / fname
            try:
                if fpath.is_file():
                    raw_lines = fpath.read_text(encoding="utf-8", errors="replace").splitlines()
                    shown = raw_lines[:max_lines]
                    lines.append(f"--- {fname} ({len(shown)}/{len(raw_lines)} lines) ---")
                    lines.extend(shown)
            except OSError:
                pass

        dosdev = focus_pfx / "dosdevices"
        if dosdev.is_dir():
            lines.append("--- dosdevices ---")
            try:
                for entry in sorted(dosdev.iterdir(), key=lambda p: p.name):
                    try:
                        tgt = os.readlink(entry) if entry.is_symlink() else "<dir/file>"
                    except OSError as e:
                        tgt = f"<error: {e}>"
                    lines.append(f"  {entry.name} -> {tgt}")
            except OSError:
                pass

        roaming = focus_pfx / "drive_c/users/steamuser/AppData/Roaming"
        lines.append("--- AppData/Roaming symlinks ---")
        for app_name in ("WeMod", "Wand"):
            st = _symlink_status(roaming / app_name)
            symlink_info[app_name] = st
            lines.append(
                f"  {app_name}: exists={st.get('exists')} is_symlink={st.get('is_symlink')} "
                f"broken={st.get('broken')} target={st.get('target')}"
            )

        lines.append("--- .NET Framework dirs ---")
        for fw in ("Framework64", "Framework"):
            fw_dir = focus_pfx / "drive_c/windows/Microsoft.NET" / fw
            try:
                subdirs = sorted(p.name for p in fw_dir.iterdir() if p.is_dir()) if fw_dir.is_dir() else []
            except OSError:
                subdirs = []
            lines.append(f"  {fw}: {', '.join(subdirs) or 'none'}")

        temp_dir = focus_pfx / "drive_c/users/steamuser/AppData/Local/Temp"
        if temp_dir.is_dir():
            try:
                temp_files = [
                    p
                    for p in temp_dir.iterdir()
                    if p.is_file() and p.suffix.lower() in _TEMP_LIST_EXTS
                ]
                temp_files.sort(key=lambda p: p.stat().st_mtime, reverse=True)
            except OSError:
                temp_files = []
            lines.append(f"--- AppData/Local/Temp (newest {min(30, len(temp_files))}/{len(temp_files)}) ---")
            for p in temp_files[:30]:
                try:
                    st = p.stat()
                    lines.append(f"  {p.name} size={st.st_size} mtime={_fmt_mtime(st.st_mtime)}")
                except OSError:
                    pass
            matching = [
                p
                for p in temp_files
                if p.suffix.lower() in (".log", ".txt") and _TEMP_LOG_RE.search(p.name)
            ]
            for p in matching[:3]:
                try:
                    body, _sz, mtime_utc, _tr = _read_tail_text(p, 65536)
                    lines.append(f"--- Temp tail: {p.name} (mtime={mtime_utc}) ---")
                    lines.append(body.rstrip("\n"))
                except OSError:
                    pass

    wrapper = home / ".wandlinux"
    if wrapper.is_file():
        lines.append("--- ~/.wandlinux ---")
        try:
            body, _tr = _read_head_text(wrapper, 4096)
            lines.append(body.rstrip("\n"))
        except OSError as e:
            lines.append(f"unreadable: {e}")
    else:
        lines.append("~/.wandlinux: absent")

    text = anonymize_text("\n".join(lines) + "\n", username=username, home_dir=home, uid=uid)
    return text, symlink_info


def _is_skipped_userdata_path(rel: Path) -> bool:
    for part in rel.parts:
        if part.lower() in _SKIP_USERDATA_PARTS:
            return True
    return False


def collect_userdata(
    *,
    home_dir: Path | None = None,
    focus_pfx: Path | None = None,
) -> tuple[dict[str, Any], dict[str, str]]:
    """Collect safe WeMod/Wand userdata metadata and anonymized logs."""
    username, home, uid = _resolve_identity(home_dir)
    dhome = _data_home(home_dir)
    meta_out: dict[str, Any] = {}
    files_out: dict[str, str] = {}

    for dir_name, arc_prefix in (
        ("wemod-userdata", "wemod-logs"),
        ("wand-userdata", "wand-logs"),
    ):
        root = dhome / dir_name
        if not root.is_dir():
            continue

        crash_meta: list[dict[str, Any]] = []
        crash_dir = root / "games/crash"
        if crash_dir.is_dir():
            crash_items = sorted(
                (p for p in crash_dir.rglob("*") if p.is_file()),
                key=lambda p: p.stat().st_mtime,
                reverse=True,
            )
            for p in crash_items:
                try:
                    st = p.stat()
                    rel = p.relative_to(root).as_posix()
                    crash_meta.append(
                        {"relpath": rel, "size": st.st_size, "mtime_utc": _fmt_mtime(st.st_mtime)}
                    )
                except OSError:
                    continue
            crash_text_items = [
                p for p in crash_items if p.suffix.lower() in _TEXT_LOG_EXTS
            ][:5]
            for p in crash_text_items:
                rel_p = p.relative_to(root)
                if _is_skipped_userdata_path(rel_p):
                    continue
                try:
                    body, _sz, _mt, _tr = _read_tail_text(p, 131072)
                    files_out[f"{arc_prefix}/{rel_p.as_posix()}"] = anonymize_text(
                        body, username=username, home_dir=home, uid=uid
                    )
                except OSError:
                    continue

        crashpad_meta: list[dict[str, Any]] = []
        crashpad_count = 0
        cp_dir = root / "Crashpad"
        if cp_dir.is_dir():
            cp_items = sorted(
                (p for p in cp_dir.rglob("*") if p.is_file()),
                key=lambda p: p.stat().st_mtime,
                reverse=True,
            )
            crashpad_count = len(cp_items)
            for p in cp_items[:10]:
                try:
                    st = p.stat()
                    rel = p.relative_to(root).as_posix()
                    crashpad_meta.append(
                        {"relpath": rel, "size": st.st_size, "mtime_utc": _fmt_mtime(st.st_mtime)}
                    )
                except OSError:
                    continue

        trainers_meta: list[dict[str, Any]] = []
        trainer_count = 0
        tr_dir = root / "App/trainers"
        if tr_dir.is_dir():
            tr_items = sorted(
                (p for p in tr_dir.iterdir() if p.is_file()),
                key=lambda p: p.stat().st_mtime,
                reverse=True,
            )
            trainer_count = len(tr_items)
            for p in tr_items[:30]:
                try:
                    st = p.stat()
                    trainers_meta.append(
                        {"name": p.name, "size": st.st_size, "mtime_utc": _fmt_mtime(st.st_mtime)}
                    )
                except OSError:
                    continue

        # games/logs/** newest 10 text/log/json files, tail 256 KB
        glogs_dir = root / "games/logs"
        if glogs_dir.is_dir():
            glog_items = sorted(
                (
                    p
                    for p in glogs_dir.rglob("*")
                    if p.is_file() and p.suffix.lower() in _TEXT_LOG_EXTS
                ),
                key=lambda p: p.stat().st_mtime,
                reverse=True,
            )
            for p in glog_items[:10]:
                rel_p = p.relative_to(root)
                if _is_skipped_userdata_path(rel_p):
                    continue
                try:
                    body, _sz, _mt, _tr = _read_tail_text(p, 262144)
                    files_out[f"{arc_prefix}/{rel_p.as_posix()}"] = anonymize_text(
                        body, username=username, home_dir=home, uid=uid
                    )
                except OSError:
                    continue

        # weobs/weobs.log tail 256 KB
        weobs_log = root / "weobs/weobs.log"
        if weobs_log.is_file():
            try:
                body, _sz, _mt, _tr = _read_tail_text(weobs_log, 262144)
                files_out[f"{arc_prefix}/weobs/weobs.log"] = anonymize_text(
                    body, username=username, home_dir=home, uid=uid
                )
            except OSError:
                pass

        # App/init.json capped at 16 KB
        init_json = root / "App/init.json"
        if init_json.is_file():
            try:
                body, _tr = _read_head_text(init_json, 16384)
                files_out[f"{arc_prefix}/App/init.json"] = anonymize_text(
                    body, username=username, home_dir=home, uid=uid
                )
            except OSError:
                pass

        # logs/*.log directly under userdata root (newest 5, tail 128 KB)
        root_logs = root / "logs"
        if root_logs.is_dir():
            rl_items = sorted(
                (p for p in root_logs.iterdir() if p.is_file() and p.suffix.lower() == ".log"),
                key=lambda p: p.stat().st_mtime,
                reverse=True,
            )
            for p in rl_items[:5]:
                rel_p = p.relative_to(root)
                if _is_skipped_userdata_path(rel_p):
                    continue
                try:
                    body, _sz, _mt, _tr = _read_tail_text(p, 131072)
                    files_out[f"{arc_prefix}/{rel_p.as_posix()}"] = anonymize_text(
                        body, username=username, home_dir=home, uid=uid
                    )
                except OSError:
                    continue

        sp_present = (root / "App/service-ports.json").is_file()
        if focus_pfx is not None:
            sp_pfx = focus_pfx / "drive_c/users/steamuser/AppData/Roaming/Wand/service-ports.json"
            if sp_pfx.is_file():
                sp_present = True
                try:
                    body, _tr = _read_head_text(sp_pfx, 8192)
                    files_out[f"{arc_prefix}/service-ports.json"] = anonymize_text(
                        body, username=username, home_dir=home, uid=uid
                    )
                except OSError:
                    pass

        meta_out[dir_name] = {
            "crash_files": crash_meta,
            "crashpad_count": crashpad_count,
            "crashpad_dumps": crashpad_meta,
            "trainer_count": trainer_count,
            "trainers": trainers_meta,
            "service_ports_present": sp_present,
        }

    return _anonymize_obj(meta_out, username=username, home_dir=home, uid=uid), files_out


def collect_system_health(*, home_dir: Path | None = None) -> str:
    """Collect read-only system health snapshot with short timeouts."""
    username, home, uid = _resolve_identity(home_dir)
    lines: list[str] = ["=== System Health ==="]

    wl_bin = shutil.which("wandlinux")
    if wl_bin:
        try:
            resolved = os.path.realpath(wl_bin)
        except OSError:
            resolved = wl_bin
        lines.append(f"wandlinux_bin: {wl_bin} (realpath={resolved})")
    else:
        lines.append("wandlinux_bin: missing")
    lines.append(f"wandlinux_version: {__version__}")

    decky_ver = _read_decky_version(home)
    lines.append(f"decky_plugin_version: {decky_ver or 'not found'}")

    umu_bin = shutil.which("umu-run")
    if umu_bin:
        rc, out = _run_cmd([umu_bin, "--version"], timeout=3.0)
        lines.append(f"umu-run --version (rc={rc}): {out.strip() or 'empty'}")
    else:
        lines.append("umu-run: missing")

    if shutil.which("flatpak"):
        rc, out = _run_cmd(
            ["flatpak", "info", launch.PROTONTRICKS_FLATPAK_ID], timeout=3.0
        )
        ver_lines = [ln.strip() for ln in out.splitlines() if ln.strip().startswith("Version:")]
        lines.append(
            f"flatpak protontricks (rc={rc}): {ver_lines[0] if ver_lines else 'unavailable'}"
        )
    else:
        lines.append("flatpak: missing")

    ntsync = Path("/dev/ntsync")
    try:
        st = ntsync.stat()
        lines.append(f"/dev/ntsync: exists mode={oct(stat.S_IMODE(st.st_mode))}")
    except OSError:
        lines.append("/dev/ntsync: absent")

    rc, free_out = _run_cmd(["free", "-h"], timeout=3.0)
    lines.append(f"--- free -h (rc={rc}) ---")
    lines.append(free_out.strip() or "unavailable")

    rc, df_out = _run_cmd(["df", "-h", str(home), "/tmp"], timeout=3.0)
    lines.append(f"--- df -h (rc={rc}) ---")
    lines.append(df_out.strip() or "unavailable")

    ws_detail = _list_wine_sockets_detail(uid)
    lines.append(f"--- /tmp/.wine-<uid> servers ({len(ws_detail)}) ---")
    for item in ws_detail:
        lines.append(
            f"  {item.get('name')} mtime={item.get('mtime_utc')} "
            f"mode={item.get('mode')} socket={item.get('has_socket')}"
        )

    return anonymize_text("\n".join(lines) + "\n", username=username, home_dir=home, uid=uid)


def collect_crash_info(*, home_dir: Path | None = None) -> tuple[str, dict[str, int]]:
    """Collect filtered coredumpctl and journalctl hints with short timeouts."""
    username, home, uid = _resolve_identity(home_dir)
    sections: list[str] = []
    counts = {
        "coredump_hits": 0,
        "user_journal_hits": 0,
        "kernel_journal_hits": 0,
    }

    # coredumpctl
    rc, out = _run_cmd(["coredumpctl", "list", "--no-pager", "-n", "30"], timeout=4.0)
    if rc == 0 and out.strip():
        raw_lines = out.splitlines()
        header = raw_lines[0] if raw_lines else ""
        hits = [ln for ln in raw_lines[1:] if _COREDUMP_RE.search(ln)]
        counts["coredump_hits"] = len(hits)
        body = [f"=== coredumpctl (matched {len(hits)}/{max(0, len(raw_lines) - 1)} lines) ==="]
        if header:
            body.append(header)
        body.extend(hits)
        sections.append(_cap_section("\n".join(body)))
    else:
        sections.append(f"=== coredumpctl ===\nunavailable (rc={rc})")

    # journalctl --user
    rc, out = _run_cmd(
        ["journalctl", "--user", "--no-pager", "-n", "250", "--since", "2 hours ago"],
        timeout=4.0,
    )
    if rc == 0 and out.strip():
        raw_lines = out.splitlines()
        hits = [ln for ln in raw_lines if _USER_JOURNAL_RE.search(ln)]
        counts["user_journal_hits"] = len(hits)
        body = [f"=== journalctl --user (matched {len(hits)}/{len(raw_lines)} lines) ==="]
        body.extend(hits)
        sections.append(_cap_section("\n".join(body)))
    else:
        sections.append(f"=== journalctl --user ===\nunavailable (rc={rc})")

    # journalctl -k
    rc, out = _run_cmd(
        ["journalctl", "-k", "--no-pager", "-n", "150", "--since", "2 hours ago"],
        timeout=4.0,
    )
    if rc == 0 and out.strip():
        raw_lines = out.splitlines()
        hits = [ln for ln in raw_lines if _KERNEL_JOURNAL_RE.search(ln)]
        counts["kernel_journal_hits"] = len(hits)
        body = [f"=== journalctl -k (matched {len(hits)}/{len(raw_lines)} lines) ==="]
        body.extend(hits)
        sections.append(_cap_section("\n".join(body)))
    else:
        sections.append("=== journalctl -k ===\nunavailable (permission/empty)")

    text = anonymize_text(
        "\n\n".join(sections) + "\n", username=username, home_dir=home, uid=uid
    )
    return text, counts


def _add_bytes(tf: tarfile.TarFile, arcname: str, data: bytes) -> None:
    info = tarfile.TarInfo(name=arcname)
    info.size = len(data)
    info.mode = 0o600
    tf.addfile(info, io.BytesIO(data))


def build_bundle(
    out_path: str | Path | None = None,
    *,
    appid: str | None = None,
    home_dir: Path | None = None,
    state_dir: Path | None = None,
    config_path: Path | None = None,
) -> Path:
    """Build an anonymized ``wandlinux-debug-<timestamp>.tar.gz`` atomically."""
    username, home, uid = _resolve_identity(home_dir)
    if out_path is None:
        ts = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
        dest = home / f"wandlinux-debug-{ts}.tar.gz"
    else:
        dest = Path(out_path).expanduser()
    dest.parent.mkdir(parents=True, exist_ok=True)

    summary = collect_summary(
        appid=appid,
        home_dir=home_dir,
        state_dir=state_dir,
        config_path=config_path,
    )
    focus_id = summary.get("focus_appid") or (str(appid) if appid else None)
    steam_root: Path | None = None
    try:
        steam_root = prefix.find_steam_root()
    except (prefix.PrefixError, OSError):
        steam_root = None
    focus_pfx: Path | None = None
    focus_proton: Path | None = None
    if focus_id:
        try:
            focus_pfx = prefix.find_prefix(str(focus_id), steam_root=steam_root)
        except (prefix.PrefixError, OSError):
            focus_pfx = None
        if steam_root is not None:
            try:
                focus_proton = prefix.resolve_proton(
                    appid=str(focus_id), wine_prefix=focus_pfx, steam_root=steam_root
                )
            except Exception:  # noqa: BLE001
                focus_proton = None

    processes_txt = collect_processes(appid=focus_id or appid, home_dir=home_dir)
    x11_txt = anonymize_text(
        collect_x11_windows(), username=username, home_dir=home, uid=uid
    )
    logs, log_meta = collect_logs_with_meta(state_dir=state_dir, home_dir=home_dir)
    prefix_health_txt, _symlink_info = collect_prefix_health(
        focus_id,
        steam_root=steam_root,
        focus_pfx=focus_pfx,
        focus_proton=focus_proton,
        home_dir=home_dir,
        steam_runtime=summary.get("steam_runtime"),
    )
    userdata_meta, userdata_files = collect_userdata(
        home_dir=home_dir, focus_pfx=focus_pfx
    )
    system_health_txt = collect_system_health(home_dir=home_dir)
    crash_info_txt, crash_counts = collect_crash_info(home_dir=home_dir)

    wemod_crash_total = sum(
        len(v.get("crash_files") or []) for v in userdata_meta.values() if isinstance(v, dict)
    )
    crashpad_total = sum(
        int(v.get("crashpad_count") or 0) for v in userdata_meta.values() if isinstance(v, dict)
    )
    summary["log_meta"] = log_meta
    summary["userdata"] = userdata_meta
    summary["crash_hints"] = {
        **crash_counts,
        "wemod_crash_files": wemod_crash_total,
        "crashpad_dumps": crashpad_total,
    }
    summary_json = json.dumps(summary, indent=2, sort_keys=True) + "\n"
    summary_txt = _format_summary_text(summary)

    fd, tmp_name = tempfile.mkstemp(
        dir=dest.parent, prefix=".wandlinux-debug-", suffix=".tar.gz.tmp"
    )
    os.close(fd)
    tmp_path = Path(tmp_name)
    try:
        with tarfile.open(tmp_path, mode="w:gz") as tf:
            _add_bytes(tf, "wandlinux-debug/summary.json", summary_json.encode("utf-8"))
            _add_bytes(tf, "wandlinux-debug/summary.txt", summary_txt.encode("utf-8"))
            _add_bytes(tf, "wandlinux-debug/processes.txt", processes_txt.encode("utf-8"))
            _add_bytes(tf, "wandlinux-debug/x11-windows.txt", x11_txt.encode("utf-8"))
            _add_bytes(
                tf, "wandlinux-debug/prefix-health.txt", prefix_health_txt.encode("utf-8")
            )
            _add_bytes(
                tf, "wandlinux-debug/system-health.txt", system_health_txt.encode("utf-8")
            )
            _add_bytes(
                tf, "wandlinux-debug/crash-info.txt", crash_info_txt.encode("utf-8")
            )
            for name, content in sorted(logs.items()):
                _add_bytes(tf, f"wandlinux-debug/logs/{name}", content.encode("utf-8"))
            for rel, content in sorted(userdata_files.items()):
                _add_bytes(tf, f"wandlinux-debug/{rel}", content.encode("utf-8"))
            if steam_root is not None:
                try:
                    host_vdf = steam_root / "steamapps/libraryfolders.vdf"
                    if host_vdf.is_file():
                        vdf_txt = anonymize_text(
                            host_vdf.read_text(encoding="utf-8", errors="replace"),
                            username=username,
                            home_dir=home,
                            uid=uid,
                        )
                        _add_bytes(
                            tf,
                            "wandlinux-debug/steam-libraryfolders.vdf",
                            vdf_txt.encode("utf-8"),
                        )
                except OSError:
                    pass
            if focus_pfx is not None:
                try:
                    lib_vdf = (
                        focus_pfx
                        / "drive_c/Program Files (x86)/Steam/steamapps/libraryfolders.vdf"
                    )
                    if lib_vdf.is_file():
                        vdf_txt = anonymize_text(
                            lib_vdf.read_text(encoding="utf-8", errors="replace"),
                            username=username,
                            home_dir=home,
                            uid=uid,
                        )
                        _add_bytes(
                            tf,
                            "wandlinux-debug/prefix-libraryfolders.vdf",
                            vdf_txt.encode("utf-8"),
                        )
                except OSError:
                    pass
        os.chmod(tmp_path, 0o600)
        os.replace(tmp_path, dest)
    except Exception:
        tmp_path.unlink(missing_ok=True)
        raise
    return dest
