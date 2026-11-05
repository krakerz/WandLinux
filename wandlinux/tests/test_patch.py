import struct
import tempfile
import unittest
from pathlib import Path

from wandlinux import patch


def fake_dll(ms=0x00040000, ls=0x00010000 * 0 + 1, pad=300):
    # ls=1 -> 4.0.0.1
    return (
        b"MZ" + b"\x00" * pad
        + patch.SIGNATURE + b"\x00\x00\x01\x00"
        + struct.pack("<IIII", ms, ls, ms, ls)
        + b"\xAA" * pad
    )


class PatchTests(unittest.TestCase):
    def test_version_ok(self):
        self.assertFalse(patch.version_ok((4, 0, 30319, 1)))
        self.assertFalse(patch.version_ok((4, 7, 2555, 0)))
        self.assertTrue(patch.version_ok((4, 7, 2556, 0)))
        self.assertTrue(patch.version_ok((4, 8, 0, 0)))
        self.assertTrue(patch.version_ok((5, 0, 0, 0)))

    def test_parse_version(self):
        self.assertEqual(patch.parse_version("4.8.4084.0"), (4, 8, 4084, 0))
        self.assertEqual(patch.parse_version("4.8"), (4, 8, 0, 0))
        with self.assertRaises(ValueError):
            patch.parse_version("4.x")

    def test_patch_buffer(self):
        buf = fake_dll()
        self.assertEqual(patch.read_version(buf), (4, 0, 0, 1))
        new, changed = patch.patch_buffer(buf)
        self.assertTrue(changed)
        self.assertEqual(len(new), len(buf))
        off = patch.find_signature(new)
        self.assertEqual(
            new[off + 8 : off + 24],
            struct.pack("<IIII", 0x00040008, 0x0FF40000, 0x00040008, 0x0FF40000),
        )
        self.assertEqual(patch.read_version(new), (4, 8, 4084, 0))
        self.assertEqual(new[:off + 8], buf[:off + 8])
        self.assertEqual(new[off + 24 :], buf[off + 24 :])

    def test_idempotent(self):
        new, _ = patch.patch_buffer(fake_dll())
        again, changed = patch.patch_buffer(new)
        self.assertFalse(changed)
        self.assertEqual(again, new)

    def test_missing_signature(self):
        with self.assertRaises(patch.PatchError):
            patch.patch_buffer(b"MZ" + b"\x00" * 100)

    def test_file_roundtrip(self):
        with tempfile.TemporaryDirectory() as d:
            pfx = Path(d)
            f = pfx / patch.RELATIVE_TARGETS[0]
            f.parent.mkdir(parents=True)
            orig = fake_dll()
            f.write_bytes(orig)
            res = patch.patch_prefix(pfx)
            self.assertEqual([r.status for r in res], ["patched", "missing"])
            self.assertTrue(f.with_name("mscorlib.dll.wandlinux-bak").exists())
            self.assertEqual(patch.patch_file(f).status, "already-ok")
            # backup not overwritten
            self.assertEqual(f.with_name("mscorlib.dll.wandlinux-bak").read_bytes(), orig)
            patch.unpatch_prefix(pfx)
            self.assertEqual(f.read_bytes(), orig)

    def test_dry_run_changes_nothing(self):
        with tempfile.TemporaryDirectory() as d:
            f = Path(d) / "mscorlib.dll"
            f.write_bytes(fake_dll())
            before = f.read_bytes()
            self.assertEqual(patch.patch_file(f, dry_run=True).status, "patched")
            self.assertEqual(f.read_bytes(), before)

    def test_signature_fallback_plausible(self):
        # dwStrucVersion differs, but the version fields look like a real file.
        buf = (
            b"MZ"
            + b"\x00" * 16
            + patch.SIGNATURE
            + b"\x02\x00\x00\x00"
            + struct.pack("<IIII", 0x00040000, 1, 0x00040000, 1)
            + b"\xAA" * 64
        )
        self.assertEqual(patch.read_version(buf), (4, 0, 0, 1))

    def test_signature_fallback_implausible(self):
        # dwStrucVersion differs and the version fields are zero: reject it.
        buf = (
            b"MZ"
            + patch.SIGNATURE
            + b"\x02\x00\x00\x00"
            + b"\x00" * 16
            + b"\xAA" * 64
        )
        with self.assertRaises(patch.PatchError):
            patch.patch_buffer(buf)

    def test_unpatch_uses_legacy_backup(self):
        with tempfile.TemporaryDirectory() as d:
            f = Path(d) / "mscorlib.dll"
            orig = fake_dll()
            f.write_bytes(b"patched")
            f.with_name(f.name + ".penguin-bak").write_bytes(orig)
            res = patch.unpatch_file(f)
            self.assertEqual(res.status, "restored")
            self.assertIn("penguin-bak", res.message)
            self.assertEqual(f.read_bytes(), orig)


if __name__ == "__main__":
    unittest.main()
