"""Launch WeMod inside a Proton prefix via protontricks-launch."""

from __future__ import annotations

import os
import shutil
import signal
import subprocess
from pathlib import Path

from . import extract, prefix

DEFAULT_GRACE_SECONDS = 2.0

PROTONTRICKS_FLATPAK_ID = "com.github.Matoking.protontricks"

_FLATPAK_FORWARD_ENV = (
    "PROTON_VERSION",
    "SteamAppId",
    "SteamGameId",
    "WINEDLLOVERRIDES",
    "VK_LOADER_LAYERS_DISABLE",
    "VK_LOADER_LAYERS_ALLOW",
    "ENABLE_GAMESCOPE_WSI",
    "DISABLE_LSFGVK",
    "DISABLE_LSFG",
    "DISPLAY",
    "WAYLAND_DISPLAY",
)

# Chromium's sandbox attributes are unsupported by Wine/Proton's
# CreateProcessInternalW, so the GPU process dies with
# "GPU process launch failed: error_code=43" and no window appears.
# `--no-sandbox` skips them and is required on every launch.
DEFAULT_CHROMIUM_ARGS = ("--no-sandbox",)


class LaunchError(Exception):
    pass


# Steam's launch environment (Steam Linux Runtime library paths, the overlay
# preload, Proton's WINEDLLPATH) is meant for the game, not for a second Wine
# process started by protontricks. Inherited, it breaks OpenGL in WeMod's
# Chromium ("Failed to find a suitable pixel format") so no window appears.
# Performance/HUD/frame-gen/upscaler hooks from Steam Launch Options (lsfg-vk,
# MangoHud, vkBasalt, obs-vkcapture, DXVK HUD/FPS caps, etc.) must likewise stay
# on the game and never hook WeMod's Chromium swapchain or input.
_SCRUB_VARS = (
    "LD_LIBRARY_PATH",
    "LD_PRELOAD",
    "LD_AUDIT",
    "SYSTEM_LD_LIBRARY_PATH",
    "STEAM_RUNTIME",
    "STEAM_RUNTIME_LIBRARY_PATH",
    "WINEDLLPATH",
    # Vulkan layer injection / search-path overrides (VK_INSTANCE_LAYERS and
    # VK_LOADER_LAYERS_ENABLE take precedence over VK_LOADER_LAYERS_DISABLE).
    "VK_INSTANCE_LAYERS",
    "VK_LOADER_LAYERS_ENABLE",
    "VK_LOADER_LAYERS_ALLOW",
    "VK_LOADER_LAYERS_DISABLE",
    "VK_LAYER_PATH",
    "VK_ADD_LAYER_PATH",
    "VK_IMPLICIT_LAYER_PATH",
    "VK_ADD_IMPLICIT_LAYER_PATH",
    # Game HUDs, FPS caps, and Proton display tweaks meant only for the game.
    "GALLIUM_HUD",
    "MESA_OVERLAY_CONFIG",
    "DXVK_HUD",
    "DXVK_FRAME_RATE",
    "DXVK_CONFIG",
    "DXVK_CONFIG_FILE",
    "VKD3D_CONFIG",
    "WINE_FULLSCREEN_FSR",
    "WINE_FULLSCREEN_FSR_STRENGTH",
    "PROTON_ENABLE_HDR",
    "PROTON_FSR4_UPGRADE",
    "PROTON_ENABLE_NVAPI",
    "PROTON_ENABLE_NGX_UPDATER",
    "ENABLE_VKBASALT",
    "OBS_USE_EGL",
)

_SCRUB_PREFIXES = (
    "ENABLE_VK_LAYER_",
    "LSFG",
    "ENABLE_LSFG",
    "MANGOHUD",
    "VKBASALT",
    "OBS_VKCAPTURE",
)

# Blanket-disable all implicit and explicit Vulkan layers for WeMod's process
# via the Khronos Vulkan Loader (1.3.234+), so unknown/future frame-gen, HUD,
# or post-processing layers cannot hook WeMod. Keep Mesa's device selector so
# multi-GPU systems still pick the primary GPU (harmless on Steam Deck APU).
_VK_LAYERS_DISABLE = "~all~"
_VK_LAYERS_ALLOW = "VK_LAYER_MESA_device_select"

# Steam/Bazzite exports WINEDLLOVERRIDES=dxgi=n for games. Inherited alone, it
# pairs DXVK's dxgi with Wine's builtin d3d11, which aborts on the missing
# dxgi.dll.DXGID3D10CreateDevice and crash-loops WeMod's Chromium GPU process.
# The launch path sets d3d11 and dxgi together instead (DXVK_DLL_OVERRIDES).
_SCRUB_DLL_OVERRIDES = frozenset({"dxgi"})


def _strip_dll_overrides(value: str, drop: frozenset[str]) -> str:
    """Remove DLL names in ``drop`` from a WINEDLLOVERRIDES string."""
    kept_entries: list[str] = []
    for entry in value.split(";"):
        if not entry.strip():
            continue
        if "=" in entry:
            names_part, mode = entry.split("=", 1)
            kept_names = [
                n.strip()
                for n in names_part.split(",")
                if n.strip() and n.strip().lower().removesuffix(".dll") not in drop
            ]
            if kept_names:
                kept_entries.append(f"{','.join(kept_names)}={mode}")
        else:
            if entry.strip().lower().removesuffix(".dll") not in drop:
                kept_entries.append(entry.strip())
    return ";".join(kept_entries)


def clean_env(env: dict[str, str] | None = None) -> dict[str, str]:
    """Copy of ``env`` isolated from Steam-runtime, Vulkan layers, and game HUD/frame-gen hooks."""
    out = dict(os.environ if env is None else env)
    for k in _SCRUB_VARS:
        out.pop(k, None)
    for k in [k for k in out if k.startswith(_SCRUB_PREFIXES)]:
        out.pop(k, None)
    if "WINEDLLOVERRIDES" in out:
        cleaned = _strip_dll_overrides(out["WINEDLLOVERRIDES"], _SCRUB_DLL_OVERRIDES)
        if cleaned:
            out["WINEDLLOVERRIDES"] = cleaned
        else:
            out.pop("WINEDLLOVERRIDES", None)
    if out.get("WANDLINUX_KEEP_LAYERS") != "1":
        out["VK_LOADER_LAYERS_DISABLE"] = _VK_LAYERS_DISABLE
        out["VK_LOADER_LAYERS_ALLOW"] = _VK_LAYERS_ALLOW
        out["ENABLE_GAMESCOPE_WSI"] = "0"
    # Belt-and-suspenders for older Vulkan loaders (<1.3.234) or layers with custom toggles.
    out["DISABLE_LSFGVK"] = "1"
    out["DISABLE_LSFG"] = "1"
    if "PATH" in out:
        out["PATH"] = ":".join(
            p for p in out["PATH"].split(":") if p and "/steam-runtime" not in p
        )
    return out


# Wand 12.x renders through ANGLE/D3D11. In a Proton prefix d3d11/dxgi are DXVK
# (native overrides), under which the window stays white or black; Wine's
# builtin wined3d renders fine. Verified: a plain-Wine prefix works, the Proton
# prefix does not. The override is per-process, so the game keeps DXVK.
WAND_DLL_OVERRIDES = "d3d11,d3d10core,d3d9,dxgi=b"

# WeMod 11.x is the opposite: it needs DXVK. protontricks sets these overrides
# itself, but `proton runinprefix` skips Proton's setup_prefix(), the only place
# that enables DXVK. WeMod then gets Wine's builtin wined3d and its window stays
# white under Proton 11.0.
DXVK_DLL_OVERRIDES = "d3d11,d3d10core,d3d9,dxgi=n"


def _wants_dxvk(wemod_exe: Path, env: dict[str, str]) -> bool:
    """True if this build should render through DXVK (``WANDLINUX_D3D`` overrides)."""
    flavor = extract.detect_flavor(Path(wemod_exe).parent)
    return env.get("WANDLINUX_D3D", "builtin" if flavor == "wand" else "dxvk") == "dxvk"


def _prefix_has_dxvk(wine_prefix: Path) -> bool:
    """True if the prefix's d3d11 and dxgi are DXVK, not Wine's own (PROTON_USE_WINED3D)."""
    for name in ("d3d11.dll", "dxgi.dll"):
        try:
            with open(wine_prefix / "drive_c/windows/system32" / name, "rb") as f:
                head = f.read(0x60)
        except OSError:
            return False
        # Wine marks its own DLLs right after the DOS header:
        # "Wine builtin DLL" or "Wine placeholder DLL".
        if not head.startswith(b"MZ") or head[0x40:].startswith(b"Wine "):
            return False
    return True


def launch_env(wemod_exe: Path, env: dict[str, str] | None = None) -> dict[str, str]:
    """Cleaned environment, plus builtin-D3D overrides for 12.x (Wand.exe) builds."""
    out = clean_env(env)
    if (
        extract.detect_flavor(Path(wemod_exe).parent) == "wand"
        and out.get("WANDLINUX_D3D", "builtin") != "dxvk"
    ):
        prev = out.get("WINEDLLOVERRIDES")
        out["WINEDLLOVERRIDES"] = f"{prev};{WAND_DLL_OVERRIDES}" if prev else WAND_DLL_OVERRIDES
    return out


def has_flatpak_protontricks() -> bool:
    """Return True if the Flatpak build of protontricks is installed."""
    if shutil.which("flatpak") is None:
        return False
    try:
        res = subprocess.run(
            ["flatpak", "info", PROTONTRICKS_FLATPAK_ID],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=5,
            check=False,
        )
        return res.returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def _is_flatpak_wrapper(path: str) -> bool:
    """Return True if ``path`` is a shell wrapper delegating to Flatpak protontricks."""
    try:
        raw = Path(path).read_bytes()[:16384]
    except OSError:
        return False
    if b"\x00" in raw:
        return False
    text = raw.decode("utf-8", "ignore")
    return PROTONTRICKS_FLATPAK_ID in text and "flatpak" in text


def find_protontricks_launch() -> list[str] | None:
    """Locate ``protontricks-launch``, bypassing bare Flatpak shims so args can be forwarded."""
    native = shutil.which("protontricks-launch")
    if native is not None:
        if _is_flatpak_wrapper(native) and shutil.which("flatpak") is not None:
            return [
                "flatpak",
                "run",
                "--command=protontricks-launch",
                PROTONTRICKS_FLATPAK_ID,
            ]
        return ["protontricks-launch"]
    if has_flatpak_protontricks():
        return [
            "flatpak",
            "run",
            "--command=protontricks-launch",
            PROTONTRICKS_FLATPAK_ID,
        ]
    return None


def flatpak_run_args(
    wemod_exe: Path,
    env: dict[str, str],
    steam_root: Path | None = None,
    wine_prefix: Path | None = None,
) -> list[str]:
    """Build extra ``flatpak run`` options for filesystem access and env forwarding."""
    args: list[str] = []
    home = Path.home().resolve()
    mounted: list[Path] = []

    def _add_mount(path: Path) -> None:
        resolved = path.resolve()
        if str(resolved) == "/" or resolved == home:
            return
        if any(resolved == m or m in resolved.parents for m in mounted):
            return
        mounted.append(resolved)
        args.append(f"--filesystem={resolved}")

    share_dir = Path(wemod_exe).resolve().parent
    if share_dir.parent.name == "wandlinux":
        share_dir = share_dir.parent
    _add_mount(share_dir)
    if steam_root is not None and Path(steam_root).exists():
        # Bazzite/ostree symlinks /home -> /var/home; pass the resolved Steam
        # root explicitly so Flatpak protontricks sees it regardless of manifest.
        _add_mount(Path(steam_root))
    if wine_prefix is not None and Path(wine_prefix).exists():
        _add_mount(Path(wine_prefix).parent)
    for key in _FLATPAK_FORWARD_ENV:
        val = env.get(key)
        if val:
            args.append(f"--env={key}={val}")
    return args


def build_command(
    appid: str | int,
    wemod_exe: Path,
    extra_args: list[str],
    launcher: list[str] | None = None,
    flatpak_args: list[str] | None = None,
) -> list[str]:
    args = list(extra_args)
    for flag in DEFAULT_CHROMIUM_ARGS:
        if flag not in args:
            args.append(flag)
    cmd = list(launcher) if launcher else ["protontricks-launch"]
    if cmd[0] == "flatpak" and flatpak_args:
        cmd = [*cmd[:-1], *flatpak_args, cmd[-1]]
    return [*cmd, "--appid", str(appid), str(wemod_exe), *args]


def _spawn(cmd: list[str], env: dict[str, str], grace_seconds: float) -> subprocess.Popen:
    try:
        proc = subprocess.Popen(cmd, start_new_session=True, env=env)
    except OSError as e:
        raise LaunchError(f"could not start {cmd[0]}: {e}") from e
    if grace_seconds > 0:
        try:
            proc.wait(timeout=grace_seconds)
        except subprocess.TimeoutExpired:
            return proc
        if proc.returncode:
            raise LaunchError(
                f"WeMod exited immediately (code {proc.returncode}); "
                "check the Proton prefix and the launcher output"
            )
    return proc


def build_umu_command(wemod_exe: Path, extra_args: list[str]) -> list[str]:
    args = list(extra_args)
    for flag in DEFAULT_CHROMIUM_ARGS:
        if flag not in args:
            args.append(flag)
    return ["umu-run", str(wemod_exe), *args]


def umu_env(
    wine_prefix: Path,
    proton: Path,
    wemod_exe: Path,
    gameid: str | None = None,
    env: dict[str, str] | None = None,
) -> dict[str, str]:
    """Environment for ``umu-run`` joining a standalone (non-Steam) Proton prefix."""
    out = launch_env(wemod_exe, env)
    out["WINEPREFIX"] = str(wine_prefix)
    out["PROTONPATH"] = str(proton)
    # umu's default verb, waitforexitandrun, waits for the prefix's running wineserver
    # (the game) to exit before starting; `run` joins it immediately.
    out.setdefault("PROTON_VERB", "run")
    if gameid:
        out["GAMEID"] = gameid
    return out


def launch_wemod_umu(
    wine_prefix: Path,
    proton: Path,
    wemod_exe: Path,
    extra_args: list[str] | None = None,
    gameid: str | None = None,
    grace_seconds: float = DEFAULT_GRACE_SECONDS,
) -> subprocess.Popen:
    """Start WeMod in a non-Steam Proton prefix through ``umu-run`` (same Proton as the game)."""
    if shutil.which("umu-run") is None:
        raise LaunchError("umu-run not found on PATH (install umu-launcher)")
    if not Path(wemod_exe).is_file():
        raise LaunchError(f"WeMod.exe not found: {wemod_exe} (run `wandlinux setup`)")
    return _spawn(
        build_umu_command(wemod_exe, extra_args or []),
        umu_env(wine_prefix, proton, wemod_exe, gameid),
        grace_seconds,
    )


def build_slr_command(
    entry_point: Path,
    proton: Path,
    wemod_exe: Path,
    extra_args: list[str],
) -> list[str]:
    """Build a host Steam Linux Runtime ``_v2-entry-point`` + ``proton runinprefix`` command."""
    args = list(extra_args)
    for flag in DEFAULT_CHROMIUM_ARGS:
        if flag not in args:
            args.append(flag)
    return [
        str(entry_point),
        "--verb=run",
        "--",
        str(proton / "proton"),
        "runinprefix",
        str(wemod_exe),
        *args,
    ]


def _running_wineserver_sync_env(
    wine_prefix: Path,
    proc_root: Path = Path("/proc"),
) -> dict[str, str]:
    """Mirror disabled fsync/esync/ntsync flags from a running wineserver for ``wine_prefix``."""
    try:
        target = wine_prefix.resolve()
    except OSError:
        target = wine_prefix
    try:
        entries = os.listdir(proc_root)
    except OSError:
        return {}
    pairs = (
        ("WINEFSYNC", "PROTON_NO_FSYNC"),
        ("WINEESYNC", "PROTON_NO_ESYNC"),
        ("WINENTSYNC", "PROTON_NO_NTSYNC"),
    )
    for entry in entries:
        if not entry.isdigit():
            continue
        try:
            cmdline = (proc_root / entry / "cmdline").read_bytes()
        except OSError:
            continue
        argv = cmdline.rstrip(b"\0").split(b"\0")
        if not argv or Path(argv[0].decode("utf-8", "replace")).name != "wineserver":
            continue
        try:
            raw_env = (proc_root / entry / "environ").read_bytes()
        except OSError:
            continue
        penv: dict[str, str] = {}
        for item in raw_env.split(b"\0"):
            if b"=" not in item:
                continue
            k, v = item.split(b"=", 1)
            penv[k.decode("utf-8", "replace")] = v.decode("utf-8", "replace")
        cands: list[Path] = []
        if wp := penv.get("WINEPREFIX"):
            cands.append(Path(wp))
        if compat := penv.get("STEAM_COMPAT_DATA_PATH"):
            cands.append(Path(compat) / "pfx")
        matched = False
        for cand in cands:
            try:
                if cand.resolve() == target:
                    matched = True
                    break
            except OSError:
                if cand == target:
                    matched = True
                    break
        if not matched:
            continue
        out: dict[str, str] = {}
        for wine_key, proton_no_key in pairs:
            no_val = penv.get(proton_no_key, "")
            if penv.get(wine_key) == "0" or (no_val and no_val != "0"):
                out[proton_no_key] = "1"
        return out
    return {}


def slr_env(
    compat_dir: Path,
    proton: Path,
    wemod_exe: Path,
    appid: str | int,
    steam_root: Path,
    env: dict[str, str] | None = None,
    proc_root: Path = Path("/proc"),
) -> dict[str, str]:
    """Environment for host Steam Linux Runtime ``_v2-entry-point`` + ``proton runinprefix``."""
    out = launch_env(wemod_exe, env)
    if _wants_dxvk(wemod_exe, out) and _prefix_has_dxvk(compat_dir / "pfx"):
        prev = out.get("WINEDLLOVERRIDES")
        out["WINEDLLOVERRIDES"] = f"{prev};{DXVK_DLL_OVERRIDES}" if prev else DXVK_DLL_OVERRIDES
    out.pop("WINEPREFIX", None)
    out.pop("UMU_ID", None)
    xa = out.get("XAUTHORITY")
    if xa and not Path(xa).exists():
        out.pop("XAUTHORITY", None)
    out["STEAM_COMPAT_DATA_PATH"] = str(compat_dir)
    out["STEAM_COMPAT_CLIENT_INSTALL_PATH"] = str(steam_root)
    if str(appid).isdigit():
        appid_s = str(appid)
        out["STEAM_COMPAT_APP_ID"] = appid_s
        out["SteamAppId"] = appid_s
        out["SteamGameId"] = appid_s
    mounts: list[str] = []
    seen_mounts: set[str] = set()
    existing = out.get("STEAM_COMPAT_MOUNTS", "")
    for item in existing.split(":"):
        if item and item not in seen_mounts:
            seen_mounts.add(item)
            mounts.append(item)
    for raw_path in (Path(wemod_exe).parent, Path(proton)):
        try:
            resolved = str(raw_path.resolve())
        except OSError:
            resolved = str(raw_path)
        if resolved and resolved not in seen_mounts:
            seen_mounts.add(resolved)
            mounts.append(resolved)
    if mounts:
        out["STEAM_COMPAT_MOUNTS"] = ":".join(mounts)
    for k, v in _running_wineserver_sync_env(compat_dir / "pfx", proc_root=proc_root).items():
        out.setdefault(k, v)
    return out


def slr_steam_target(
    appid: str | int,
    wine_prefix: Path | None,
    proton: Path | None,
    launcher: list[str] | None,
    steam_root: Path | None = None,
) -> tuple[Path, Path, Path, Path] | None:
    """Return ``(entry_point, compat_dir, proton, steam_root)`` to bypass Flatpak protontricks."""
    if launcher is not None and launcher[0] != "flatpak":
        return None
    if wine_prefix is None or proton is None or not (proton / "proton").is_file():
        return None
    try:
        resolved_steam = (
            prefix.find_steam_root(steam_root)
            if steam_root is not None
            else prefix.find_steam_root()
        )
    except prefix.PrefixError:
        return None
    entry_point = prefix.find_proton_runtime(proton, steam_root=resolved_steam)
    if entry_point is None:
        return None
    compat_dir = wine_prefix.parent if wine_prefix.name == "pfx" else wine_prefix
    return entry_point, compat_dir, proton, resolved_steam


def launch_wemod_slr(
    entry_point: Path,
    compat_dir: Path,
    proton: Path,
    wemod_exe: Path,
    appid: str | int,
    steam_root: Path,
    extra_args: list[str] | None = None,
    grace_seconds: float = DEFAULT_GRACE_SECONDS,
) -> subprocess.Popen:
    """Start WeMod in a Steam Proton prefix via Steam Linux Runtime ``_v2-entry-point``."""
    if not Path(wemod_exe).is_file():
        raise LaunchError(f"WeMod.exe not found: {wemod_exe} (run `wandlinux setup`)")
    env = slr_env(compat_dir, proton, wemod_exe, appid, steam_root)
    args = list(extra_args or [])
    if (
        "--disable-gpu" not in args
        and _wants_dxvk(wemod_exe, env)
        and not _prefix_has_dxvk(compat_dir / "pfx")
    ):
        # No DXVK in the prefix: wined3d would leave the window white, but
        # Chromium's software renderer still draws it.
        args.append("--disable-gpu")
    return _spawn(build_slr_command(entry_point, proton, wemod_exe, args), env, grace_seconds)


def run_in_prefix(
    appid: str | int,
    wemod_exe: Path,
    args: list[str],
    steam_root: str | os.PathLike | None = None,
    timeout: float = 15.0,
) -> tuple[int, str] | None:
    """Run one of Wine's console tools in the running game's Wine session.

    Returns ``(exit code, stdout)``, or None if it can't start or doesn't finish.
    """
    try:
        root = prefix.find_steam_root(steam_root)
        pfx = prefix.find_prefix(str(appid), root)
    except prefix.PrefixError:
        return None
    proton = prefix.resolve_proton(appid=str(appid), wine_prefix=pfx, steam_root=root)
    target = slr_steam_target(appid, pfx, proton, None, steam_root=root)
    if target is None:
        return None
    entry_point, compat_dir, proton, root = target
    env = slr_env(compat_dir, proton, wemod_exe, appid, root)
    env["PROTON_LOG"] = "0"  # Proton would replace the game's own log
    cmd = [str(entry_point), "--verb=run", "--", str(proton / "proton"), "runinprefix", *args]
    try:
        proc = subprocess.Popen(
            cmd,
            env=env,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )
    except OSError:
        return None
    try:
        out, _ = proc.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        os.killpg(proc.pid, signal.SIGKILL)
        proc.wait()
        return None
    return proc.returncode, out.replace(b"\0", b"").decode("utf-8", "replace")


def umu_steam_target(
    appid: str | int,
    wine_prefix: Path | None,
    proton: Path | None,
    launcher: list[str] | None,
) -> tuple[Path, Path, str | None] | None:
    """Return ``(compat_dir, proton, gameid)`` to bypass Flatpak protontricks via ``umu-run``."""
    if launcher is not None and launcher[0] != "flatpak":
        return None
    if shutil.which("umu-run") is None:
        return None
    if wine_prefix is None or proton is None or not proton.is_dir():
        return None
    compat_dir = wine_prefix.parent if wine_prefix.name == "pfx" else wine_prefix
    gameid = f"umu-{appid}" if str(appid).isdigit() else None
    return compat_dir, proton, gameid


def launch_wemod(
    appid: str | int,
    wemod_exe: Path,
    extra_args: list[str] | None = None,
    grace_seconds: float = DEFAULT_GRACE_SECONDS,
    proton: Path | None = None,
    steam_root: Path | None = None,
) -> subprocess.Popen:
    """Start WeMod detached. Raise if protontricks-launch fails immediately.

    ``protontricks-launch`` stays alive for the lifetime of the Windows process.
    If it exits within ``grace_seconds`` with a non-zero code, the launch failed
    (missing Proton runtime, bad prefix, ...), so surface that instead of
    reporting success. A zero exit is accepted: some launchers detach and return.
    """
    launcher = find_protontricks_launch()
    if not Path(wemod_exe).is_file():
        raise LaunchError(f"WeMod.exe not found: {wemod_exe} (run `wandlinux setup`)")
    env = launch_env(wemod_exe)
    pfx: Path | None = None
    needs_pfx = (
        ("PROTON_VERSION" not in env and proton is None)
        or launcher is None
        or launcher[0] == "flatpak"
    )
    if needs_pfx:
        try:
            pfx = prefix.find_prefix(str(appid), steam_root)
        except prefix.PrefixError:
            pfx = None
    if proton is None and (
        "PROTON_VERSION" not in env or launcher is None or launcher[0] == "flatpak"
    ):
        proton = prefix.resolve_proton(
            appid=str(appid), wine_prefix=pfx, steam_root=steam_root
        )
    resolved_steam = steam_root
    if (launcher is None or launcher[0] == "flatpak") and resolved_steam is None:
        try:
            resolved_steam = prefix.find_steam_root()
        except prefix.PrefixError:
            resolved_steam = None
    slr_target = slr_steam_target(
        appid, pfx, proton, launcher, steam_root=resolved_steam
    )
    if slr_target is not None:
        return launch_wemod_slr(
            slr_target[0],
            slr_target[1],
            slr_target[2],
            wemod_exe,
            appid,
            slr_target[3],
            extra_args,
            grace_seconds=grace_seconds,
        )
    umu_target = umu_steam_target(appid, pfx, proton, launcher)
    if umu_target is not None:
        return launch_wemod_umu(
            umu_target[0],
            umu_target[1],
            wemod_exe,
            extra_args,
            gameid=umu_target[2],
            grace_seconds=grace_seconds,
        )
    if launcher is None:
        raise LaunchError(
            "protontricks-launch not found on PATH or as Flatpak "
            "(install protontricks or com.github.Matoking.protontricks)"
        )
    if "PROTON_VERSION" not in env and proton is not None:
        env["PROTON_VERSION"] = prefix.proton_display_name(
            proton, steam_root=steam_root
        )
    if str(appid).isdigit():
        env.setdefault("SteamAppId", str(appid))
        env.setdefault("SteamGameId", str(appid))
    fp_args = (
        flatpak_run_args(wemod_exe, env, steam_root=resolved_steam, wine_prefix=pfx)
        if launcher[0] == "flatpak"
        else None
    )
    return _spawn(
        build_command(
            appid,
            wemod_exe,
            extra_args or [],
            launcher=launcher,
            flatpak_args=fp_args,
        ),
        env,
        grace_seconds,
    )
