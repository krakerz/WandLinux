import io
import os
import stat
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from wandlinux import install


class SourceBinTests(unittest.TestCase):
    def test_source_bin_found(self):
        self.assertIsNotNone(install.source_bin())
        self.assertTrue(install.source_bin().is_file())
        self.assertEqual(install.source_bin().name, "wandlinux")


class LinkBinTests(unittest.TestCase):
    def test_link_new(self):
        with tempfile.TemporaryDirectory() as d:
            dest = Path(d) / "bin"
            msg = install.link_bin(dest_dir=dest)
            link = dest / "wandlinux"
            self.assertTrue(link.is_symlink())
            self.assertEqual(link.resolve(), install.source_bin().resolve())
            self.assertIn("linked", msg)
            again = install.link_bin(dest_dir=dest)
            self.assertIn("already linked", again)

    def test_link_no_checkout(self):
        with mock.patch.object(install, "source_bin", return_value=None):
            with self.assertRaises(install.InstallError):
                install.link_bin()


class OnPathTests(unittest.TestCase):
    def test_on_path(self):
        with tempfile.TemporaryDirectory() as d:
            self.assertTrue(install.on_path(Path(d), env={"PATH": str(d)}))
            self.assertFalse(install.on_path(Path(d), env={"PATH": "/other"}))
            self.assertTrue(
                install.on_path(Path(d), env={"PATH": "/other:" + str(d) + ":/more"})
            )


class PipxCommandTests(unittest.TestCase):
    def test_pipx_command(self):
        cmd = install.pipx_command()
        self.assertIsNotNone(cmd)
        self.assertTrue(cmd.startswith("pipx install "))
        self.assertIn('"', cmd)


class DesktopEntryTests(unittest.TestCase):
    def test_desktop_entry_text(self):
        text = install.desktop_entry("/usr/bin/wandlinux")
        self.assertIn("[Desktop Entry]", text)
        self.assertIn("Type=Application", text)
        self.assertIn("Name=WandLinux", text)
        self.assertIn("Exec=/usr/bin/wandlinux gui", text)
        self.assertIn("Icon=applications-games", text)
        self.assertIn("Terminal=false", text)
        self.assertIn("Categories=Game;Utility;", text)

    def test_write_desktop_entry_tmp(self):
        with tempfile.TemporaryDirectory() as d:
            app = Path(d) / "applications"
            msg = install.write_desktop_entry(dest_dir=app, exec_cmd="/usr/bin/wandlinux")
            target = app / "wandlinux.desktop"
            self.assertTrue(target.is_file())
            self.assertIn("wrote", msg)
            content = target.read_text()
            self.assertIn("Exec=/usr/bin/wandlinux gui", content)
            mode = target.stat().st_mode
            self.assertTrue(mode & stat.S_IXUSR)

    def test_write_desktop_entry_no_exec(self):
        with tempfile.TemporaryDirectory() as d:
            app = Path(d) / "applications"
            with mock.patch.object(install, "source_bin", return_value=None):
                with mock.patch("shutil.which", return_value=None):
                    with self.assertRaises(install.InstallError):
                        install.write_desktop_entry(dest_dir=app)


class DefaultsTests(unittest.TestCase):
    def test_install_error_is_exception(self):
        self.assertTrue(issubclass(install.InstallError, Exception))
