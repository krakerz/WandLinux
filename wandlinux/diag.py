"""Anonymized diagnostics bundle builder for WandLinux."""

from __future__ import annotations

import ctypes
import io
import json
import os
import pwd
import re
import shutil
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
    "STEAM_COMPAT_MOUNTS",
    "PROTON_VERSION",
    "PROTONPATH",
    "PROTON_VERB",
    "GAMEID",
    "WINEPREFIX",
    "WINEFSYNC",
    "WINEESYNC",
    "WINENTSYNC",
    "WINEDLLOVERRIDES",
    "VK_LOADER_LAYERS_DISABLE",
    "VK_LOADER_LAYERS_ALLOW",
    "ENABLE_GAMESCOPE_WSI",
    "DISABLE_LSFGVK",
    "DISABLE_LSFG",
)

_SECRET_KEYS = (
    r"(?:access[_-]?token|refresh[_-]?token|client[_-]?secret|api[_-]?key|"
    r"auth[_-]?key|session[_-]?id|password|passwd|credential|secret|token)"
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


def _list_wine_sockets(uid: int | None, tmp_dir: Path = Path("/tmp")) -> list[str]:
    if uid is None:
        return []
    wine_dir = tmp_dir / f".wine-{int(uid)}"
    return [f".wine-<uid>/{name}" for name in _list_sockets(wine_dir, ("server-",))]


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
    if (pt_is_fp or fp_installed or not pt_path) and steam_root is not None:
        try:
            focus_id = str(appid) if appid else None
            focus_pfx: Path | None = None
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
                proton_dir = prefix.resolve_proton(
                    appid=focus_id, wine_prefix=focus_pfx, steam_root=steam_root
                )
                if proton_dir is not None:
                    entry = prefix.find_proton_runtime(proton_dir, steam_root=steam_root)
                    if entry is not None:
                        slr_entry = str(entry)
        except Exception:  # noqa: BLE001 - diagnostics must never fail
            slr_entry = None

    raw: dict[str, Any] = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "wandlinux_version": __version__,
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
        "wine_sockets": _list_wine_sockets(uid),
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
        "focus_appid": str(appid) if appid else None,
        "running_targets": running_out,
    }
    return _anonymize_obj(raw, username=username, home_dir=home, uid=uid)


def _format_summary_text(summary: dict[str, Any]) -> str:
    lines = [
        f"WandLinux Diagnostics ({summary.get('generated_at', '')})",
        f"Version: {summary.get('wandlinux_version', '')}",
        f"Python: {summary.get('python_version', '')}",
    ]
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
        if appid_str:
            env = env_reader(pid)
            appid_match = (
                env.get("SteamAppId") == appid_str
                or env.get("STEAM_COMPAT_APP_ID") == appid_str
            )
        if not kw_match and not appid_match:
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


def collect_logs(
    state_dir: Path | None = None,
    max_files: int = 10,
    max_bytes: int = 262144,
    *,
    home_dir: Path | None = None,
) -> dict[str, str]:
    """Read and anonymize the newest ``*.log`` files from ``state_dir``."""
    username, home, uid = _resolve_identity(home_dir)
    sdir = Path(state_dir) if state_dir is not None else _default_state_dir(home_dir)
    if not sdir.is_dir():
        return {}
    try:
        candidates = [p for p in sdir.iterdir() if p.is_file() and p.suffix == ".log"]
    except OSError:
        return {}
    candidates.sort(key=lambda p: p.stat().st_mtime, reverse=True)
    out: dict[str, str] = {}
    for p in candidates[:max_files]:
        try:
            size = p.stat().st_size
            with p.open("rb") as f:
                truncated = size > max_bytes
                if truncated:
                    f.seek(size - max_bytes)
                raw = f.read(max_bytes)
        except OSError:
            continue
        text = raw.decode("utf-8", errors="replace")
        if truncated:
            text = "... (truncated earlier output)\n" + text
        out[p.name] = anonymize_text(text, username=username, home_dir=home, uid=uid)
    return out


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
    summary_json = json.dumps(summary, indent=2, sort_keys=True) + "\n"
    summary_txt = _format_summary_text(summary)
    processes_txt = collect_processes(appid=appid, home_dir=home_dir)
    x11_txt = anonymize_text(
        collect_x11_windows(), username=username, home_dir=home, uid=uid
    )
    logs = collect_logs(state_dir=state_dir, home_dir=home_dir)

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
            for name, content in sorted(logs.items()):
                _add_bytes(tf, f"wandlinux-debug/logs/{name}", content.encode("utf-8"))
            if appid:
                try:
                    pfx = prefix.find_prefix(str(appid))
                    lib_vdf = pfx / "drive_c/Program Files (x86)/Steam/steamapps/libraryfolders.vdf"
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
                except (prefix.PrefixError, OSError):
                    pass
        os.chmod(tmp_path, 0o600)
        os.replace(tmp_path, dest)
    except Exception:
        tmp_path.unlink(missing_ok=True)
        raise
    return dest
