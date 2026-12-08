import importlib.util
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

PLUGIN_DIR = Path(__file__).resolve().parent.parent
SPEC = importlib.util.spec_from_file_location("decky_wandlinux_main", PLUGIN_DIR / "main.py")
assert SPEC and SPEC.loader
decky_main = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(decky_main)


class DeckyBackendTests(unittest.IsolatedAsyncioTestCase):
    async def test_health_check_reports_wandlinux_and_missing_wemod(self):
        with tempfile.TemporaryDirectory() as d:
            home = Path(d)
            with mock.patch.object(decky_main, "_target_user", return_value=("deck", home, 1000)):
                res = await decky_main.Plugin().health_check()
            self.assertEqual(res["user"], "deck")
            self.assertTrue(res["plugin_version"])
            self.assertTrue(res["wandlinux"]["ok"])
            self.assertFalse(res["wemod"]["ok"])

    async def test_get_launch_option_uses_wandlinux(self):
        with tempfile.TemporaryDirectory() as d:
            home = Path(d)
            with mock.patch.object(decky_main, "_target_user", return_value=("deck", home, 1000)), \
                 mock.patch.object(decky_main, "_find_wandlinux_bin", return_value="/home/deck/.local/bin/wandlinux"):
                res = await decky_main.Plugin().get_launch_option()
            self.assertEqual(res["command"], "/home/deck/.local/bin/wandlinux steam -- %command%")

    async def test_get_launch_option_prefers_home_wrapper(self):
        with tempfile.TemporaryDirectory() as d:
            home = Path(d)
            wrapper = home / ".wandlinux"
            wrapper.write_text("#!/bin/sh\n")
            wrapper.chmod(0o755)
            with mock.patch.object(decky_main, "_target_user", return_value=("deck", home, 1000)):
                res = await decky_main.Plugin().get_launch_option()
            self.assertEqual(res["command"], "~/.wandlinux %command%")

    async def test_get_prefix_status_missing_mscorlib(self):
        with tempfile.TemporaryDirectory() as d:
            pfx = Path(d) / "pfx"
            (pfx / "drive_c").mkdir(parents=True)
            with mock.patch.object(decky_main, "_target_user", return_value=("deck", Path(d), 1000)):
                res = await decky_main.Plugin().get_prefix_status(prefix_path=str(pfx))
            self.assertTrue(res["ok"])
            self.assertEqual(res["mscorlib"]["status"], "missing")

    async def test_attach_requires_target(self):
        with tempfile.TemporaryDirectory() as d:
            with mock.patch.object(decky_main, "_target_user", return_value=("deck", Path(d), 1000)):
                res = await decky_main.Plugin().attach_game()
            self.assertFalse(res["ok"])
            self.assertIn("required", res["error"])

    async def test_copy_to_clipboard_requires_text(self):
        res = await decky_main.Plugin().copy_to_clipboard("")
        self.assertFalse(res["ok"])
        self.assertIn("required", res["error"])

    async def test_copy_to_clipboard_uses_wl_copy(self):
        with tempfile.TemporaryDirectory() as d:
            fake_proc = mock.Mock(returncode=0, stderr="")
            with mock.patch.object(decky_main, "_target_user", return_value=("deck", Path(d), 1000)), \
                 mock.patch.object(decky_main, "_user_env", return_value={"WAYLAND_DISPLAY": "gamescope-0"}), \
                 mock.patch.object(decky_main.shutil, "which", side_effect=lambda b: "/usr/bin/wl-copy" if b == "wl-copy" else None), \
                 mock.patch.object(decky_main.subprocess, "run", return_value=fake_proc) as run_mock:
                res = await decky_main.Plugin().copy_to_clipboard("wandlinux steam -- %command%")
            self.assertTrue(res["ok"])
            self.assertEqual(res["method"], "wl-copy")
            run_mock.assert_called_once()
            self.assertEqual(run_mock.call_args.kwargs["input"], "wandlinux steam -- %command%")

    async def test_prepare_prefix_patches_and_returns_compatdata(self):
        with tempfile.TemporaryDirectory() as d:
            home = Path(d)
            compat = home / "compatdata" / "1868140"
            pfx = compat / "pfx"
            (pfx / "drive_c").mkdir(parents=True)
            fake_res = mock.Mock(path=pfx / "mscorlib.dll", status="patched", message="ok")
            with mock.patch.object(decky_main, "_target_user", return_value=("deck", home, 1000)), \
                 mock.patch.object(decky_main, "_ensure_wandlinux_importable", return_value=True), \
                 mock.patch("wandlinux.patch.patch_prefix", return_value=[fake_res]):
                res = await decky_main.Plugin().prepare_prefix(prefix_path=str(pfx), shared_login=False)
            self.assertTrue(res["ok"])
            self.assertEqual(res["compatdata"], str(compat))

    async def test_prepare_prefix_standalone_uninitialized(self):
        with tempfile.TemporaryDirectory() as d:
            home = Path(d)
            with mock.patch.object(decky_main, "_target_user", return_value=("deck", home, 1000)), \
                 mock.patch.object(decky_main, "_ensure_wandlinux_importable", return_value=True):
                res = await decky_main.Plugin().prepare_prefix(shared_login=False)
            self.assertTrue(res["ok"])
            self.assertFalse(res["initialized"])
            self.assertEqual(res["compatdata"], str(home / ".local/share/wandlinux/prefix"))

    def test_find_shortcut_by_exe(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            cfg = root / "userdata" / "12345" / "config"
            cfg.mkdir(parents=True)
            vdf = (
                b"\x000\x00\x02appid\x00\x78\x56\x34\x12"
                b"\x01AppName\x00WeMod\x00"
                b'\x01Exe\x00"/home/deck/.local/share/wandlinux/wemod-11.6.0/WeMod.exe"\x00'
            )
            (cfg / "shortcuts.vdf").write_bytes(vdf)
            found = decky_main._find_shortcut_by_exe(
                root, "/home/deck/.local/share/wandlinux/wemod-11.6.0/WeMod.exe"
            )
            self.assertEqual(found, 0x12345678)

    def test_as_user_cmd_preserves_display_under_root(self):
        env = {"HOME": "/home/deck", "DISPLAY": ":1", "WAYLAND_DISPLAY": "gamescope-0"}
        with mock.patch("os.geteuid", return_value=0), mock.patch("os.getuid", return_value=0):
            cmd = decky_main._as_user_cmd("deck", 1000, ["wandlinux", "attach"], env)
        self.assertEqual(cmd[:5], ["runuser", "-u", "deck", "--", "env"])
        self.assertIn("DISPLAY=:1", cmd)
        self.assertIn("WAYLAND_DISPLAY=gamescope-0", cmd)
        self.assertEqual(cmd[-2:], ["wandlinux", "attach"])
