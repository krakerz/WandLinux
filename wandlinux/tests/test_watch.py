import contextlib
import io
import os
import signal
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from wandlinux import watch

WEMOD_EXE = Path("/opt/wemod/WeMod.exe")
GAME_EXE = r"S:\steamapps\common\Dave the Diver\DaveTheDiver.exe"
REAPER = (
    "/home/x/Steam/ubuntu12_32/reaper",
    "SteamLaunch",
    "AppId=1",
    "--",
    "/media/lib/steamapps/common/Dave the Diver/DaveTheDiver.exe",
)


def make_steam_root(root: Path, appid: int = 42, installdir: str = "Dave the Diver") -> Path:
    (root / "steamapps").mkdir(parents=True)
    (root / "steamapps" / f"appmanifest_{appid}.acf").write_text(
        '"AppState"\n{\n\t"appid"\t\t"%s"\n\t"installdir"\t\t"%s"\n}\n' % (appid, installdir)
    )
    return root


def proc(pid: int, *argv: str) -> tuple[int, tuple[str, ...]]:
    """A fake /proc entry: explicit argv tokens, like the kernel reports them."""
    return (pid, tuple(argv))


class WatchHelpers(unittest.TestCase):
    def test_game_marker_from_appmanifest(self):
        with tempfile.TemporaryDirectory() as d:
            root = make_steam_root(Path(d))
            self.assertEqual(
                watch.game_marker(42, root), "/steamapps/common/dave the diver"
            )

    def test_game_marker_missing_manifest(self):
        with tempfile.TemporaryDirectory() as d:
            self.assertIsNone(watch.game_marker(99, Path(d)))

    def test_game_marker_no_steam_root(self):
        with mock.patch("wandlinux.prefix.find_steam_root", side_effect=watch.prefix.PrefixError("x")):
            self.assertIsNone(watch.game_marker(42))

    def test_wemod_pids_matches_app_binaries_only(self):
        procs = [
            proc(1, r"Z:\opt\wemod\WeMod.exe", "--disable-gpu"),
            proc(2, r"Z:\opt\wemod\WeMod.exe", "--type=gpu-process"),
            proc(3, r"Z:\opt\wemod\WeModAuxiliaryService.exe"),
            proc(4, r"Z:\opt\wemod\resources\app.asar.unpacked\capture.exe"),
            proc(5, r"Z:\other\WeMod.exe"),
            proc(6, "/usr/bin/python3", "-m", "wandlinux.watch", "--appid", "42"),
        ]
        self.assertEqual(watch.wemod_pids(WEMOD_EXE, procs), [1, 2, 3])

    def test_wemod_pids_matches_symlinked_parent_dir(self):
        with tempfile.TemporaryDirectory() as d:
            real_dir = Path(d) / "var" / "home" / "u" / "wandlinux"
            real_dir.mkdir(parents=True)
            link_home = Path(d) / "home" / "u"
            link_home.parent.mkdir(parents=True)
            link_home.symlink_to(Path(d) / "var" / "home" / "u")
            exe_via_link = link_home / "wandlinux" / "WeMod.exe"
            procs = [
                proc(10, str(real_dir / "WeMod.exe")),
                proc(11, str(exe_via_link)),
                proc(12, "/other/dir/WeMod.exe"),
            ]
            self.assertEqual(watch.wemod_pids(exe_via_link, procs), [10, 11])

    def test_wemod_pids_ignores_watcher_itself(self):
        procs = [
            proc(6, "/usr/bin/python3", "-m", "wandlinux.watch", "--appid", "42",
                 "--wemod-exe", "/opt/wemod/WeMod.exe"),
            proc(7, r"Z:\opt\wemod\WeMod.exe"),
        ]
        self.assertEqual(watch.wemod_pids(WEMOD_EXE, procs), [7])

    def test_game_match_requires_game_argv0(self):
        marker = "steamapps/common/dave the diver"
        procs = [
            proc(1, GAME_EXE),
            # Steam keeps the game path in these command lines after the game is gone.
            proc(2, *REAPER),
            proc(3, r"c:\windows\system32\steam.exe",
                 "/media/lib/steamapps/common/Dave the Diver/DaveTheDiver.exe"),
            proc(4, "/usr/lib/pressure-vessel/pv-adverb", "--prefix=/x",
                 "/media/lib/steamapps/common/Dave the Diver/DaveTheDiver.exe"),
            proc(5, r"S:\steamapps\common\Dave the Diver\UnityCrashHandler64.exe",
                 "--attach", "5", "1"),
        ]
        self.assertEqual(watch._matching(procs, marker), [1])

    def test_wemod_pids_matches_wine_single_token_cmdline(self):
        # Wine packs the full Windows command line into argv[0] without NULs.
        procs = [
            proc(1, r"Z:\opt\wemod\WeMod.exe --no-sandbox"),
            proc(2, r"Z:\opt\wemod\WeMod.exe --type=gpu-process --no-sandbox"),
            proc(3, r'"Z:\opt\wemod\WeModAuxiliaryService.exe" --pipe=abc'),
            proc(4, r"Z:\opt\wemod\resources\app.asar.unpacked\capture.exe --foo"),
        ]
        self.assertEqual(watch.wemod_pids(WEMOD_EXE, procs), [1, 2, 3])

    def test_game_match_wine_single_token_with_args(self):
        marker = "steamapps/common/dave the diver"
        procs = [
            proc(1, GAME_EXE + " -popupwindow"),
            proc(2, r'c:\windows\system32\steam.exe "' + GAME_EXE + '"'),
        ]
        self.assertEqual(watch._matching(procs, marker), [1])

    def test_game_match_linux_path_with_spaces(self):
        marker = "steamapps/common/dave the diver"
        procs = [
            proc(1, "/media/game2/SteamLibrary/steamapps/common/Dave the Diver/DaveTheDiver.exe"),
        ]
        self.assertEqual(watch._matching(procs, marker), [1])

    def test_kill_pids_terminates(self):
        calls = []

        def fake_kill(pid, sig):
            if sig == 0:
                raise ProcessLookupError
            calls.append((pid, sig))

        watch.kill_pids([10, 11], kill=fake_kill)
        self.assertEqual(calls, [(10, signal.SIGTERM), (11, signal.SIGTERM)])

    def test_watcher_running(self):
        procs = [proc(1, "/usr/bin/python3", "-m", "wandlinux.watch", "--appid", "42")]
        self.assertTrue(watch.watcher_running(42, procs))
        self.assertFalse(watch.watcher_running(43, procs))
        self.assertFalse(watch.watcher_running(42, [proc(1, "wine", "DaveTheDiver.exe")]))


class WatchLoop(unittest.TestCase):
    def run_watch(self, script, marker="steamapps/common/dave the diver", grace=5.0, start_timeout=90.0):
        procs = iter(script)
        kills = []
        state = {"now": 0.0}

        def fake_kill(pid, sig):
            # sig 0 is the liveness probe: report the process as gone.
            if sig == 0:
                raise ProcessLookupError
            kills.append((pid, sig))

        def fake_sleep(seconds):
            state["now"] += seconds

        rc = watch.watch(
            42,
            WEMOD_EXE,
            marker=marker,
            grace=grace,
            start_timeout=start_timeout,
            procs=lambda: next(procs),
            kill=fake_kill,
            sleep=fake_sleep,
            clock=lambda: state["now"],
        )
        return rc, kills

    def test_kills_when_game_exits(self):
        game = proc(100, GAME_EXE)
        wemod = proc(200, r"Z:\opt\wemod\WeMod.exe")
        rc, kills = self.run_watch([[game, wemod], [wemod], [wemod], [wemod]])
        self.assertEqual(rc, 0)
        self.assertEqual(kills, [(200, signal.SIGTERM)])

    def test_deferred_launch_waits_for_game(self):
        game = proc(100, GAME_EXE)
        wemod = proc(200, r"Z:\opt\wemod\WeMod.exe")
        launched = []
        script = iter([[], [], [game], [game, wemod], [wemod], [wemod], [wemod]])
        state = {"now": 0.0}

        def fake_sleep(s):
            state["now"] += s

        rc = watch.watch(
            42,
            WEMOD_EXE,
            marker="steamapps/common/dave the diver",
            procs=lambda: next(script),
            kill=mock.Mock(side_effect=ProcessLookupError),
            sleep=fake_sleep,
            clock=lambda: state["now"],
            launch_when_game_runs=True,
            launcher=lambda *a: launched.append(a),
        )
        self.assertEqual(rc, 0)
        self.assertEqual(launched, [(42, WEMOD_EXE, [])])

    def test_deferred_launch_exits_after_grace_when_game_and_wemod_both_gone(self):
        # Even if WeMod already exited (or never appeared in wemod_pids), the
        # watcher must exit after `grace` rather than hanging for `start_timeout`.
        game = proc(100, GAME_EXE)
        script = iter([[game], [game], [], [], []])
        state = {"now": 0.0}

        def fake_sleep(s):
            state["now"] += s

        rc = watch.watch(
            42,
            WEMOD_EXE,
            marker="steamapps/common/dave the diver",
            grace=5.0,
            start_timeout=90.0,
            procs=lambda: next(script),
            kill=mock.Mock(side_effect=ProcessLookupError),
            sleep=fake_sleep,
            clock=lambda: state["now"],
            launch_when_game_runs=True,
            launcher=lambda *a: None,
        )
        self.assertEqual(rc, 0)
        self.assertLess(state["now"], 30.0)

    def test_deferred_launch_gives_up_if_game_never_starts(self):
        launched = []
        state = {"now": 0.0}

        def fake_sleep(s):
            state["now"] += s

        rc = watch.watch(
            42,
            WEMOD_EXE,
            marker="steamapps/common/dave the diver",
            procs=lambda: [],
            sleep=fake_sleep,
            clock=lambda: state["now"],
            launch_when_game_runs=True,
            game_timeout=10.0,
            launcher=lambda *a: launched.append(a),
        )
        self.assertEqual(rc, 0)
        self.assertEqual(launched, [])

    def test_waits_for_wemod_to_start(self):
        # First poll happens before protontricks-launch has started WeMod.
        wemod = proc(200, r"Z:\opt\wemod\WeMod.exe")
        rc, kills = self.run_watch([[], [wemod], []])
        self.assertEqual(rc, 0)
        self.assertEqual(kills, [])

    def test_start_timeout_when_wemod_never_appears(self):
        rc, kills = self.run_watch([[]] * 3, start_timeout=0.0)
        self.assertEqual(rc, 0)
        self.assertEqual(kills, [])

    def test_waits_when_game_never_started(self):
        # WeMod launched before the game: absence of the game must never kill it.
        wemod = proc(200, r"Z:\opt\wemod\WeMod.exe")
        rc, kills = self.run_watch([[wemod]] * 3 + [[]])
        self.assertEqual(rc, 0)
        self.assertEqual(kills, [])

    def test_ignores_steam_leftovers_after_game_exit(self):
        # The real failure: reaper/steam.exe keep the game path after exit.
        game = proc(100, GAME_EXE)
        wemod = proc(200, r"Z:\opt\wemod\WeMod.exe")
        leftovers = [
            proc(300, *REAPER),
            proc(301, r"c:\windows\system32\steam.exe",
                 "/media/lib/steamapps/common/Dave the Diver/DaveTheDiver.exe"),
        ]
        rc, kills = self.run_watch(
            [[game, wemod], [wemod, *leftovers], [wemod, *leftovers], [wemod, *leftovers]]
        )
        self.assertEqual(rc, 0)
        self.assertEqual(kills, [(200, signal.SIGTERM)])

    def test_exits_when_wemod_closed(self):
        wemod = proc(200, r"Z:\opt\wemod\WeMod.exe")
        rc, kills = self.run_watch([[wemod], []])
        self.assertEqual(rc, 0)
        self.assertEqual(kills, [])

    def test_missing_marker_returns_2(self):
        rc = watch.watch(42, WEMOD_EXE, marker=None, procs=lambda: [], sleep=lambda _s: None)
        self.assertEqual(rc, 2)

    def test_calls_x11_sync_while_wemod_runs_and_on_wemod_exit(self):
        game = proc(100, GAME_EXE)
        wemod = proc(200, r"Z:\opt\wemod\WeMod.exe")
        script = iter([[game, wemod], [game, wemod], [game]])
        sync_calls = []

        rc = watch.watch(
            42,
            WEMOD_EXE,
            marker="steamapps/common/dave the diver",
            procs=lambda: next(script),
            kill=mock.Mock(),
            sleep=lambda _s: None,
            clock=lambda: 0.0,
            x11_sync=lambda appid, pids: sync_calls.append((appid, list(pids))),
        )
        self.assertEqual(rc, 0)
        self.assertEqual(sync_calls, [(42, [200]), (42, [200]), (42, [])])

    def test_logs_detection_tagging_and_missed_without_spam(self):
        game = proc(100, GAME_EXE)
        wemod = proc(200, r"Z:\opt\wemod\WeMod.exe")
        script = iter([[game, wemod]] * 6 + [[game]])
        buf = io.StringIO()
        sync_results = iter([(0, 0), (0, 0), (0, 0), (0, 0), (0, 0), (0, 0), (0, 1)])

        with mock.patch.dict("os.environ", {"DISPLAY": ":1"}, clear=False), \
             contextlib.redirect_stdout(buf):
            rc = watch.watch(
                42,
                WEMOD_EXE,
                marker="steamapps/common/dave the diver",
                procs=lambda: next(script),
                kill=mock.Mock(),
                sleep=lambda _s: None,
                clock=lambda: 0.0,
                x11_sync=lambda _appid, _pids: next(sync_results),
            )
        self.assertEqual(rc, 0)
        out = buf.getvalue()
        self.assertEqual(out.count("WeMod detected"), 1)
        self.assertIn("DISPLAY=:1", out)
        self.assertEqual(out.count("no WeMod window tagged yet"), 1)
        self.assertEqual(out.count("restored 1 IconicState game window(s) for 42"), 1)

        buf2 = io.StringIO()
        script2 = iter([[game, wemod], [game, wemod], [game]])
        sync_results2 = iter([(2, 0), (0, 0), (0, 0)])
        with mock.patch.dict("os.environ", {"DISPLAY": ":1"}, clear=False), \
             contextlib.redirect_stdout(buf2):
            rc2 = watch.watch(
                42,
                WEMOD_EXE,
                marker="steamapps/common/dave the diver",
                procs=lambda: next(script2),
                kill=mock.Mock(),
                sleep=lambda _s: None,
                clock=lambda: 0.0,
                x11_sync=lambda _appid, _pids: next(sync_results2),
            )
        self.assertEqual(rc2, 0)
        out2 = buf2.getvalue()
        self.assertEqual(out2.count("tagged 2 WeMod window(s) for 42 (DISPLAY=:1)"), 1)
        self.assertNotIn("no WeMod window tagged yet", out2)


class SpawnWatcher(unittest.TestCase):
    def test_skips_when_already_running(self):
        with mock.patch("wandlinux.watch.watcher_running", return_value=True), mock.patch(
            "wandlinux.watch.subprocess.Popen"
        ) as popen:
            self.assertIsNone(watch.spawn_watcher(42, WEMOD_EXE))
        popen.assert_not_called()

    def test_spawns_detached(self):
        with tempfile.TemporaryDirectory() as d, \
             mock.patch.dict("os.environ", {"XDG_STATE_HOME": d}), \
             mock.patch("wandlinux.watch.watcher_running", return_value=False), \
             mock.patch("wandlinux.watch.subprocess.Popen") as popen:
            watch.spawn_watcher(42, WEMOD_EXE, steam_root="/steam")
            args = popen.call_args.args[0]
            self.assertIn("-m", args)
            self.assertIn("wandlinux.watch", args)
            self.assertIn("42", args)
            self.assertIn("/steam", args)
            self.assertTrue((Path(d) / "wandlinux/watch-42.log").is_file())
        self.assertTrue(popen.call_args.kwargs["start_new_session"])


class LaunchDelay(unittest.TestCase):
    def test_default_when_no_env_or_config(self):
        with tempfile.TemporaryDirectory() as d, \
             mock.patch.dict("os.environ", {"XDG_CONFIG_HOME": d}, clear=False):
            os.environ.pop("WANDLINUX_LAUNCH_DELAY", None)
            self.assertEqual(watch.configured_launch_delay(), 5.0)

    def test_reads_config_json(self):
        with tempfile.TemporaryDirectory() as d, \
             mock.patch.dict("os.environ", {"XDG_CONFIG_HOME": d}, clear=False):
            os.environ.pop("WANDLINUX_LAUNCH_DELAY", None)
            cfg = Path(d) / "wandlinux" / "config.json"
            cfg.parent.mkdir(parents=True)
            cfg.write_text('{"launch_delay": 12}\n')
            self.assertEqual(watch.configured_launch_delay(), 12.0)

    def test_env_overrides_config_json(self):
        with tempfile.TemporaryDirectory() as d, \
             mock.patch.dict("os.environ", {"XDG_CONFIG_HOME": d, "WANDLINUX_LAUNCH_DELAY": "15"}, clear=False):
            cfg = Path(d) / "wandlinux" / "config.json"
            cfg.parent.mkdir(parents=True)
            cfg.write_text('{"launch_delay": 12}\n')
            self.assertEqual(watch.configured_launch_delay(), 15.0)

    def test_clamping_and_invalid_values(self):
        with tempfile.TemporaryDirectory() as d, \
             mock.patch.dict("os.environ", {"XDG_CONFIG_HOME": d, "WANDLINUX_LAUNCH_DELAY": "-3"}, clear=False):
            self.assertEqual(watch.configured_launch_delay(), 0.0)
        with tempfile.TemporaryDirectory() as d, \
             mock.patch.dict("os.environ", {"XDG_CONFIG_HOME": d, "WANDLINUX_LAUNCH_DELAY": "120"}, clear=False):
            self.assertEqual(watch.configured_launch_delay(), 60.0)
        with tempfile.TemporaryDirectory() as d, \
             mock.patch.dict("os.environ", {"XDG_CONFIG_HOME": d, "WANDLINUX_LAUNCH_DELAY": "not-a-number"}, clear=False):
            cfg = Path(d) / "wandlinux" / "config.json"
            cfg.parent.mkdir(parents=True)
            cfg.write_text('{"launch_delay": true}\n')
            self.assertEqual(watch.configured_launch_delay(), 5.0)

    def test_watch_uses_explicit_delay(self):
        game = proc(100, GAME_EXE)
        wemod = proc(200, r"Z:\opt\wemod\WeMod.exe")
        sleeps: list[float] = []
        script = iter([[game], [game], [game, wemod], []])

        rc = watch.watch(
            42,
            WEMOD_EXE,
            marker="steamapps/common/dave the diver",
            interval=3.0,
            procs=lambda: next(script),
            kill=mock.Mock(),
            sleep=sleeps.append,
            clock=lambda: 0.0,
            launch_when_game_runs=True,
            launcher=lambda *a: None,
            delay=12.0,
        )
        self.assertEqual(rc, 0)
        self.assertIn(12.0, sleeps)

    def test_watch_zero_delay_skips_settle_sleep(self):
        game = proc(100, GAME_EXE)
        wemod = proc(200, r"Z:\opt\wemod\WeMod.exe")
        sleeps: list[float] = []
        script = iter([[game], [game], [game, wemod], []])

        rc = watch.watch(
            42,
            WEMOD_EXE,
            marker="steamapps/common/dave the diver",
            interval=3.0,
            procs=lambda: next(script),
            kill=mock.Mock(),
            sleep=sleeps.append,
            clock=lambda: 0.0,
            launch_when_game_runs=True,
            launcher=lambda *a: None,
            delay=0.0,
        )
        self.assertEqual(rc, 0)
        self.assertEqual(sleeps, [3.0])


if __name__ == "__main__":
    unittest.main()


class ExeMarker(unittest.TestCase):
    def test_marker_matches_game_by_name(self):
        marker = watch.exe_marker("Game.exe")
        game = proc(10, r"C:\Games\Cool\Game.exe")
        other = proc(11, r"C:\Games\Cool\Launcher.exe")
        self.assertEqual(watch._matching([game, other], marker), [10])

    def test_marker_strips_directories_and_case(self):
        self.assertEqual(watch.exe_marker("C:\\X\\GAME.EXE"), "/game.exe")


class StopExisting(unittest.TestCase):
    def test_stale_pids_classifies_and_ignores_unrelated(self):
        wemod_exe = "/home/user/.local/share/wandlinux/wemod-11.0/WeMod.exe"
        procs = [
            (os.getpid(), ("python3", "-m", "wandlinux.watch", "--appid", "1")),
            (10, ("python3", "-m", "wandlinux.watch", "--appid", "42", "--wemod-exe", wemod_exe)),
            (11, ("sh", "-c", "grep wandlinux.watch /var/log/syslog")),
            (20, (r"Z:\home\user\.local\share\wandlinux\wemod-11.0\WeMod.exe", "--type=gpu")),
            (21, (r"C:\windows\system32\start.exe", "/unix", wemod_exe)),
            (22, (r"Z:\home\user\.local\share\wandlinux\wand-12.0\Wand.exe",)),
            (30, ("/usr/bin/bwrap", "--bind", "/", "/", "wine", wemod_exe)),
            (31, ("flatpak", "run", "com.github.Matoking.protontricks", wemod_exe)),
            (32, ("/usr/bin/python3", "/usr/bin/protontricks-launch", "--appid", "42", wemod_exe)),
            (40, ("/usr/bin/bwrap", "--bind", "/", "/", "/bin/sh")),
            (41, ("/usr/bin/protontricks", "--gui")),
            (42, ("flatpak", "run", "com.valvesoftware.Steam")),
            (43, (r"C:\windows\system32\steam.exe", wemod_exe)),
        ]
        watchers, apps, wrappers = watch.stale_pids(wemod_exe, procs)
        self.assertEqual(watchers, [10])
        self.assertEqual(apps, [20, 21, 22])
        self.assertEqual(wrappers, [30, 31, 32])

    def test_stale_pids_without_wemod_exe(self):
        procs = [
            (10, ("python3", "-m", "wandlinux.watch", "--appid", "7")),
            (20, ("/opt/data/wandlinux/wemod-11/WeMod.exe",)),
            (30, ("protontricks-launch", "--appid", "7", "/opt/data/wandlinux/wand-12/Wand.exe")),
            (40, ("/opt/other/WeMod.exe",)),
        ]
        self.assertEqual(watch.stale_pids(None, procs), ([10], [20], [30]))

    def test_stop_existing_kill_order_and_dry_run(self):
        wemod_exe = "/home/user/.local/share/wandlinux/wemod-11.0/WeMod.exe"
        procs = [
            (10, ("python3", "-m", "wandlinux.watch", "--appid", "42")),
            (20, (wemod_exe,)),
            (30, ("bwrap", "wine", wemod_exe)),
        ]
        signals: list[tuple[int, int]] = []

        def fake_kill(pid, sig):
            signals.append((pid, sig))
            if sig == 0:
                raise ProcessLookupError

        dry_res = watch.stop_existing(wemod_exe, procs=lambda: procs, kill=fake_kill, dry_run=True)
        self.assertEqual(dry_res, {"watchers": [10], "apps": [20], "wrappers": [30]})
        self.assertEqual(signals, [])

        res = watch.stop_existing(wemod_exe, procs=lambda: procs, kill=fake_kill)
        self.assertEqual(res, {"watchers": [10], "apps": [20], "wrappers": [30]})
        term_order = [pid for pid, sig in signals if sig == signal.SIGTERM]
        self.assertEqual(term_order, [10, 20, 30])

    def test_format_stop_summary(self):
        self.assertEqual(
            watch.format_stop_summary({"watchers": [], "apps": [], "wrappers": []}),
            "no running WeMod/WandLinux processes",
        )
        self.assertEqual(
            watch.format_stop_summary({"watchers": [1], "apps": [2, 3], "wrappers": [4]}),
            "stopped 4 process(es) (1 watcher(s), 2 wemod, 1 wrapper(s))",
        )
        self.assertEqual(
            watch.format_stop_summary(
                {"watchers": [], "apps": [2], "wrappers": []}, dry_run=True
            ),
            "would stop 1 process(es) (1 wemod)",
        )

    def test_watch_stops_stale_before_launching(self):
        game = proc(100, GAME_EXE)
        stale_wemod = proc(150, "/opt/wandlinux/wemod-11/WeMod.exe")
        new_wemod = proc(200, "/opt/wandlinux/wemod-11/WeMod.exe")
        events: list[str] = []

        def fake_kill(pid, sig):
            if sig == signal.SIGTERM:
                events.append(f"kill:{pid}")
            elif sig == 0:
                raise ProcessLookupError

        def fake_launcher(appid, exe, extra):
            events.append(f"launch:{appid}")

        script = iter([[game], [game, stale_wemod], [game, new_wemod], []])
        rc = watch.watch(
            42,
            "/opt/wandlinux/wemod-11/WeMod.exe",
            marker="steamapps/common/dave the diver",
            interval=3.0,
            procs=lambda: next(script),
            kill=fake_kill,
            sleep=lambda _s: None,
            clock=lambda: 0.0,
            launch_when_game_runs=True,
            launcher=fake_launcher,
            delay=0.0,
        )
        self.assertEqual(rc, 0)
        self.assertEqual(events, ["kill:150", "launch:42"])

    def test_spawn_watcher_rotates_existing_log(self):
        import io

        with tempfile.TemporaryDirectory() as d, \
             mock.patch.dict("os.environ", {"XDG_STATE_HOME": d}, clear=False), \
             mock.patch.object(watch, "watcher_running", return_value=False), \
             mock.patch.object(watch.subprocess, "Popen", return_value=mock.Mock()):
            log_path = watch._watch_log_path(274190)
            log_path.parent.mkdir(parents=True, exist_ok=True)
            log_path.write_text("previous crashed run\n", encoding="utf-8")
            watch.spawn_watcher(274190, "/opt/wemod/WeMod.exe")
            prev_path = log_path.with_name("watch-274190.prev.log")
            self.assertTrue(prev_path.is_file())
            self.assertEqual(prev_path.read_text(encoding="utf-8"), "previous crashed run\n")
            self.assertTrue(log_path.is_file())
            self.assertEqual(log_path.read_text(encoding="utf-8"), "")

    def test_watch_emits_timestamped_lifecycle_lines(self):
        import contextlib
        import io
        import re

        game = proc(100, GAME_EXE)
        wemod = proc(200, r"Z:\opt\wemod\WeMod.exe")
        script = iter([[game], [game], [game, wemod], []])
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc = watch.watch(
                42,
                WEMOD_EXE,
                marker="steamapps/common/dave the diver",
                interval=3.0,
                procs=lambda: next(script),
                kill=mock.Mock(),
                sleep=lambda _s: None,
                clock=lambda: 0.0,
                launch_when_game_runs=True,
                launcher=lambda *a: None,
                delay=0.0,
            )
        self.assertEqual(rc, 0)
        out = buf.getvalue()
        self.assertRegex(out, re.compile(r"\[\d{2}:\d{2}:\d{2}\] watch: game 42 detected;"))
        self.assertRegex(out, re.compile(r"\[\d{2}:\d{2}:\d{2}\] watch: WeMod detected"))
        self.assertRegex(out, re.compile(r"\[\d{2}:\d{2}:\d{2}\] watch: WeMod exited; watcher exiting"))
