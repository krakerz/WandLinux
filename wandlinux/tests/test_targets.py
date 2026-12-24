import os
import struct
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from wandlinux import targets
from wandlinux import prefix


def _write_environ(pid_dir: Path, **env):
    data = b"".join(k.encode() + b"=" + v.encode() + b"\0" for k, v in env.items())
    (pid_dir / "environ").write_bytes(data)


def _write_cmdline(pid_dir: Path, *argv):
    (pid_dir / "cmdline").write_bytes(b"\0".join(a.encode() for a in argv) + b"\0")


class FakeProc:
    """Build a fake /proc tree and return its root Path."""

    def __init__(self):
        self.root = Path(tempfile.mkdtemp())

    def add_pid(self, pid: int, environ: dict, cmdline: list[str]):
        d = self.root / str(pid)
        d.mkdir(parents=True)
        _write_environ(d, **environ)
        _write_cmdline(d, *cmdline)
        return d

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


class RunningTargetsTests(unittest.TestCase):
    def test_steam_running_grouped(self):
        with FakeProc() as fp:
            pfx = fp.root / "steamapps/compatdata/1868140/pfx"
            (pfx / "drive_c").mkdir(parents=True)
            fp.add_pid(
                100,
                {"STEAM_COMPAT_DATA_PATH": str(fp.root / "steamapps/compatdata/1868140")},
                ["DaveTheDiver.exe"],
            )
            fp.add_pid(
                101,
                {"STEAM_COMPAT_DATA_PATH": str(fp.root / "steamapps/compatdata/1868140")},
                ["explorer.exe", "WeMod.exe"],
            )
            # pid without compat env -> skipped
            fp.add_pid(102, {"FOO": "bar"}, ["notepad.exe"])
            # environ that is a directory -> skipped
            d = fp.root / "103"
            d.mkdir()
            (d / "environ").mkdir()
            out = targets.running_targets(proc_root=fp.root)
        self.assertEqual(len(out), 1)
        t = out[0]
        self.assertEqual(t.kind, "steam")
        self.assertEqual(t.appid, "1868140")
        self.assertTrue(t.running)
        self.assertTrue(t.wemod_running)
        self.assertIn("DaveTheDiver.exe", t.exes)
        # explorer is a helper, not listed; WeMod is wemod, not in exes
        self.assertNotIn("explorer.exe", t.exes)
        self.assertNotIn("WeMod.exe", t.exes)

    def test_umu_running(self):
        with FakeProc() as fp:
            pfx = fp.root / "Games/default"
            (pfx / "drive_c").mkdir(parents=True)
            fp.add_pid(
                200,
                {"WINEPREFIX": str(fp.root / "Games/default")},
                ["Game.exe"],
            )
            out = targets.running_targets(proc_root=fp.root)
        self.assertEqual(len(out), 1)
        t = out[0]
        self.assertEqual(t.kind, "umu")
        self.assertEqual(t.prefix, pfx)
        self.assertEqual(t.name, "Games")
        self.assertIn("Game.exe", t.exes)
        self.assertFalse(t.wemod_running)

    def test_sort_steam_first(self):
        with FakeProc() as fp:
            steam_pfx = fp.root / "steamapps/compatdata/1/pfx"
            (steam_pfx / "drive_c").mkdir(parents=True)
            umu_pfx = fp.root / "Games/zzz"
            (umu_pfx / "drive_c").mkdir(parents=True)
            fp.add_pid(
                1,
                {"STEAM_COMPAT_DATA_PATH": str(fp.root / "steamapps/compatdata/1")},
                ["Beta.exe"],
            )
            fp.add_pid(
                2,
                {"WINEPREFIX": str(fp.root / "Games/zzz")},
                ["Alpha.exe"],
            )
            out = targets.running_targets(proc_root=fp.root)
        names = [t.name for t in out]
        self.assertEqual(names, ["appid 1", "Games"])

    def test_ignores_protontricks_srt_daemons(self):
        with FakeProc() as fp:
            steam_pfx = fp.root / "steamapps/compatdata/1868140/pfx"
            (steam_pfx / "drive_c").mkdir(parents=True)
            compat = str(fp.root / "steamapps/compatdata/1868140")
            fp.add_pid(
                10,
                {"STEAM_COMPAT_DATA_PATH": compat},
                ["/path/to/x86_64-linux-gnu-srt-launcher-service", "--bus-name=com.github.Matoking.protontricks.App1868140_abc"],
            )
            fp.add_pid(
                11,
                {"STEAM_COMPAT_DATA_PATH": compat},
                ["/path/to/pv-adverb", "--", "/path/to/srt-launcher-service"],
            )
            fp.add_pid(
                12,
                {"STEAM_COMPAT_DATA_PATH": compat},
                ["/path/to/srt-bwrap", "--args", "27"],
            )
            out = targets.running_targets(proc_root=fp.root)
        self.assertEqual(out, [])

    def test_ignores_standalone_wandlinux_prefix(self):
        with FakeProc() as fp, tempfile.TemporaryDirectory() as data_home:
            standalone = Path(data_home) / "wandlinux/prefix"
            (standalone / "drive_c").mkdir(parents=True)
            fp.add_pid(
                10,
                {"WINEPREFIX": str(standalone)},
                ["SomeTool.exe"],
            )
            with mock.patch.dict(os.environ, {"XDG_DATA_HOME": data_home}):
                out = targets.running_targets(proc_root=fp.root)
        self.assertEqual(out, [])

    def test_ignores_prefix_with_only_helpers_or_wemod(self):
        with FakeProc() as fp:
            steam_pfx = fp.root / "steamapps/compatdata/1868140/pfx"
            (steam_pfx / "drive_c").mkdir(parents=True)
            compat = str(fp.root / "steamapps/compatdata/1868140")
            fp.add_pid(10, {"STEAM_COMPAT_DATA_PATH": compat}, ["explorer.exe"])
            fp.add_pid(11, {"STEAM_COMPAT_DATA_PATH": compat}, ["WeMod.exe"])
            fp.add_pid(12, {"STEAM_COMPAT_DATA_PATH": compat}, ["wineserver"])
            out = targets.running_targets(proc_root=fp.root)
        self.assertEqual(out, [])

    def test_umu_custom_prefix_captures_steam_appid(self):
        with FakeProc() as fp:
            pfx = fp.root / "Games/custom/pfx"
            (pfx / "drive_c").mkdir(parents=True)
            fp.add_pid(
                20,
                {
                    "STEAM_COMPAT_DATA_PATH": str(pfx.parent),
                    "SteamAppId": "3123456789",
                },
                ["CustomGame.exe"],
            )
            out = targets.running_targets(proc_root=fp.root)
        self.assertEqual(len(out), 1)
        self.assertEqual(out[0].kind, "umu")
        self.assertEqual(out[0].appid, "3123456789")
        self.assertEqual(out[0].exes, ("CustomGame.exe",))

    def test_wine_combined_argv0_detects_wemod_and_game_with_space(self):
        with FakeProc() as fp:
            pfx = fp.root / "steamapps/compatdata/274190/pfx"
            (pfx / "drive_c").mkdir(parents=True)
            compat = str(fp.root / "steamapps/compatdata/274190")
            fp.add_pid(
                100,
                {"STEAM_COMPAT_DATA_PATH": compat},
                [r"Z:\Games\My Game.exe --windowed"],
            )
            fp.add_pid(
                101,
                {"STEAM_COMPAT_DATA_PATH": compat},
                [r"Z:\home\u\.local\share\wandlinux\wemod-11.6.0\WeMod.exe --no-sandbox"],
            )
            out = targets.running_targets(proc_root=fp.root)
        self.assertEqual(len(out), 1)
        t = out[0]
        self.assertTrue(t.wemod_running)
        self.assertEqual(t.exes, ("My Game.exe",))

    def test_wemod_auxiliary_service_does_not_set_wemod_running(self):
        with FakeProc() as fp:
            pfx = fp.root / "steamapps/compatdata/274190/pfx"
            (pfx / "drive_c").mkdir(parents=True)
            compat = str(fp.root / "steamapps/compatdata/274190")
            fp.add_pid(100, {"STEAM_COMPAT_DATA_PATH": compat}, ["Broforce_beta.exe"])
            fp.add_pid(
                101,
                {"STEAM_COMPAT_DATA_PATH": compat},
                [r"Z:\home\u\.local\share\wandlinux\wemod-11.6.0\WeModAuxiliaryService.exe"],
            )
            fp.add_pid(
                102,
                {"STEAM_COMPAT_DATA_PATH": compat},
                [r"Z:\home\u\.local\share\wandlinux\wemod-11.6.0\WeMod_ExecutionStub.exe"],
            )
            out = targets.running_targets(proc_root=fp.root)
        self.assertEqual(len(out), 1)
        self.assertFalse(out[0].wemod_running)
        self.assertIn("Broforce_beta.exe", out[0].exes)

    def test_quoted_game_exe_with_space_and_flag(self):
        self.assertEqual(
            targets._exe_token(r'"C:\Program Files\Game Name.exe" --flag'),
            "game name.exe",
        )
        self.assertEqual(
            targets._exe_token(r"Z:\home\u\wemod-11.6.0\WeMod.exe --no-sandbox"),
            "wemod.exe",
        )
        self.assertEqual(
            targets._exe_token(r"WeModAuxiliaryService.exe"),
            "wemodauxiliaryservice.exe",
        )


class AppNameTests(unittest.TestCase):
    def test_appmanifest_name(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            (root / "steamapps").mkdir(parents=True)
            (root / "steamapps" / f"appmanifest_42.acf").write_text(
                '"name" "Dave the Diver"'
            )
            self.assertEqual(targets.app_name("42", root), "Dave the Diver")

    def test_appname_none_when_missing(self):
        with tempfile.TemporaryDirectory() as d:
            self.assertIsNone(targets.app_name("99", d))


class ShortcutNamesTests(unittest.TestCase):
    def test_shortcuts_vdf(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            (root / "steamapps").mkdir(parents=True)
            appid_bytes = struct.pack("<I", 777)
            data = b"\x02appid\x00" + appid_bytes + b"\x01appname\x00" + b"My Shortcut Game\x00"
            userdata = root / "userdata"
            user = userdata / "1"
            (user / "config").mkdir(parents=True)
            (user / "config" / "shortcuts.vdf").write_bytes(data)
            with mock.patch.object(targets.prefix, "find_steam_root", return_value=root):
                names = targets.shortcut_names(root)
        self.assertEqual(names.get("777"), "My Shortcut Game")


class KnownTargetsTests(unittest.TestCase):
    def test_steam_known(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            cd = root / "steamapps" / "compatdata"
            pfx = cd / "5" / "pfx"
            (pfx / "drive_c").mkdir(parents=True)
            (cd / "5" / "version").write_text("x")
            (root / "steamapps" / f"appmanifest_5.acf").write_text('"name" "Game Five"')
            out = targets.known_targets(steam_root=root, extra_dirs=[])
        self.assertEqual(len(out), 1)
        t = out[0]
        self.assertEqual(t.kind, "steam")
        self.assertEqual(t.appid, "5")
        self.assertEqual(t.name, "Game Five")

    def test_known_skips_appid_zero(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            cd = root / "steamapps" / "compatdata"
            pfx = cd / "0" / "pfx"
            (pfx / "drive_c").mkdir(parents=True)
            (cd / "0" / "version").write_text("x")
            out = targets.known_targets(steam_root=root, extra_dirs=[])
        self.assertEqual(out, [])

    def test_umu_extra_dir(self):
        with tempfile.TemporaryDirectory() as d:
            pfx = Path(d) / "Games" / "mygame"
            (pfx / "drive_c").mkdir(parents=True)
            with mock.patch.object(
                targets.prefix, "find_steam_root", side_effect=prefix.PrefixError("no steam")
            ):
                out = targets.known_targets(extra_dirs=[Path(d) / "Games"])
        self.assertEqual(len(out), 1)
        self.assertEqual(out[0].kind, "umu")
        self.assertEqual(out[0].name, "Games")

    def test_merge_dedup(self):
        running = [
            targets.Target(kind="steam", prefix=Path("/a/pfx"), appid="1", name="A", running=True)
        ]
        known = [
            targets.Target(kind="steam", prefix=Path("/a/pfx"), appid="1", name="A"),
            targets.Target(kind="umu", prefix=Path("/b/pfx"), name="B"),
        ]
        merged = targets.merge(running, known)
        prefixes = [str(t.prefix) for t in merged]
        self.assertEqual(prefixes, ["/a/pfx", "/b/pfx"])
        self.assertEqual(len(merged), 2)
