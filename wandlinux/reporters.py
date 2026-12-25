"""Stop WeMod from attaching to a game's crash reporter.

WeMod attaches to the process in the game's folder that uses the most memory.
Wine Mono reads that memory from Linux's ``/proc/<Wine PID>/status``, so it is 0
for nearly everything. A crash reporter whose Wine PID happens to equal the PID
of a live Linux process shows that process's memory instead and beats the game.
Only such a reporter is closed; all others keep working.
"""

from __future__ import annotations

import csv
import re
from pathlib import Path

REPORTER_EXES = frozenset(
    {"crashpad_handler.exe", "unitycrashhandler64.exe", "unitycrashhandler32.exe"}
)
MAX_CHECKS = 10  # a reporter that keeps restarting must not cost a Wine call forever
_EXE_END_RE = re.compile(r'\.exe(?=$|[\s"])', re.IGNORECASE)
_RSS_RE = re.compile(r"^VmRSS:\s+(\d+) kB", re.MULTILINE)


def exe_path(argv: tuple[str, ...]) -> str | None:
    """Normalised ``argv[0]`` up to ``.exe`` (Wine may pack the arguments into it)."""
    argv0 = argv[0].replace("\\", "/").lower() if argv else ""
    m = _EXE_END_RE.search(argv0)
    return argv0[: m.end()].lstrip('"') if m else None


def parse_tasklist(text: str) -> list[tuple[str, int]]:
    """``(exe name, Wine PID)`` rows of ``tasklist /fo csv /nh``."""
    rows = csv.reader(text.splitlines())
    return [(r[0].lower(), int(r[1])) for r in rows if len(r) > 1 and r[1].isdigit()]


def linux_rss_kb(pid: int, proc_root: Path = Path("/proc")) -> int:
    """Memory Wine Mono would report for Wine PID ``pid`` (0: no such process)."""
    try:
        m = _RSS_RE.search((proc_root / str(pid) / "status").read_text(errors="replace"))
    except OSError:
        return 0
    return int(m.group(1)) if m else 0


class ReporterGuard:
    """Check a game's crash reporters whenever a new one shows up."""

    def __init__(self, run, rss=linux_rss_kb, log=print):
        self._run, self._rss, self._log = run, rss, log  # run(args) -> (rc, stdout) | None
        self._seen: set[int] = set()
        self._checks = 0

    def check(self, found: dict[int, str]) -> list[int]:
        """``found``: Linux PID -> exe name of the reporters in the game's folder.

        Returns the Wine PIDs of the reporters that were closed.
        """
        if not set(found) - self._seen or self._checks >= MAX_CHECKS:
            return []
        self._seen |= set(found)
        self._checks += 1
        res = self._run(["tasklist", "/fo", "csv", "/nh"])
        tasks = parse_tasklist(res[1]) if res else []
        ours = list(found.values())
        closed: list[int] = []
        for name in sorted(set(ours)):
            pids = [pid for n, pid in tasks if n == name]
            if not pids or len(pids) > ours.count(name):
                # Unreadable, or one belongs to another program: don't guess which.
                self._log(f"crash reporter {name}: can't tell its Wine PID; left running")
                continue
            for pid in pids:
                rss = self._rss(pid)
                if not rss:
                    self._log(f"crash reporter {name} (Wine PID {pid}): no clash; left running")
                    continue
                done = self._run(["taskkill", "/F", "/PID", str(pid)])
                ok = done is not None and done[0] == 0
                self._log(
                    f"crash reporter {name} (Wine PID {pid}) looks like {rss} kB to WeMod; "
                    + ("closed it" if ok else "closing it failed")
                )
                if ok:
                    closed.append(pid)
        return closed
