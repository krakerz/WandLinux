import io
import os
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest import mock

from wandlinux import extract


def make_zip(entries: dict[str, bytes]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        for name, data in entries.items():
            z.writestr(name, data)
    return buf.getvalue()


def make_bin_dir(root: Path) -> Path:
    d = root / "wemod"
    (d / "resources").mkdir(parents=True)
    (d / "WeMod.exe").write_bytes(b"MZ")
    (d / "resources/app.asar").write_bytes(b"asar")
    return d


class ExtractTests(unittest.TestCase):
    def test_data_home(self):
        with tempfile.TemporaryDirectory() as d:
            with mock.patch.dict(os.environ, {"XDG_DATA_HOME": d}):
                self.assertEqual(extract.data_home(), Path(d) / "wandlinux")
                self.assertEqual(
                    extract.default_shared_dir(), Path(d) / "wandlinux/wemod-11.6"
                )

    def test_validate_bin_dir(self):
        with tempfile.TemporaryDirectory() as d:
            with self.assertRaises(extract.ExtractError):
                extract.validate_bin_dir(Path(d))
            self.assertTrue(extract.is_populated(make_bin_dir(Path(d))))

    def test_from_dir(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            src = make_bin_dir(root)
            dest = root / "dest"
            self.assertIn("copied", extract.from_dir(src, dest))
            self.assertTrue(extract.is_populated(dest))
            self.assertEqual((dest / "WeMod.exe").read_bytes(), b"MZ")
            self.assertIn("already populated", extract.from_dir(src, dest))
            (src / "WeMod.exe").write_bytes(b"MZ2")
            self.assertIn("copied", extract.from_dir(src, dest, force=True))
            self.assertEqual((dest / "WeMod.exe").read_bytes(), b"MZ2")

    def test_from_dir_same_path(self):
        with tempfile.TemporaryDirectory() as d:
            src = make_bin_dir(Path(d))
            with self.assertRaises(extract.ExtractError):
                extract.from_dir(src, src)

    def test_from_dir_dry_run(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            src = make_bin_dir(root)
            dest = root / "dest"
            msg = extract.from_dir(src, dest, dry_run=True)
            self.assertIn("[dry-run]", msg)
            self.assertFalse(dest.exists())

    def test_find_embedded_zip(self):
        payload = make_zip({"hello.txt": b"hi"})
        installer = b"MZ" + b"\x00" * 128 + payload + b"trailing"
        found = extract.find_embedded_zip(installer)
        with zipfile.ZipFile(io.BytesIO(found)) as z:
            self.assertEqual(z.namelist(), ["hello.txt"])
            self.assertEqual(z.read("hello.txt"), b"hi")

    def test_find_embedded_zip_absent(self):
        with self.assertRaises(extract.ExtractError):
            extract.find_embedded_zip(b"MZ" + b"\x00" * 64)

    def test_from_installer(self):
        inner = make_zip(
            {
                "lib/net45/WeMod.exe": b"MZ",
                "lib/net45/resources/app.asar": b"asar",
                "lib/net45/docs/readme.txt": b"hi",
                # zip-slip attempt: must be skipped
                "lib/net45/../../../escape.txt": b"evil",
            }
        )
        outer = make_zip(
            {"WeMod-11.6.0-full.nupkg": inner, "RELEASES": b""}
        )
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            installer = root / "WeMod-Setup.exe"
            installer.write_bytes(b"MZ" + b"\x00" * 64 + outer)
            dest = root / "dest"
            msg = extract.from_installer(installer, dest)
            self.assertIn("extracted", msg)
            self.assertTrue(extract.is_populated(dest))
            self.assertTrue((dest / "docs/readme.txt").is_file())
            self.assertFalse((root / "escape.txt").exists())

    def test_from_installer_no_nupkg(self):
        outer = make_zip({"RELEASES": b"x"})
        with tempfile.TemporaryDirectory() as d:
            installer = Path(d) / "setup.exe"
            installer.write_bytes(b"MZ" + outer)
            with self.assertRaises(extract.ExtractError):
                extract.from_installer(installer, Path(d) / "dest")

    def test_from_installer_bad_inner_zip(self):
        outer = make_zip({"WeMod-1.0-full.nupkg": b"not a zip"})
        with tempfile.TemporaryDirectory() as d:
            installer = Path(d) / "setup.exe"
            installer.write_bytes(b"MZ" + outer)
            with self.assertRaises(extract.ExtractError):
                extract.from_installer(installer, Path(d) / "dest")

    def test_from_installer_missing(self):
        with tempfile.TemporaryDirectory() as d:
            with self.assertRaises(extract.ExtractError):
                extract.from_installer(Path(d) / "nope.exe", Path(d) / "dest")

    def test_from_installer_dry_run(self):
        with tempfile.TemporaryDirectory() as d:
            installer = Path(d) / "setup.exe"
            installer.write_bytes(b"MZ")
            dest = Path(d) / "dest"
            msg = extract.from_installer(installer, dest, dry_run=True)
            self.assertIn("[dry-run]", msg)
            self.assertFalse(dest.exists())


if __name__ == "__main__":
    unittest.main()


def make_asar(path: Path, version: str) -> None:
    import json
    import struct

    pkg = json.dumps({"name": "x", "version": version}).encode()
    header = json.dumps({"files": {"package.json": {"size": len(pkg), "offset": "0"}}}).encode()
    pad = (-len(header)) % 4
    payload = struct.pack("<I", len(header)) + header + b"\0" * pad
    prefix = struct.pack("<II", 4, len(payload) + 4) + struct.pack("<I", len(payload))
    path.write_bytes(prefix + payload + pkg)


def make_wand_dir(root: Path, version: str = "12.68.0") -> Path:
    d = root / "wand"
    (d / "resources").mkdir(parents=True)
    (d / "Wand.exe").write_bytes(b"MZ")
    (d / "WeMod.exe").write_bytes(b"MZ")  # 12.x ships this only as a stub
    make_asar(d / "resources/app.asar", version)
    return d


class FlavorTests(unittest.TestCase):
    def test_wand_flavor_launches_wand_exe(self):
        with tempfile.TemporaryDirectory() as t:
            d = make_wand_dir(Path(t))
            self.assertEqual(extract.detect_flavor(d), "wand")
            self.assertEqual(extract.main_exe(d).name, "Wand.exe")
            self.assertTrue(extract.is_populated(d))

    def test_wemod_flavor(self):
        with tempfile.TemporaryDirectory() as t:
            d = make_bin_dir(Path(t))
            self.assertEqual(extract.detect_flavor(d), "wemod")
            self.assertEqual(extract.main_exe(d).name, "WeMod.exe")

    def test_read_version_and_dir_name(self):
        with tempfile.TemporaryDirectory() as t:
            d = make_wand_dir(Path(t))
            self.assertEqual(extract.read_version(d), "12.68.0")
            self.assertEqual(extract.shared_dir_name(d), "wand-12.68.0")

    def test_unreadable_asar_falls_back(self):
        with tempfile.TemporaryDirectory() as t:
            d = make_bin_dir(Path(t))
            self.assertIsNone(extract.read_version(d))
            self.assertEqual(extract.shared_dir_name(d), "wemod-11.6")

    def test_find_shared_dir_picks_newest(self):
        with tempfile.TemporaryDirectory() as t, mock.patch.dict(
            os.environ, {"XDG_DATA_HOME": t}
        ):
            home = extract.data_home()
            for name, mk in (("wemod-11.6", make_bin_dir), ("wand-12.68.0", make_wand_dir)):
                src = mk(Path(t) / name)
                extract.from_dir(src, home / name)
            self.assertEqual(extract.find_shared_dir().name, "wand-12.68.0")

    def test_find_shared_dir_default_when_empty(self):
        with tempfile.TemporaryDirectory() as t, mock.patch.dict(
            os.environ, {"XDG_DATA_HOME": t}
        ):
            self.assertEqual(extract.find_shared_dir(), extract.default_shared_dir())


class InstallerAutoTests(unittest.TestCase):
    def test_named_from_content(self):
        with tempfile.TemporaryDirectory() as t, mock.patch.dict(
            os.environ, {"XDG_DATA_HOME": t}
        ):
            src = make_wand_dir(Path(t) / "src")

            def fake(installer, dest, force=False, dry_run=False):
                extract.shutil.copytree(src, dest)
                return "ok"

            with mock.patch.object(extract, "from_installer", side_effect=fake):
                msg = extract.from_installer_auto(Path("x.exe"))
            final = extract.data_home() / "wand-12.68.0"
            self.assertIn(str(final), msg)
            self.assertTrue(extract.is_populated(final))
            self.assertEqual(
                [p.name for p in extract.data_home().iterdir()], ["wand-12.68.0"]
            )
