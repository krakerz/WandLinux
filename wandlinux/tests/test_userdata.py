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
