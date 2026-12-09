"""Launch WeMod inside a Proton prefix via protontricks-launch."""

from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

from . import extract, prefix

DEFAULT_GRACE_SECONDS = 2.0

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


def clean_env(env: dict[str, str] | None = None) -> dict[str, str]:
    """Copy of ``env`` isolated from Steam-runtime, Vulkan layers, and game HUD/frame-gen hooks."""
    out = dict(os.environ if env is None else env)
    for k in _SCRUB_VARS:
        out.pop(k, None)
    for k in [k for k in out if k.startswith(_SCRUB_PREFIXES)]:
        out.pop(k, None)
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


def build_command(appid: str | int, wemod_exe: Path, extra_args: list[str]) -> list[str]:
    args = list(extra_args)
    for flag in DEFAULT_CHROMIUM_ARGS:
        if flag not in args:
            args.append(flag)
    return ["protontricks-launch", "--appid", str(appid), str(wemod_exe), *args]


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
    if shutil.which("protontricks-launch") is None:
        raise LaunchError("protontricks-launch not found on PATH (install protontricks)")
    if not Path(wemod_exe).is_file():
        raise LaunchError(f"WeMod.exe not found: {wemod_exe} (run `wandlinux setup`)")
    env = launch_env(wemod_exe)
    if "PROTON_VERSION" not in env:
        if proton is None:
            pfx: Path | None = None
            try:
                pfx = prefix.find_prefix(str(appid), steam_root)
            except prefix.PrefixError:
                pfx = None
            proton = prefix.resolve_proton(
                appid=str(appid), wine_prefix=pfx, steam_root=steam_root
            )
        if proton is not None:
            env["PROTON_VERSION"] = prefix.proton_display_name(
                proton, steam_root=steam_root
            )
    if str(appid).isdigit():
        env.setdefault("SteamAppId", str(appid))
        env.setdefault("SteamGameId", str(appid))
    return _spawn(
        build_command(appid, wemod_exe, extra_args or []),
        env,
        grace_seconds,
    )
