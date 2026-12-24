import hashlib
import importlib.util
import io
import json
import tarfile
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest import mock

PLUGIN_DIR = Path(__file__).resolve().parent.parent
SPEC = importlib.util.spec_from_file_location("wandlinux_updater_test", PLUGIN_DIR / "updater.py")
assert SPEC and SPEC.loader
updater = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(updater)


def _make_decky_zip(
    extra: dict[str, bytes] | None = None,
    omit: set[str] | None = None,
    root: str = "WandLinux",
    symlink: str | None = None,
) -> bytes:
    files: dict[str, bytes] = {
        "main.py": b"# main\n",
        "plugin.json": b'{"name":"WandLinux"}\n',
        "package.json": b'{"version":"1.2.0"}\n',
        "dist/index.js": b"// js\n",
        "updater.py": b"# updater\n",
    }
    if omit:
        for k in omit:
            files.pop(k, None)
    if extra:
        files.update(extra)
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for rel, content in files.items():
            name = f"{root}/{rel}" if root else rel
            zf.writestr(name, content)
        if symlink:
            zi = zipfile.ZipInfo(symlink)
            zi.external_attr = (0o120777 << 16)
            zf.writestr(zi, b"/etc/passwd")
    return buf.getvalue()


def _make_wandlinux_tar(
    root: str = "wandlinux-v1.2.0",
    omit: set[str] | None = None,
    extra_members: list[tuple[tarfile.TarInfo, bytes]] | None = None,
) -> bytes:
    files: dict[str, bytes] = {
        "install.sh": b"#!/bin/sh\nexit 0\n",
        "bin/wandlinux": b"#!/bin/sh\necho wandlinux\n",
        "wandlinux/__init__.py": b'__version__ = "1.2.0"\n',
    }
    if omit:
        for k in omit:
            files.pop(k, None)
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tf:
        for rel, content in files.items():
            info = tarfile.TarInfo(name=f"{root}/{rel}")
            info.size = len(content)
            info.mode = 0o644
            tf.addfile(info, io.BytesIO(content))
        if extra_members:
            for info, content in extra_members:
                if info.isreg():
                    info.size = len(content)
                    tf.addfile(info, io.BytesIO(content))
                else:
                    tf.addfile(info)
    return buf.getvalue()


class UpdaterTests(unittest.TestCase):
    def test_parse_version(self):
        self.assertEqual(updater.parse_version("1.2.3"), (1, 2, 3))
        self.assertEqual(updater.parse_version("v1.2.3-rc1+build"), (1, 2, 3))
        self.assertEqual(updater.parse_version(" V2.0 "), (2, 0))
        with self.assertRaises(ValueError):
            updater.parse_version("abc")
        with self.assertRaises(ValueError):
            updater.parse_version("")

    def test_allowed_download_url(self):
        with mock.patch.dict("os.environ", {"WANDLINUX_UPDATE_URL": ""}, clear=False):
            self.assertTrue(
                updater.allowed_download_url(
                    f"{updater.DOWNLOAD_PREFIX}v1.0.0/wandlinux-decky-v1.0.0.zip"
                )
            )
            self.assertFalse(updater.allowed_download_url("https://evil.example.com/a.zip"))
            self.assertFalse(updater.allowed_download_url("http://127.0.0.1:8080/a.zip"))
        with mock.patch.dict("os.environ", {"WANDLINUX_UPDATE_URL": "http://127.0.0.1:9999/rel"}):
            self.assertTrue(updater.allowed_download_url("http://127.0.0.1:9999/a.zip"))
            self.assertTrue(updater.allowed_download_url("http://localhost:9999/a.zip"))
            self.assertTrue(updater.allowed_download_url("https://example.com/a.zip"))
            self.assertFalse(updater.allowed_download_url("ftp://example.com/a.zip"))

    def test_check_both_available(self):
        decky_url = f"{updater.DOWNLOAD_PREFIX}v1.2.0/wandlinux-decky-v1.2.0.zip"
        wand_url = f"{updater.DOWNLOAD_PREFIX}v1.2.0/wandlinux-v1.2.0.tar.gz"
        payload = {
            "tag_name": "v1.2.0",
            "html_url": "https://github.com/krakerz/WandLinux/releases/tag/v1.2.0",
            "body": "Notes here",
            "assets": [
                {"name": "wandlinux-decky-v1.2.0.zip", "browser_download_url": decky_url, "digest": "sha256:abc"},
                {"name": "wandlinux-v1.2.0.tar.gz", "browser_download_url": wand_url, "digest": "sha256:def"},
            ],
        }
        with mock.patch.object(updater, "download", return_value=json.dumps(payload).encode()):
            res = updater.check("1.1.0", "1.0.0")
        self.assertEqual(res["latest"], "1.2.0")
        self.assertTrue(res["decky_available"])
        self.assertEqual(res["decky_download_url"], decky_url)
        self.assertEqual(res["decky_digest"], "sha256:abc")
        self.assertTrue(res["wandlinux_available"])
        self.assertEqual(res["wandlinux_download_url"], wand_url)
        self.assertEqual(res["wandlinux_digest"], "sha256:def")
        self.assertEqual(res["release_notes"], "Notes here")

    def test_check_wandlinux_missing_triggers_available(self):
        wand_url = f"{updater.DOWNLOAD_PREFIX}v1.2.0/wandlinux-v1.2.0.tar.gz"
        payload = {
            "tag_name": "v1.2.0",
            "assets": [
                {"name": "wandlinux-v1.2.0.tar.gz", "browser_download_url": wand_url},
            ],
        }
        with mock.patch.object(updater, "download", return_value=json.dumps(payload).encode()):
            res = updater.check("1.2.0", None)
        self.assertFalse(res["decky_available"])
        self.assertTrue(res["wandlinux_available"])

    def test_check_missing_tag_raises(self):
        with mock.patch.object(updater, "download", return_value=b"{}"):
            with self.assertRaises(updater.UpdateError):
                updater.check("1.0.0", "1.0.0")

    def test_local_changelog_skips_unreleased(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d)
            (p / "CHANGELOG.md").write_text(
                "## [Unreleased]\n- WIP\n\n## [1.2.0]\n- Added updater\n\n## [1.1.0]\n- Old\n"
            )
            ver, body = updater.local_changelog(p)
        self.assertEqual(ver, "1.2.0")
        self.assertEqual(body, "- Added updater")

    def test_install_decky_swaps_atomically_and_verifies_digest(self):
        zip_data = _make_decky_zip(extra={"main.py": b"# v1.2.0\n"})
        digest = "sha256:" + hashlib.sha256(zip_data).hexdigest()
        dl_url = f"{updater.DOWNLOAD_PREFIX}v1.2.0/wandlinux-decky-v1.2.0.zip"
        with tempfile.TemporaryDirectory() as d:
            plugin_dir = Path(d) / "WandLinux"
            plugin_dir.mkdir()
            (plugin_dir / "main.py").write_text("# old\n")
            with mock.patch.object(updater, "download", return_value=zip_data):
                updater.install_decky(dl_url, plugin_dir, digest=digest)
            self.assertEqual((plugin_dir / "main.py").read_text(), "# v1.2.0\n")
            self.assertTrue((Path(d) / ".WandLinux.prev" / "main.py").is_file())
            self.assertFalse((Path(d) / ".WandLinux.update-stage").exists())

            updater.clean_up_previous(plugin_dir)
            self.assertFalse((Path(d) / ".WandLinux.prev").exists())

    def test_install_decky_rejects_bad_digest_and_unsafe_zip(self):
        dl_url = f"{updater.DOWNLOAD_PREFIX}v1.2.0/wandlinux-decky-v1.2.0.zip"
        with tempfile.TemporaryDirectory() as d:
            plugin_dir = Path(d) / "WandLinux"
            plugin_dir.mkdir()
            (plugin_dir / "main.py").write_text("# old\n")

            good = _make_decky_zip()
            with mock.patch.object(updater, "download", return_value=good):
                with self.assertRaises(updater.UpdateError):
                    updater.install_decky(dl_url, plugin_dir, digest="sha256:0000")

            missing = _make_decky_zip(omit={"updater.py"})
            with mock.patch.object(updater, "download", return_value=missing):
                with self.assertRaises(updater.UpdateError):
                    updater.install_decky(dl_url, plugin_dir)

            sym = _make_decky_zip(symlink="WandLinux/link")
            with mock.patch.object(updater, "download", return_value=sym):
                with self.assertRaises(updater.UpdateError):
                    updater.install_decky(dl_url, plugin_dir)

            trav = _make_decky_zip(extra={"../evil": b"x"})
            with mock.patch.object(updater, "download", return_value=trav):
                with self.assertRaises(updater.UpdateError):
                    updater.install_decky(dl_url, plugin_dir)

            self.assertEqual((plugin_dir / "main.py").read_text(), "# old\n")

    def test_install_wandlinux_extracts_chmods_runs_and_cleans(self):
        tar_data = _make_wandlinux_tar()
        digest = "sha256:" + hashlib.sha256(tar_data).hexdigest()
        dl_url = f"{updater.DOWNLOAD_PREFIX}v1.2.0/wandlinux-v1.2.0.tar.gz"
        seen: dict[str, object] = {}

        def fake_run(script: Path) -> tuple[bool, str]:
            seen["exists"] = script.is_file()
            seen["exec"] = bool(script.stat().st_mode & 0o111)
            seen["bin_exec"] = bool((script.parent / "bin/wandlinux").stat().st_mode & 0o111)
            return True, ""

        with tempfile.TemporaryDirectory() as d:
            home = Path(d)
            with mock.patch.object(updater, "download", return_value=tar_data):
                updater.install_wandlinux(dl_url, home, fake_run, digest=digest)
            self.assertEqual(seen, {"exists": True, "exec": True, "bin_exec": True})
            self.assertFalse((home / ".local/state/wandlinux/update-stage").exists())

    def test_install_wandlinux_rejects_symlink_and_bad_root(self):
        dl_url = f"{updater.DOWNLOAD_PREFIX}v1.2.0/wandlinux-v1.2.0.tar.gz"
        sym = tarfile.TarInfo(name="wandlinux-v1.2.0/evil-link")
        sym.type = tarfile.SYMTYPE
        sym.linkname = "/etc/passwd"
        bad_tar = _make_wandlinux_tar(extra_members=[(sym, b"")])
        bad_root = _make_wandlinux_tar(root="other-root")
        with tempfile.TemporaryDirectory() as d:
            home = Path(d)
            for payload in (bad_tar, bad_root):
                with mock.patch.object(updater, "download", return_value=payload):
                    with self.assertRaises(updater.UpdateError):
                        updater.install_wandlinux(dl_url, home, lambda _p: (True, ""))
                self.assertFalse((home / ".local/state/wandlinux/update-stage").exists())

    def test_install_wandlinux_propagates_install_failure(self):
        tar_data = _make_wandlinux_tar()
        dl_url = f"{updater.DOWNLOAD_PREFIX}v1.2.0/wandlinux-v1.2.0.tar.gz"
        with tempfile.TemporaryDirectory() as d:
            home = Path(d)
            with mock.patch.object(updater, "download", return_value=tar_data):
                with self.assertRaisesRegex(updater.UpdateError, "boom"):
                    updater.install_wandlinux(dl_url, home, lambda _p: (False, "boom"))
            self.assertFalse((home / ".local/state/wandlinux/update-stage").exists())

    def test_restart_decky_spawns_detached(self):
        with mock.patch.object(updater.subprocess, "Popen") as popen_mock:
            updater.restart_decky()
        popen_mock.assert_called_once()
        args, kwargs = popen_mock.call_args
        self.assertEqual(args[0], ["sh", "-c", "sleep 0.5 && systemctl restart plugin_loader"])
        self.assertTrue(kwargs["start_new_session"])

    def test_install_decky_permission_error_message(self):
        zip_data = _make_decky_zip()
        dl_url = f"{updater.DOWNLOAD_PREFIX}v1.2.0/wandlinux-decky-v1.2.0.zip"
        with tempfile.TemporaryDirectory() as d:
            plugin_dir = Path(d) / "WandLinux"
            plugin_dir.mkdir()
            with mock.patch.object(updater, "download", return_value=zip_data), \
                 mock.patch.object(Path, "mkdir", side_effect=PermissionError("denied")):
                with self.assertRaisesRegex(updater.UpdateError, "Reinstall WandLinux once"):
                    updater.install_decky(dl_url, plugin_dir)
