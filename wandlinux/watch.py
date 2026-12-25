"""Close WeMod automatically when the attached game exits.

``wandlinux attach`` launches WeMod into the game's prefix, but nothing ties the
two lifetimes together: quit the game and WeMod stays open (window, GPU process,
auxiliary service), and the next launch has to fight the leftover instance.

This module is a small detached watchdog. It polls ``/proc`` for the game's
executable (located via the app's ``appmanifest_<appid>.acf``), waits until the
game has actually started, then terminates WeMod a few seconds after the game
exits. It also exits on its own if WeMod disappears first, so a manually closed
WeMod never leaves a watcher behind.
"""

from __future__ import annotations

import argparse
import json
import math
import os
import re
import signal
import subprocess
import sys
import time
from pathlib import Path

from . import prefix, reporters

MODULE_MARKER = "wandlinux.watch"
DEFAULT_INTERVAL = 3.0
DEFAULT_GRACE = 5.0
DEFAULT_START_TIMEOUT = 90.0
KILL_TIMEOUT = 5.0
STOP_TIMEOUT = 2.0
DEFAULT_GAME_TIMEOUT = 600.0  # how long to wait for the game before giving up
GAME_SETTLE = 5.0  # let the game's wineserver finish starting before joining it


def _ts() -> str:
    return time.strftime("[%H:%M:%S]", time.gmtime())


def config_path() -> Path:
    """Return the user WandLinux config file path."""
    xdg = os.environ.get("XDG_CONFIG_HOME")
    base = Path(xdg).expanduser() if xdg else Path.home() / ".config"
    return base / "wandlinux" / "config.json"


def _parse_delay(raw: object) -> float | None:
    if isinstance(raw, bool) or raw is None:
        return None
    try:
        val = float(raw)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return None
    if not math.isfinite(val):
        return None
    return max(0.0, min(60.0, val))


def configured_launch_delay(default: float = GAME_SETTLE) -> float:
    """Return the configured WeMod launch delay in seconds, clamped to [0, 60]."""
    env_raw = os.environ.get("WANDLINUX_LAUNCH_DELAY")
    if env_raw is not None and env_raw.strip():
        parsed = _parse_delay(env_raw.strip())
        if parsed is not None:
            return parsed
    cfg = config_path()
    if cfg.is_file():
        try:
            data = json.loads(cfg.read_text(encoding="utf-8", errors="replace"))
        except (OSError, json.JSONDecodeError):
            data = None
        if isinstance(data, dict):
            parsed = _parse_delay(data.get("launch_delay"))
            if parsed is not None:
                return parsed
    return default

# Processes shipped next to WeMod.exe that belong to the same app instance.
WEMOD_BINARIES = ("wemod.exe", "wemodauxiliaryservice.exe", "wand.exe")

_INSTALLDIR_RE = re.compile(r'"installdir"\s+"((?:[^"\\]|\\.)*)"')
_EXE_NAME_RE = re.compile(r'([^/\\\s"]+\.exe)(?=$|[\s"])', re.IGNORECASE)


def _norm(text: str) -> str:
    """Normalise a Linux or Windows path so both spellings compare equal."""
    return text.replace("\\", "/").lower()


def processes() -> list[tuple[int, tuple[str, ...]]]:
    """Every live process as (pid, argv)."""
    out: list[tuple[int, tuple[str, ...]]] = []
    for entry in os.listdir("/proc"):
        if not entry.isdigit():
            continue
        try:
            raw = Path("/proc", entry, "cmdline").read_bytes()
        except OSError:
            continue
        if not raw:
            continue
        argv = tuple(
            part.decode("utf-8", "replace") for part in raw.rstrip(b"\0").split(b"\0")
        )
        out.append((int(entry), argv))
    return out


def game_marker(appid: int | str, steam_root: str | os.PathLike | None = None) -> str | None:
    """Path fragment that appears in the game's cmdline, or None if unknown.

    ``DaveTheDiver.exe`` is launched with a working directory/cmdline containing
    ``steamapps/common/<installdir>``, on Linux as ``/media/...`` and inside the
    prefix as ``S:\\steamapps\\common\\...``. Matching that suffix covers both.
    """
    try:
        root = prefix.find_steam_root(steam_root)
    except prefix.PrefixError:
        return None
    for lib in prefix.library_paths(root):
        acf = lib / "steamapps" / f"appmanifest_{appid}.acf"
        if not acf.is_file():
            continue
        try:
            text = acf.read_text(errors="replace")
        except OSError:
            continue
        m = _INSTALLDIR_RE.search(text)
        if m:
            name = m.group(1).replace("\\\\", "\\").replace('\\"', '"')
            return "/steamapps/common/" + _norm(name)
    return None


def exe_marker(name: str) -> str:
    """Marker matching a game by executable name (for non-Steam games / shortcuts)."""
    return "/" + _norm(Path(name.replace("\\", "/")).name)


def _matching(procs: list[tuple[int, tuple[str, ...]]], marker: str) -> list[int]:
    """PIDs of the game itself.

    Only ``argv[0]`` counts. Steam's ``reaper``, the pressure-vessel helpers and
    ``steam.exe`` all carry the game path in their command line and outlive the
    game, so a substring match over the whole cmdline never sees the game exit.
    Wine often packs the entire Windows command line (exe + args) into a single
    ``argv[0]`` token, so match up to the first ``.exe`` boundary.
    """
    needle = _norm(marker)
    pids = []
    for pid, argv in procs:
        exe_path = reporters.exe_path(argv)
        if exe_path is None or needle not in exe_path:
            continue
        name = exe_path.rsplit("/", 1)[-1]
        if name == "steam.exe" or name in reporters.REPORTER_EXES:
            continue
        pids.append(pid)
    return pids


def crash_reporters(
    procs: list[tuple[int, tuple[str, ...]]], marker: str
) -> dict[int, str]:
    """Linux PID -> exe name of the crash reporters in the running game's folder."""
    games = set(_matching(procs, marker))
    if not games:
        return {}
    paths = {pid: reporters.exe_path(argv) for pid, argv in procs}
    folders = {paths[pid].rsplit("/", 1)[0] + "/" for pid in games}
    root = _norm(marker) + "/"
    out: dict[int, str] = {}
    for pid, path in paths.items():
        if path is None or path.rsplit("/", 1)[-1] not in reporters.REPORTER_EXES:
            continue
        if root in path or any(path.startswith(folder) for folder in folders):
            out[pid] = path.rsplit("/", 1)[-1]
    return out


def wemod_pids(
    wemod_exe: str | os.PathLike,
    procs: list[tuple[int, tuple[str, ...]]] | None = None,
) -> list[int]:
    """PIDs of the WeMod processes installed alongside ``wemod_exe``."""
    exe = Path(wemod_exe)
    dir_markers = {
        _norm(str(exe.parent)) + "/",
        _norm(str(exe.resolve().parent)) + "/",
    }
    names = set(WEMOD_BINARIES) | {exe.name.lower()}
    own_pid = os.getpid()
    pids = []
    for pid, argv in (procs if procs is not None else processes()):
        if pid == own_pid or not argv:
            continue
        joined = _norm(" ".join(argv))
        if MODULE_MARKER in joined:
            continue  # a watcher's own --wemod-exe argument is not a WeMod process
        if not any(marker in joined for marker in dir_markers):
            continue
        if any(
            m.lower() in names
            for tok in argv
            for m in _EXE_NAME_RE.findall(_norm(tok))
        ):
            pids.append(pid)
    return pids


def kill_pids(
    pids: list[int],
    kill=os.kill,
    timeout: float = KILL_TIMEOUT,
) -> None:
    """SIGTERM, then SIGKILL anything still alive after ``timeout``."""
    if not pids:
        return
    for pid in pids:
        try:
            kill(pid, signal.SIGTERM)
        except ProcessLookupError:
            pass
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        alive = []
        for pid in pids:
            try:
                kill(pid, 0)
            except ProcessLookupError:
                continue
            except OSError:
                continue
            alive.append(pid)
        if not alive:
            return
        time.sleep(0.2)
    for pid in alive:  # type: ignore[possibly-undefined]
        try:
            kill(pid, signal.SIGKILL)
        except ProcessLookupError:
            pass


_WRAPPER_BINS = ("bwrap", "flatpak", "protontricks-launch", "umu-run")


def stale_pids(
    wemod_exe: str | os.PathLike | None = None,
    procs: list[tuple[int, tuple[str, ...]]] | None = None,
) -> tuple[list[int], list[int], list[int]]:
    """Classify running WandLinux/WeMod processes as ``(watchers, apps, wrappers)``."""
    dir_marker: str | None = None
    names = set(WEMOD_BINARIES)
    if wemod_exe is not None:
        exe = Path(wemod_exe)
        dir_marker = _norm(str(exe.parent)) + "/"
        names.add(exe.name.lower())
    own_pid = os.getpid()
    watchers: list[int] = []
    apps: list[int] = []
    wrappers: list[int] = []
    for pid, argv in (procs if procs is not None else processes()):
        if pid == own_pid or not argv:
            continue
        if any(_norm(tok) == MODULE_MARKER for tok in argv):
            watchers.append(pid)
            continue
        joined = _norm(" ".join(argv))
        path_match = (dir_marker is not None and dir_marker in joined) or "/wandlinux/" in joined
        if not path_match:
            continue
        if not any(
            m.lower() in names
            for tok in argv
            for m in _EXE_NAME_RE.findall(_norm(tok))
        ):
            continue
        head_bin = _norm(argv[0]).rsplit("/", 1)[-1]
        if (reporters.exe_path(argv) or "").rsplit("/", 1)[-1] == "steam.exe":
            continue
        is_wrapper = head_bin in _WRAPPER_BINS or any(
            (nt := _norm(tok)) == "protontricks-launch" or nt.endswith("/protontricks-launch")
            for tok in argv[:4]
        )
        if is_wrapper:
            wrappers.append(pid)
        else:
            apps.append(pid)
    return watchers, apps, wrappers


def stop_existing(
    wemod_exe: str | os.PathLike | None = None,
    *,
    procs=processes,
    kill=os.kill,
    timeout: float = STOP_TIMEOUT,
    dry_run: bool = False,
) -> dict[str, list[int]]:
    """Stop existing WandLinux watchers, WeMod apps, and their wrappers."""
    watchers, apps, wrappers = stale_pids(wemod_exe, procs())
    result = {"watchers": watchers, "apps": apps, "wrappers": wrappers}
    if not dry_run:
        for group in (watchers, apps, wrappers):
            kill_pids(group, kill=kill, timeout=timeout)
    return result


def format_stop_summary(result: dict[str, list[int]], dry_run: bool = False) -> str:
    """Format a compact one-line summary of ``stop_existing()`` results."""
    n_watchers = len(result.get("watchers", ()))
    n_apps = len(result.get("apps", ()))
    n_wrappers = len(result.get("wrappers", ()))
    total = n_watchers + n_apps + n_wrappers
    if total == 0:
        return "no running WeMod/WandLinux processes"
    parts: list[str] = []
    if n_watchers:
        parts.append(f"{n_watchers} watcher(s)")
    if n_apps:
        parts.append(f"{n_apps} wemod")
    if n_wrappers:
        parts.append(f"{n_wrappers} wrapper(s)")
    verb = "would stop" if dry_run else "stopped"
    return f"{verb} {total} process(es) ({', '.join(parts)})"


def watcher_running(
    appid: int | str,
    procs: list[tuple[int, tuple[str, ...]]] | None = None,
) -> bool:
    """True if a watchdog for ``appid`` is already alive (avoid duplicates)."""
    needle = f"--appid {appid}"
    for _pid, argv in (procs if procs is not None else processes()):
        joined = _norm(" ".join(argv))
        if MODULE_MARKER in joined and needle in joined:
            return True
    return False


def watch(
    appid: int | str,
    wemod_exe: str | os.PathLike,
    steam_root: str | os.PathLike | None = None,
    interval: float = DEFAULT_INTERVAL,
    grace: float = DEFAULT_GRACE,
    start_timeout: float = DEFAULT_START_TIMEOUT,
    marker: str | None = None,
    procs=processes,
    kill=os.kill,
    sleep=time.sleep,
    clock=time.monotonic,
    launch_when_game_runs: bool = False,
    game_timeout: float = DEFAULT_GAME_TIMEOUT,
    launcher=None,
    delay: float | None = None,
    x11_sync=None,
    reporter_guard=None,
) -> int:
    """Poll until the game exits, then close WeMod. Returns a process exit code.

    ``protontricks-launch`` returns before WeMod is actually running, so the
    watchdog waits up to ``start_timeout`` for WeMod to appear instead of
    treating the first empty scan as "already closed".
    """
    marker = marker or game_marker(appid, steam_root)
    if not marker:
        print(
            f"watch: no appmanifest_{appid}.acf found; not watching",
            file=sys.stderr,
        )
        return 2
    if reporter_guard is None and procs is processes:
        from . import launch as _tools

        reporter_guard = reporters.ReporterGuard(
            lambda args: _tools.run_in_prefix(appid, Path(wemod_exe), args, steam_root),
            log=lambda msg: print(f"{_ts()} watch: {msg}", flush=True),
        )
    if launch_when_game_runs:
        # Steam mode: starting WeMod before the game would make protontricks'
        # Wine start the prefix's wineserver first. Wait for the game (and so
        # Proton's own wineserver), then join it.
        waited = clock()
        while not _matching(procs(), marker):
            if clock() - waited >= game_timeout:
                return 0  # game never started; nothing to attach to
            sleep(interval)
        settle = (
            configured_launch_delay()
            if delay is None
            else max(0.0, min(60.0, float(delay)))
        )
        if settle > 0:
            sleep(settle)
        # Proton rewrites the prefix's libraryfolders.vdf on game startup, so
        # sync all host Steam libraries right before launching WeMod.
        try:
            pfx = prefix.find_prefix(appid, steam_root)
            prefix.sync_library_folders(pfx, steam_root)
        except prefix.PrefixError:
            pass
        if procs is processes:
            from . import extract, userdata, x11

            app_dir = (
                "Wand" if extract.detect_flavor(Path(wemod_exe).parent) == "wand" else "WeMod"
            )
            bounds_msg = userdata.sanitize_window_bounds(
                userdata.shared_userdata_dir(app_dir), screen=x11.screen_size()
            )
            if bounds_msg:
                print(f"watch: {bounds_msg}", flush=True)
        if launcher is None:
            from . import launch

            launcher = launch.launch_wemod
        stopped = stop_existing(wemod_exe, procs=procs, kill=kill)
        if any(stopped.values()):
            print(f"watch: {format_stop_summary(stopped)}", flush=True)
        print(f"{_ts()} watch: game {appid} detected; launching {wemod_exe}", flush=True)
        if procs is processes and getattr(launcher, "__name__", "") == "launch_wemod":
            from . import launch as _launch

            _pt = _launch.find_protontricks_launch()
            _proton = prefix.resolve_proton(
                appid=str(appid), wine_prefix=pfx if "pfx" in locals() else None, steam_root=steam_root
            )
            _slr = _launch.slr_steam_target(
                appid,
                pfx if "pfx" in locals() else None,
                _proton,
                _pt,
                steam_root=steam_root,
            )
            if _slr is not None:
                print(
                    f"{_ts()} watch: launch mode=slr (runtime={_slr[0]}, proton={_slr[2]}, appid={appid})",
                    flush=True,
                )
            else:
                _umu = _launch.umu_steam_target(
                    appid, pfx if "pfx" in locals() else None, _proton, _pt
                )
                if _umu is not None:
                    print(
                        f"{_ts()} watch: launch mode=umu-run (WINEPREFIX={_umu[0]}, PROTONPATH={_umu[1]}, GAMEID={_umu[2]})",
                        flush=True,
                    )
                elif _pt is not None:
                    print(f"{_ts()} watch: launch mode={_pt[0]}", flush=True)
        if reporter_guard is not None:
            reporter_guard.check(crash_reporters(procs(), marker))
        try:
            launcher(appid, wemod_exe, [])
        except Exception as e:  # noqa: BLE001 - detached; report and stop
            print(f"{_ts()} watch: WeMod launch failed: {e}", file=sys.stderr, flush=True)
            return 1
    if x11_sync is None:
        if procs is processes and os.environ.get("DISPLAY"):
            from . import x11

            x11_sync = x11.sync_gamescope_windows
        else:
            x11_sync = lambda _appid, _pids: (0, 0)
    def _unpack_sync(res: object) -> tuple[int, int]:
        if isinstance(res, tuple) and len(res) == 2:
            return int(res[0] or 0), int(res[1] or 0)
        return (0, 0)

    started = clock()
    wemod_seen = False
    wemod_polls = 0
    total_tagged = 0
    missed_logged = False
    seen_game = launch_when_game_runs
    absent_since: float | None = None
    while True:
        current = procs()
        wemods = wemod_pids(wemod_exe, current)
        if wemods:
            disp_env = os.environ.get("DISPLAY")
            disp_label = disp_env or "unset"
            if not wemod_seen:
                wemod_seen = True
                print(
                    f"{_ts()} watch: WeMod detected (pids={wemods}, DISPLAY={disp_label})",
                    flush=True,
                )
            wemod_polls += 1
            tagged, restored = _unpack_sync(x11_sync(appid, wemods))
            total_tagged += tagged
            if tagged:
                print(
                    f"watch: tagged {tagged} WeMod window(s) for {appid} (DISPLAY={disp_label})",
                    flush=True,
                )
            if restored:
                print(
                    f"watch: restored {restored} IconicState game window(s) for {appid}",
                    flush=True,
                )
            if not missed_logged and total_tagged == 0 and wemod_polls >= 5 and disp_env:
                missed_logged = True
                print(
                    f"watch: no WeMod window tagged yet for {appid} (DISPLAY={disp_env})",
                    flush=True,
                )
        elif wemod_seen:
            _tagged, restored = _unpack_sync(x11_sync(appid, []))
            if restored:
                print(
                    f"{_ts()} watch: restored {restored} IconicState game window(s) for {appid}",
                    flush=True,
                )
            print(f"{_ts()} watch: WeMod exited; watcher exiting", flush=True)
            return 0  # WeMod closed by the user: nothing left to do
        elif clock() - started >= start_timeout:
            print(f"{_ts()} watch: WeMod start timeout; watcher exiting", flush=True)
            return 0  # WeMod never started; give up instead of watching forever
        if reporter_guard is not None:
            reporter_guard.check(crash_reporters(current, marker))
        if _matching(current, marker):
            seen_game, absent_since = True, None
        elif seen_game:
            now = clock()
            if absent_since is None:
                absent_since = now
            elif now - absent_since >= grace:
                print(
                    f"{_ts()} watch: game {appid} exited; stopping WeMod ({wemods}) and exiting",
                    flush=True,
                )
                kill_pids(wemods, kill)
                return 0
        sleep(interval)


def _watch_log_path(appid: int | str) -> Path:
    state_home = os.environ.get("XDG_STATE_HOME")
    base = Path(state_home).expanduser() if state_home else Path.home() / ".local/state"
    safe = re.sub(r"[^A-Za-z0-9_.-]+", "_", str(appid))
    return base / "wandlinux" / f"watch-{safe}.log"


def spawn_watcher(
    appid: int | str,
    wemod_exe: str | os.PathLike,
    steam_root: str | os.PathLike | None = None,
    python: str | None = None,
    launch_when_game_runs: bool = False,
    marker: str | None = None,
) -> subprocess.Popen | None:
    """Start a detached watchdog, unless one is already running for ``appid``."""
    if watcher_running(appid):
        return None
    args = [
        python or sys.executable,
        "-m",
        MODULE_MARKER,
        "--appid",
        str(appid),
        "--wemod-exe",
        str(wemod_exe),
    ]
    if steam_root:
        args += ["--steam-root", str(steam_root)]
    if launch_when_game_runs:
        args.append("--launch-when-game-runs")
    if marker:
        args += ["--marker", marker]
    log_file = None
    try:
        log_path = _watch_log_path(appid)
        log_path.parent.mkdir(parents=True, exist_ok=True)
        try:
            if log_path.is_file() and log_path.stat().st_size > 0:
                os.replace(log_path, log_path.with_name(f"{log_path.stem}.prev.log"))
        except OSError:
            pass
        log_file = log_path.open("w", encoding="utf-8", errors="replace")
    except OSError:
        log_file = None
    try:
        return subprocess.Popen(
            args,
            start_new_session=True,
            stdin=subprocess.DEVNULL,
            stdout=log_file if log_file is not None else subprocess.DEVNULL,
            stderr=subprocess.STDOUT if log_file is not None else subprocess.DEVNULL,
        )
    finally:
        if log_file is not None:
            log_file.close()


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog=MODULE_MARKER, description=__doc__.splitlines()[0])
    p.add_argument("--appid", required=True)
    p.add_argument("--wemod-exe", required=True)
    p.add_argument("--steam-root")
    p.add_argument("--interval", type=float, default=DEFAULT_INTERVAL)
    p.add_argument("--grace", type=float, default=DEFAULT_GRACE)
    p.add_argument("--start-timeout", type=float, default=DEFAULT_START_TIMEOUT)
    p.add_argument("--launch-when-game-runs", action="store_true")
    p.add_argument("--marker", help="game process marker (default: from appmanifest)")
    p.add_argument("--delay", type=float, default=None)
    a = p.parse_args(argv)
    try:
        return watch(
            a.appid,
            a.wemod_exe,
            a.steam_root,
            a.interval,
            a.grace,
            a.start_timeout,
            launch_when_game_runs=a.launch_when_game_runs,
            marker=a.marker,
            delay=a.delay,
        )
    except KeyboardInterrupt:
        return 130


if __name__ == "__main__":
    raise SystemExit(main())
