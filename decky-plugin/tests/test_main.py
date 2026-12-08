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
            self.assertTrue(res["wandlinux"]["ok"])
            self.assertFalse(res["wemod"]["ok"])

    async def test_get_launch_option_uses_wandlinux(self):
        with tempfile.TemporaryDirectory() as d:
            home = Path(d)
            with mock.patch.object(decky_main, "_target_user", return_value=("deck", home, 1000)), \
                 mock.patch.object(decky_main, "_find_wandlinux_bin", return_value="/home/deck/.local/bin/wandlinux"):
                res = await decky_main.Plugin().get_launch_option()
            self.assertEqual(res["command"], "/home/deck/.local/bin/wandlinux steam -- %command%")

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
