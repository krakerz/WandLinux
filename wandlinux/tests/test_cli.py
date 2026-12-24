import contextlib
import io
import os
import struct
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from wandlinux import cli, launch, patch


def fake_dll(ms: int = 0x00040000, ls: int = 1) -> bytes:
    """A minimal file carrying a VS_FIXEDFILEINFO block (4.0.0.1 by default)."""
    return (
        b"MZ"
        + b"\x00" * 300
        + patch.SIGNATURE
        + b"\x00\x00\x01\x00"
        + struct.pack("<IIII", ms, ls, ms, ls)
        + b"\xAA" * 300
    )


def make_prefix(root: Path, appid: int = 42, dll: bool = True):
    cd = root / "steamapps/compatdata" / str(appid)
    pfx = cd / "pfx"
    for rel in patch.RELATIVE_TARGETS:
        p = pfx / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        if dll:
            p.write_bytes(fake_dll())
    (cd / "version").write_text("x")
    return cd, pfx


def run_cli(argv: list[str]) -> tuple[int, str, str]:
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        rc = cli.main(argv)
    return rc, out.getvalue(), err.getvalue()


class CliTests(unittest.TestCase):
    def test_version(self):
        with self.assertRaises(SystemExit) as cm:
            with contextlib.redirect_stdout(io.StringIO()):
                cli.main(["--version"])
        self.assertEqual(cm.exception.code, 0)

    def test_usage_error(self):
        with self.assertRaises(SystemExit) as cm:
            with contextlib.redirect_stderr(io.StringIO()):
                cli.main([])
        self.assertEqual(cm.exception.code, 2)

    def test_patch_then_unpatch(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            _cd, pfx = make_prefix(root)
            args = ["--appid", "42", "--steam-root", str(root)]
            rc, out, _ = run_cli(["patch", *args])
            self.assertEqual(rc, 0)
            self.assertIn("[patched]", out)
            for rel in patch.RELATIVE_TARGETS:
                p = pfx / rel
                self.assertEqual(patch.read_version(p.read_bytes()), (4, 8, 4084, 0))
                self.assertTrue(p.with_name(p.name + ".wandlinux-bak").is_file())
            rc, out, _ = run_cli(["unpatch", *args])
            self.assertEqual(rc, 0)
            self.assertIn("[restored]", out)
            for rel in patch.RELATIVE_TARGETS:
                p = pfx / rel
                self.assertEqual(patch.read_version(p.read_bytes()), (4, 0, 0, 1))

    def test_patch_missing_prefix(self):
        with tempfile.TemporaryDirectory() as d:
            rc, _out, err = run_cli(
                ["patch", "--appid", "99", "--steam-root", d]
            )
            self.assertEqual(rc, 1)
            self.assertIn("no prefix", err)

    def test_attach_dry_run_changes_nothing(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            _cd, pfx = make_prefix(root)
            rc, out, _ = run_cli(
                [
                    "--dry-run",
                    "attach",
                    "--appid",
                    "42",
                    "--steam-root",
                    str(root),
                    "--no-shared-login",
                ]
            )
            self.assertEqual(rc, 0)
            self.assertIn("[dry-run] not launching", out)
            for rel in patch.RELATIVE_TARGETS:
                p = pfx / rel
                self.assertEqual(patch.read_version(p.read_bytes()), (4, 0, 0, 1))

    def test_attach_subcommand_dry_run_and_shared_login(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            make_prefix(root)
            rc, out, _ = run_cli(
                [
                    "attach",
                    "--dry-run",
                    "--appid",
                    "42",
                    "--steam-root",
                    str(root),
                ]
            )
            self.assertEqual(rc, 0)
            self.assertIn("shared login: [dry-run]", out)

    def test_attach_dry_run_prints_flatpak_command_when_selected(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            make_prefix(root)
            with mock.patch(
                "wandlinux.launch.find_protontricks_launch",
                return_value=[
                    "flatpak",
                    "run",
                    "--command=protontricks-launch",
                    "com.github.Matoking.protontricks",
                ],
            ):
                rc, out, _ = run_cli(
                    [
                        "attach",
                        "--dry-run",
                        "--appid",
                        "42",
                        "--steam-root",
                        str(root),
                        "--no-shared-login",
                    ]
                )
            self.assertEqual(rc, 0)
            self.assertIn("[4/4] launch: flatpak run --command=protontricks-launch ", out)
            self.assertIn(" com.github.Matoking.protontricks --appid 42 ", out)

    def test_attach_launch_error(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            make_prefix(root)
            with mock.patch(
                "wandlinux.launch.launch_wemod",
                side_effect=launch.LaunchError("boom"),
            ):
                rc, _out, err = run_cli(
                    [
                        "attach",
                        "--appid",
                        "42",
                        "--steam-root",
                        str(root),
                        "--no-shared-login",
                    ]
                )
            self.assertEqual(rc, 1)
            self.assertIn("boom", err)

    def _umu_prefix(self, root: Path) -> Path:
        pfx = root / "game"
        (pfx / "drive_c").mkdir(parents=True)
        for rel in patch.RELATIVE_TARGETS:
            p = pfx / rel
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_bytes(fake_dll())
        return pfx

    def _attach_umu(self, argv: list[str]):
        exe = Path("/nonexistent/WeMod.exe")
        with mock.patch.object(cli, "_wemod_exe", return_value=exe):
            return run_cli(["attach", "--dry-run", "--no-shared-login", *argv])

    def test_attach_needs_appid_or_prefix(self):
        rc, _out, err = run_cli(["attach", "--dry-run"])
        self.assertEqual(rc, 2)
        self.assertIn("--prefix", err)

    def test_attach_auto_no_running_errors(self):
        with mock.patch("wandlinux.targets.running_targets", return_value=[]):
            rc, _out, err = run_cli(["attach", "--auto", "--dry-run"])
        self.assertEqual(rc, 2)
        self.assertIn("no running", err)

    def test_attach_wait_waits_for_process(self):
        with tempfile.TemporaryDirectory() as d:
            pfx = self._umu_prefix(Path(d))
            proton = Path(d) / "proton"
            proton.mkdir()
            fake_proc = mock.Mock()
            with mock.patch.object(cli, "_wemod_exe", return_value=Path("/nonexistent/WeMod.exe")), \
                 mock.patch.object(cli.launch, "launch_wemod_umu", return_value=fake_proc), \
                 mock.patch.object(cli.watch, "spawn_watcher", return_value=True):
                rc, _out, _err = run_cli(
                    ["attach", "--no-shared-login", "--prefix", str(pfx), "--proton", str(proton), "--wait"]
                )
            self.assertEqual(rc, 0)
            fake_proc.wait.assert_called_once()

    def test_attach_prefix_with_proton_dry_run(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            pfx = self._umu_prefix(root)
            proton = root / "proton"
            proton.mkdir()
            rc, out, _ = self._attach_umu(
                ["--prefix", str(pfx), "--proton", str(proton)]
            )
            self.assertEqual(rc, 0)
            self.assertIn("umu-run", out)
            self.assertIn("PROTONPATH", out)
            self.assertIn(str(proton), out)
            self.assertIn("[dry-run] not launching", out)

    def test_attach_prefix_without_proton_errors(self):
        with tempfile.TemporaryDirectory() as d:
            pfx = self._umu_prefix(Path(d))
            rc, _out, err = self._attach_umu(["--prefix", str(pfx)])
            self.assertEqual(rc, 2)
            self.assertIn("--proton", err)

    def test_attach_prefix_autodetects_proton(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            pfx = self._umu_prefix(root)
            proton = root / "GE-Proton"
            proton.mkdir()
            (pfx / "config_info").write_text(
                f"1234\n{proton}/files/share/fonts/\n"
            )
            rc, out, _ = self._attach_umu(["--prefix", str(pfx)])
            self.assertEqual(rc, 0)
            self.assertIn(f"PROTONPATH={proton}", out)

    def test_shared_dir_resolves_bare_build_name_in_data_home(self):
        with tempfile.TemporaryDirectory() as d:
            data_home = Path(d) / "wandlinux"
            build = data_home / "wemod-11.6.0"
            build.mkdir(parents=True)
            with mock.patch.object(cli.extract, "data_home", return_value=data_home):
                self.assertEqual(cli._shared_dir("wemod-11.6.0"), build)

    def test_setup_from_dir(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            src = root / "src"
            (src / "resources").mkdir(parents=True)
            (src / "WeMod.exe").write_bytes(b"MZ")
            (src / "resources/app.asar").write_bytes(b"asar")
            dest = root / "shared"
            rc, out, _ = run_cli(
                ["setup", "--from-dir", str(src), "--dir", str(dest)]
            )
            self.assertEqual(rc, 0)
            self.assertIn("copied", out)
            self.assertTrue((dest / "WeMod.exe").is_file())

    def test_setup_dry_run(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            src = root / "src"
            (src / "resources").mkdir(parents=True)
            (src / "WeMod.exe").write_bytes(b"MZ")
            (src / "resources/app.asar").write_bytes(b"asar")
            dest = root / "shared"
            rc, out, _ = run_cli(
                ["--dry-run", "setup", "--from-dir", str(src), "--dir", str(dest)]
            )
            self.assertEqual(rc, 0)
            self.assertIn("[dry-run]", out)
            self.assertFalse(dest.exists())

    def test_setup_missing_installer(self):
        with tempfile.TemporaryDirectory() as d:
            rc, _out, err = run_cli(
                ["setup", "--installer", str(Path(d) / "nope.exe")]
            )
            self.assertEqual(rc, 1)
            self.assertIn("installer not found", err)

    def test_steam_without_command(self):
        rc, _out, err = run_cli(["steam"])
        self.assertEqual(rc, 2)
        self.assertIn("no game command", err)

    def test_steam_env_missing(self):
        with mock.patch.dict(os.environ, {}, clear=True):
            rc, out, err = run_cli(["--dry-run", "steam", "--", "game"])
        self.assertEqual(rc, 0)
        self.assertIn("starting game anyway", err)
        self.assertIn("would exec: game", out)

    def test_steam_dry_run_ok(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            cd, _pfx = make_prefix(root)
            with mock.patch.dict(
                os.environ, {"STEAM_COMPAT_DATA_PATH": str(cd)}
            ):
                rc, out, _ = run_cli(
                    ["--dry-run", "steam", "--", "game.exe", "--flag"]
                )
            self.assertEqual(rc, 0)
            self.assertIn("would exec: game.exe --flag", out)

    def test_steam_strict_aborts_on_setup_failure(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            cd, _pfx = make_prefix(root, dll=False)
            env = {"STEAM_COMPAT_DATA_PATH": str(cd)}
            with mock.patch.dict(os.environ, env):
                rc, _out, err = run_cli(
                    ["--dry-run", "steam", "--strict", "--", "game"]
                )
            self.assertEqual(rc, 1)
            self.assertIn("--strict", err)
            with mock.patch.dict(os.environ, env):
                rc, _out, err = run_cli(["--dry-run", "steam", "--", "game"])
            self.assertEqual(rc, 0)
            self.assertIn("starting game anyway", err)

    def test_bin_wrapper_version(self):
        script = Path(__file__).resolve().parents[2] / "bin/wandlinux"
        proc = subprocess.run(
            ["sh", str(script), "--version"], capture_output=True, text=True
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("wandlinux", proc.stdout)

    def test_attach_say_collector(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            pfx = self._umu_prefix(root)
            proton = root / "proton"
            proton.mkdir()
            collector = []
            out, err = io.StringIO(), io.StringIO()
            with mock.patch.object(cli, "_wemod_exe", return_value=Path("/x/WeMod.exe")):
                with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                    rc = cli.main(
                        ["attach", "--dry-run", "--no-shared-login", "--prefix", str(pfx),
                         "--proton", str(proton)],
                        say=lambda m, error=False: collector.append((m, error)),
                    )
            self.assertEqual(rc, 0)
            self.assertTrue(any("[1/4]" in m for m, _ in collector))
            self.assertEqual(out.getvalue(), "")
            self.assertEqual(err.getvalue(), "")

    def test_patch_prefix_without_appid(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            pfx = self._umu_prefix(root)
            rc, out, err = run_cli(["patch", "--dry-run", "--prefix", str(pfx)])
            self.assertEqual(rc, 0, err)
            rc, out, err = run_cli(["patch"])
            self.assertEqual(rc, 2)
            self.assertIn("--prefix", err)

    def test_gui_needs_tkinter(self):
        with mock.patch.dict(sys.modules, {"tkinter": None}):
            rc, out, err = run_cli(["gui"])
        self.assertEqual(rc, 1)
        self.assertIn("tkinter", err)

    def test_stop_dry_run_and_extract_error_without_dir(self):
        fake_res = {"watchers": [10], "apps": [20], "wrappers": []}
        with mock.patch.object(
            cli, "_wemod_exe", side_effect=cli.extract.ExtractError("not set up")
        ), mock.patch.object(
            cli.watch, "stop_existing", return_value=fake_res
        ) as stop_mock:
            rc, out, err = run_cli(["stop", "--dry-run"])
        self.assertEqual(rc, 0, err)
        stop_mock.assert_called_once_with(None, dry_run=True)
        self.assertIn("would stop 2 process(es) (1 watcher(s), 1 wemod)", out)

    def test_stop_with_explicit_dir_propagates_extract_error(self):
        with mock.patch.object(
            cli, "_wemod_exe", side_effect=cli.extract.ExtractError("bad dir")
        ):
            rc, _out, err = run_cli(["stop", "--dir", "/nonexistent"])
        self.assertEqual(rc, 1)
        self.assertIn("bad dir", err)

    def test_prepare_calls_stop_existing_for_attach_and_steam(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            cd, pfx = make_prefix(root)
            fake_exe = Path("/opt/wandlinux/wemod-11/WeMod.exe")
            with mock.patch.object(cli, "_wemod_exe", return_value=fake_exe), \
                 mock.patch.object(
                     cli.watch,
                     "stop_existing",
                     return_value={"watchers": [], "apps": [200], "wrappers": []},
                 ) as stop_mock:
                rc_attach, out_attach, err_attach = run_cli(
                    ["--dry-run", "attach", "--no-shared-login", "--prefix", str(pfx),
                     "--proton", str(root)]
                )
            self.assertEqual(rc_attach, 0, err_attach)
            stop_mock.assert_called_once_with(fake_exe, dry_run=True)
            self.assertIn("[dry-run] cleanup: would stop 1 process(es) (1 wemod)", out_attach)

            with mock.patch.object(cli, "_wemod_exe", return_value=fake_exe), \
                 mock.patch.dict(os.environ, {"STEAM_COMPAT_DATA_PATH": str(cd)}), \
                 mock.patch.object(
                     cli.watch,
                     "stop_existing",
                     return_value={"watchers": [101], "apps": [], "wrappers": []},
                 ) as stop_mock:
                rc_steam, out_steam, err_steam = run_cli(
                    ["--dry-run", "steam", "--no-shared-login", "--", "game"]
                )
            self.assertEqual(rc_steam, 0, err_steam)
            stop_mock.assert_called_once_with(fake_exe, dry_run=True)
            self.assertIn("[dry-run] cleanup: would stop 1 process(es) (1 watcher(s))", out_steam)

    def test_diag_writes_bundle_and_prints_path(self):
        with tempfile.TemporaryDirectory() as d:
            out_file = Path(d) / "diag.tar.gz"
            with mock.patch.object(cli.diag, "build_bundle", return_value=out_file) as build_mock:
                rc, out, err = run_cli(["diag", "--out", str(out_file), "--appid", "42"])
            self.assertEqual(rc, 0, err)
            build_mock.assert_called_once_with(str(out_file), appid="42")
            self.assertEqual(out.strip(), f"debug bundle saved: {out_file}")


if __name__ == "__main__":
    unittest.main()
