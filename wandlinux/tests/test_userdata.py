import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from wandlinux import userdata


def make_prefix(root: Path) -> tuple[Path, Path]:
    pfx = root / "pfx"
    roaming = pfx / "drive_c/users/steamuser/AppData/Roaming"
    roaming.mkdir(parents=True)
    return pfx, roaming


class UserdataTests(unittest.TestCase):
    def test_shared_userdata_dir(self):
        with tempfile.TemporaryDirectory() as d:
            with mock.patch.dict(os.environ, {"XDG_DATA_HOME": d}):
                self.assertEqual(
                    userdata.shared_userdata_dir(),
                    Path(d) / "wandlinux/wemod-userdata",
                )

    def test_creates_symlink(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            pfx, roaming = make_prefix(root)
            shared = root / "shared"
            msg = userdata.link_userdata(pfx, shared)
            self.assertIn("linked", msg)
            self.assertTrue((roaming / "WeMod").is_symlink())
            self.assertEqual((roaming / "WeMod").resolve(), shared.resolve())
            self.assertTrue(shared.is_dir())

    def test_already_linked(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            pfx, roaming = make_prefix(root)
            shared = root / "shared"
            userdata.link_userdata(pfx, shared)
            self.assertIn("already linked", userdata.link_userdata(pfx, shared))

    def test_moves_existing_into_empty_shared(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            pfx, roaming = make_prefix(root)
            live = roaming / "WeMod"
            live.mkdir()
            (live / "login.dat").write_text("token")
            shared = root / "shared"
            userdata.link_userdata(pfx, shared)
            self.assertTrue((roaming / "WeMod").is_symlink())
            self.assertEqual((shared / "login.dat").read_text(), "token")

    def test_backs_up_existing_when_shared_populated(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            pfx, roaming = make_prefix(root)
            live = roaming / "WeMod"
            live.mkdir()
            (live / "mine.dat").write_text("mine")
            shared = root / "shared"
            shared.mkdir()
            (shared / "theirs.dat").write_text("theirs")
            userdata.link_userdata(pfx, shared)
            self.assertTrue((roaming / "WeMod").is_symlink())
            bak = roaming / "WeMod.wandlinux-bak"
            self.assertEqual((bak / "mine.dat").read_text(), "mine")
            self.assertEqual((shared / "theirs.dat").read_text(), "theirs")

    def test_repoints_other_symlink(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            pfx, roaming = make_prefix(root)
            other = root / "other"
            other.mkdir()
            (roaming / "WeMod").symlink_to(other, target_is_directory=True)
            shared = root / "shared"
            userdata.link_userdata(pfx, shared)
            self.assertEqual((roaming / "WeMod").resolve(), shared.resolve())

    def test_dry_run_changes_nothing(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            pfx, roaming = make_prefix(root)
            live = roaming / "WeMod"
            live.mkdir()
            shared = root / "shared"
            msg = userdata.link_userdata(pfx, shared, dry_run=True)
            self.assertIn("[dry-run]", msg)
            self.assertTrue(live.is_dir())
            self.assertFalse(live.is_symlink())
            self.assertFalse(shared.exists())


if __name__ == "__main__":
    unittest.main()


class WandUserdataTests(unittest.TestCase):
    def test_wand_links_separate_dir(self):
        with tempfile.TemporaryDirectory() as t, mock.patch.dict(os.environ, {"XDG_DATA_HOME": t}):
            pfx, roaming = make_prefix(Path(t))
            userdata.link_userdata(pfx, app_dir="Wand")
            link = roaming / "Wand"
            self.assertTrue(link.is_symlink())
            self.assertEqual(link.resolve().name, "wand-userdata")


class SanitizeWindowBoundsTests(unittest.TestCase):
    def _write_init(self, udir: Path, content: str) -> Path:
        p = udir / "App" / "init.json"
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(content, encoding="utf-8")
        return p

    def test_missing_init_json_returns_none(self):
        with tempfile.TemporaryDirectory() as d:
            udir = Path(d)
            self.assertIsNone(userdata.sanitize_window_bounds(udir, screen=(1280, 800)))
            self.assertFalse((udir / "App" / "init.json").exists())

    def test_corrupt_json_returns_none_and_leaves_file_untouched(self):
        with tempfile.TemporaryDirectory() as d:
            p = self._write_init(Path(d), "{not valid json")
            self.assertIsNone(userdata.sanitize_window_bounds(Path(d), screen=(1280, 800)))
            self.assertEqual(p.read_text(encoding="utf-8"), "{not valid json")

    def test_valid_bounds_inside_screen_leaves_file_untouched(self):
        with tempfile.TemporaryDirectory() as d:
            raw = json.dumps(
                {
                    "windows": {
                        "main": {
                            "bounds": {"x": 80, "y": 37, "width": 1000, "height": 700},
                            "isMaximized": False,
                        }
                    }
                }
            )
            p = self._write_init(Path(d), raw)
            self.assertIsNone(userdata.sanitize_window_bounds(Path(d), screen=(1280, 800)))
            self.assertEqual(p.read_text(encoding="utf-8"), raw)

    def test_oversized_desktop_bounds_clears_bounds_and_preserves_other_keys(self):
        with tempfile.TemporaryDirectory() as d:
            data = {
                "version": 3,
                "windows": {
                    "main": {
                        "bounds": {"x": 80, "y": 37, "width": 1440, "height": 825},
                        "isMaximized": True,
                    }
                },
            }
            p = self._write_init(Path(d), json.dumps(data))
            msg = userdata.sanitize_window_bounds(Path(d), screen=(1280, 800))
            self.assertIsNotNone(msg)
            self.assertIn("cleared window bounds", msg)
            updated = json.loads(p.read_text(encoding="utf-8"))
            self.assertEqual(updated["version"], 3)
            self.assertTrue(updated["windows"]["main"]["isMaximized"])
            self.assertNotIn("bounds", updated["windows"]["main"])

    def test_partially_offscreen_bounds_clears_bounds(self):
        with tempfile.TemporaryDirectory() as d:
            data = {
                "windows": {
                    "main": {"bounds": {"x": 200, "y": 50, "width": 1200, "height": 700}}
                }
            }
            p = self._write_init(Path(d), json.dumps(data))
            msg = userdata.sanitize_window_bounds(Path(d), screen=(1280, 800))
            self.assertIsNotNone(msg)
            updated = json.loads(p.read_text(encoding="utf-8"))
            self.assertNotIn("bounds", updated["windows"]["main"])

    def test_negative_coords_with_no_screen_clears_bounds(self):
        with tempfile.TemporaryDirectory() as d:
            data = {
                "windows": {
                    "main": {"bounds": {"x": -32000, "y": -32000, "width": 160, "height": 31}}
                }
            }
            p = self._write_init(Path(d), json.dumps(data))
            msg = userdata.sanitize_window_bounds(Path(d), screen=None)
            self.assertIsNotNone(msg)
            updated = json.loads(p.read_text(encoding="utf-8"))
            self.assertNotIn("bounds", updated["windows"]["main"])

    def test_tiny_size_clears_bounds(self):
        with tempfile.TemporaryDirectory() as d:
            data = {
                "windows": {
                    "main": {"bounds": {"x": 100, "y": 100, "width": 100, "height": 100}}
                }
            }
            p = self._write_init(Path(d), json.dumps(data))
            msg = userdata.sanitize_window_bounds(Path(d), screen=(1280, 800))
            self.assertIsNotNone(msg)
            updated = json.loads(p.read_text(encoding="utf-8"))
            self.assertNotIn("bounds", updated["windows"]["main"])

    def test_dry_run_does_not_modify_file(self):
        with tempfile.TemporaryDirectory() as d:
            raw = json.dumps(
                {
                    "windows": {
                        "main": {"bounds": {"x": 80, "y": 37, "width": 1440, "height": 825}}
                    }
                }
            )
            p = self._write_init(Path(d), raw)
            msg = userdata.sanitize_window_bounds(Path(d), screen=(1280, 800), dry_run=True)
            self.assertIsNotNone(msg)
            self.assertIn("[dry-run]", msg)
            self.assertEqual(p.read_text(encoding="utf-8"), raw)
