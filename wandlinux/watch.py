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
import os
import re
import signal
import subprocess
import sys
import time
from pathlib import Path

from . import prefix

MODULE_MARKER = "wandlinux.watch"
DEFAULT_INTERVAL = 3.0
DEFAULT_GRACE = 5.0
DEFAULT_START_TIMEOUT = 90.0
KILL_TIMEOUT = 5.0
DEFAULT_GAME_TIMEOUT = 600.0  # how long to wait for the game before giving up
GAME_SETTLE = 5.0  # let the game's wineserver finish starting before joining it

# Processes shipped next to WeMod.exe that belong to the same app instance.
WEMOD_BINARIES = ("wemod.exe", "wemodauxiliaryservice.exe", "wand.exe")

_INSTALLDIR_RE = re.compile(r'"installdir"\s+"((?:[^"\\]|\\.)*)"')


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
    """
    needle = _norm(marker)
    pids = []
    for pid, argv in procs:
        if not argv:
            continue
        argv0 = _norm(argv[0])
        if needle not in argv0 or not argv0.endswith(".exe"):
            continue
        name = argv0.rsplit("/", 1)[-1]
        if name == "steam.exe" or name.startswith("unitycrashhandler"):
            continue
        pids.append(pid)
    return pids


def wemod_pids(
    wemod_exe: str | os.PathLike,
    procs: list[tuple[int, tuple[str, ...]]] | None = None,
) -> list[int]:
    """PIDs of the WeMod processes installed alongside ``wemod_exe``."""
    exe = Path(wemod_exe)
    dir_marker = _norm(str(exe.parent)) + "/"
    names = set(WEMOD_BINARIES) | {exe.name.lower()}
    own_pid = os.getpid()
    pids = []
    for pid, argv in (procs if procs is not None else processes()):
        if pid == own_pid or not argv:
            continue
        joined = _norm(" ".join(argv))
        if MODULE_MARKER in joined:
            continue  # a watcher's own --wemod-exe argument is not a WeMod process
        if dir_marker not in joined:
            continue
        if any(_norm(tok).rsplit("/", 1)[-1] in names for tok in argv):
            pids.append(pid)
    return pids


def kill_pids(pids: list[int], kill=os.kill) -> None:
    """SIGTERM, then SIGKILL anything still alive after ``KILL_TIMEOUT``."""
    if not pids:
        return
    for pid in pids:
        try:
            kill(pid, signal.SIGTERM)
        except ProcessLookupError:
            pass
    deadline = time.monotonic() + KILL_TIMEOUT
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
    if launch_when_game_runs:
        # Steam mode: starting WeMod before the game would make protontricks'
        # Wine start the prefix's wineserver first. Wait for the game (and so
        # Proton's own wineserver), then join it.
        waited = clock()
        while not _matching(procs(), marker):
            if clock() - waited >= game_timeout:
                return 0  # game never started; nothing to attach to
            sleep(interval)
        sleep(GAME_SETTLE)
        if launcher is None:
            from . import launch

            launcher = launch.launch_wemod
        try:
            launcher(appid, wemod_exe, [])
        except Exception as e:  # noqa: BLE001 - detached; report and stop
            print(f"watch: WeMod launch failed: {e}", file=sys.stderr)
            return 1
    started = clock()
    wemod_seen = False
    seen_game = False
    absent_since: float | None = None
    while True:
        current = procs()
        wemods = wemod_pids(wemod_exe, current)
        if wemods:
            wemod_seen = True
        elif wemod_seen:
            return 0  # WeMod closed by the user: nothing left to do
        elif clock() - started >= start_timeout:
            return 0  # WeMod never started; give up instead of watching forever
        if _matching(current, marker):
            seen_game, absent_since = True, None
        elif seen_game:
            now = clock()
            if absent_since is None:
                absent_since = now
            elif now - absent_since >= grace:
                kill_pids(wemods, kill)
                return 0
        sleep(interval)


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
    return subprocess.Popen(
        args,
        start_new_session=True,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )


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
        )
    except KeyboardInterrupt:
        return 130


if __name__ == "__main__":
    raise SystemExit(main())
