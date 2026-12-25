import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from wandlinux import launch, reporters, watch

GAME = r"S:\steamapps\common\Cinderia\Cinderia.exe"
CRASHPAD = r"S:\steamapps\common\Cinderia\crashpad_handler.exe"
MARKER = "/steamapps/common/cinderia"
TASKS = (
    '"Cinderia.exe","264","Console","1","1,826,628 K"\r\n'
    '"crashpad_handler.exe","1460","Console","1","26,288 K"\r\n'
    '"crashpad_handler.exe","1468","Console","1","27,320 K"\r\n'
)


class Guard(unittest.TestCase):
    def guard(self, tasks=TASKS, rss=None, kill_rc=0):
        self.calls, self.log = [], []

        def run(args):
            self.calls.append(args)
            return (tasks and (0, tasks)) if args[0] == "tasklist" else (kill_rc, "")

        return reporters.ReporterGuard(run, rss=(rss or {}).get, log=self.log.append)

    def test_closes_only_the_reporter_that_clashes(self):
        guard = self.guard(rss={1468: 56444})
        self.assertEqual(guard.check({10: "crashpad_handler.exe", 11: "crashpad_handler.exe"}), [1468])
        self.assertEqual(self.calls[1:], [["taskkill", "/F", "/PID", "1468"]])

    def test_game_clash_or_no_clash_closes_nothing(self):
        guard = self.guard(rss={264: 99999})
        self.assertEqual(guard.check({10: "crashpad_handler.exe", 11: "crashpad_handler.exe"}), [])
        self.assertEqual(len(self.calls), 1)

    def test_no_reporter_never_calls_wine(self):
        self.assertEqual(self.guard().check({}), [])
        self.assertEqual(self.calls, [])

    def test_reporter_of_another_program_is_not_guessed(self):
        self.assertEqual(self.guard(rss={1468: 1}).check({10: "crashpad_handler.exe"}), [])
        self.assertIn("can't tell", self.log[0])

    def test_unreadable_list_and_failed_kill(self):
        found = {10: "crashpad_handler.exe", 11: "crashpad_handler.exe"}
        self.assertEqual(self.guard(tasks=None, rss={1468: 1}).check(found), [])
        self.assertEqual(self.guard(rss={1468: 1}, kill_rc=1).check(found), [])
        self.assertIn("failed", self.log[-1])

    def test_checks_again_only_for_new_reporters_and_stops_at_the_limit(self):
        guard = self.guard()
        for found in ({10: "crashpad_handler.exe"}, {10: "crashpad_handler.exe"}, {12: "crashpad_handler.exe"}):
            guard.check(found)
        self.assertEqual(len(self.calls), 2)
        for pid in range(100, 150):
            guard.check({pid: "crashpad_handler.exe"})
        self.assertEqual(len(self.calls), reporters.MAX_CHECKS)

    def test_linux_rss(self):
        with tempfile.TemporaryDirectory() as tmp:
            for pid, text in (("7", "Name:\tx\nVmRSS:\t   56444 kB\n"), ("8", "Name:\tkthread\n")):
                Path(tmp, pid).mkdir()
                Path(tmp, pid, "status").write_text(text)
            self.assertEqual([reporters.linux_rss_kb(p, Path(tmp)) for p in (7, 8, 9)], [56444, 0, 0])


class Finding(unittest.TestCase):
    def test_only_reporters_in_the_running_games_folder(self):
        procs = [(1, (GAME,)), (2, (CRASHPAD + " --database=C:\\x.exe   ",)), (3, (r"C:\Launcher\crashpad_handler.exe",))]
        for marker in (MARKER, watch.exe_marker("Cinderia.exe")):
            self.assertEqual(watch.crash_reporters(procs, marker), {2: "crashpad_handler.exe"})
        self.assertEqual(watch.crash_reporters(procs[1:], MARKER), {})
        self.assertEqual(watch._matching(procs, MARKER), [1])

    def test_watch_checks_before_starting_wemod_and_while_running(self):
        order, state = [], [(1, (GAME,)), (2, (CRASHPAD,))]
        guard = mock.Mock(check=lambda found: order.append(("check", tuple(found))))
        ticks = iter(range(1000))
        watch.watch(
            42, "/x/WeMod.exe", marker=MARKER, procs=lambda: list(state), sleep=lambda _s: None,
            clock=lambda: next(ticks), launch_when_game_runs=True, delay=0, start_timeout=3,
            launcher=lambda *_a: order.append("launch"), x11_sync=lambda *_a: (0, 0), reporter_guard=guard,
        )
        self.assertEqual(order[:3], [("check", (2,)), "launch", ("check", (2,))])


class RunInPrefix(unittest.TestCase):
    def run_tool(self, script, **kw):
        with tempfile.TemporaryDirectory() as tmp:
            entry = Path(tmp, "entry")
            entry.write_text("#!/bin/sh\n" + script)
            entry.chmod(0o755)
            target = (entry, Path(tmp), Path(tmp, "Proton"), Path(tmp))
            with mock.patch.object(launch.prefix, "find_steam_root", return_value=Path(tmp)), \
                 mock.patch.object(launch.prefix, "find_prefix", return_value=Path(tmp, "pfx")), \
                 mock.patch.object(launch.prefix, "resolve_proton", return_value=None), \
                 mock.patch.object(launch, "slr_steam_target", return_value=target), \
                 mock.patch.dict(os.environ, {"PROTON_LOG": "1"}):
                return launch.run_in_prefix(42, Path(tmp, "WeMod.exe"), ["tasklist"], **kw)

    def test_output_and_the_games_proton_log_is_left_alone(self):
        rc, out = self.run_tool('printf "$5\\0 log=$PROTON_LOG"; exit 3')
        self.assertEqual((rc, out), (3, "tasklist log=0"))

    def test_hanging_tool_is_given_up(self):
        started = time.monotonic()
        self.assertIsNone(self.run_tool("sleep 30", timeout=0.3))
        self.assertLess(time.monotonic() - started, 5)

    def test_no_prefix(self):
        with mock.patch.object(launch.prefix, "find_steam_root", side_effect=launch.prefix.PrefixError("x")):
            self.assertIsNone(launch.run_in_prefix(42, Path("/x"), ["tasklist"]))
