import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from wandlinux import launch


class LaunchTests(unittest.TestCase):
    def test_build_command(self):
        cmd = launch.build_command(42, Path("/w/WeMod.exe"), ["--foo"])
        self.assertEqual(
            cmd,
            [
                "protontricks-launch",
                "--appid",
                "42",
                "/w/WeMod.exe",
                "--foo",
                "--no-sandbox",
            ],
        )

    def test_build_command_no_duplicate_default(self):
        cmd = launch.build_command(42, Path("/w/WeMod.exe"), ["--no-sandbox", "--disable-gpu"])
        self.assertEqual(cmd.count("--no-sandbox"), 1)
        self.assertIn("--disable-gpu", cmd)

    def test_missing_protontricks(self):
        with mock.patch("wandlinux.launch.shutil.which", return_value=None):
            with self.assertRaises(launch.LaunchError):
                launch.launch_wemod(1, Path("/nope/WeMod.exe"))

    def test_missing_exe(self):
        with tempfile.TemporaryDirectory() as d:
            with mock.patch(
                "wandlinux.launch.shutil.which", return_value="/usr/bin/protontricks-launch"
            ):
                with self.assertRaises(launch.LaunchError):
                    launch.launch_wemod(1, Path(d) / "WeMod.exe")

    def test_launch_ok(self):
        with tempfile.TemporaryDirectory() as d:
            exe = Path(d) / "WeMod.exe"
            exe.write_bytes(b"MZ")
            proc = mock.Mock()
            proc.returncode = 0
            proc.wait.return_value = 0
            with mock.patch(
                "wandlinux.launch.shutil.which", return_value="/usr/bin/protontricks-launch"
            ), mock.patch("wandlinux.launch.subprocess.Popen", return_value=proc) as popen:
                got = launch.launch_wemod(42, exe, ["--foo"])
            self.assertIs(got, proc)
            popen.assert_called_once_with(
                [
                    "protontricks-launch",
                    "--appid",
                    "42",
                    str(exe),
                    "--foo",
                    "--no-sandbox",
                ],
                start_new_session=True,
                env=mock.ANY,
            )
            proc.wait.assert_called_once_with(timeout=launch.DEFAULT_GRACE_SECONDS)

    def test_clean_env_strips_steam_runtime(self):
        env = {
            "LD_LIBRARY_PATH": "/steam-runtime/lib",
            "LD_PRELOAD": "gameoverlayrenderer.so",
            "WINEDLLPATH": "/opt/wine/lib/wine",
            "STEAM_RUNTIME": "/x/steam-runtime",
            "PATH": "/x/steam-runtime/amd64/bin:/usr/bin:/bin",
            "STEAM_COMPAT_DATA_PATH": "/c/42",
            "PROTON_NO_ESYNC": "1",
        }
        out = launch.clean_env(env)
        for k in ("LD_LIBRARY_PATH", "LD_PRELOAD", "WINEDLLPATH", "STEAM_RUNTIME"):
            self.assertNotIn(k, out)
        self.assertEqual(out["PATH"], "/usr/bin:/bin")
        self.assertEqual(out["STEAM_COMPAT_DATA_PATH"], "/c/42")
        self.assertEqual(out["PROTON_NO_ESYNC"], "1")

    def test_immediate_failure_raises(self):
        with tempfile.TemporaryDirectory() as d:
            exe = Path(d) / "WeMod.exe"
            exe.write_bytes(b"MZ")
            proc = mock.Mock()
            proc.returncode = 7
            proc.wait.return_value = 7
            with mock.patch(
                "wandlinux.launch.shutil.which", return_value="/usr/bin/protontricks-launch"
            ), mock.patch("wandlinux.launch.subprocess.Popen", return_value=proc):
                with self.assertRaises(launch.LaunchError) as cm:
                    launch.launch_wemod(42, exe)
            self.assertIn("code 7", str(cm.exception))

    def test_still_running_after_grace(self):
        with tempfile.TemporaryDirectory() as d:
            exe = Path(d) / "WeMod.exe"
            exe.write_bytes(b"MZ")
            proc = mock.Mock()
            proc.returncode = None
            proc.wait.side_effect = subprocess.TimeoutExpired(
                cmd="protontricks-launch", timeout=launch.DEFAULT_GRACE_SECONDS
            )
            with mock.patch(
                "wandlinux.launch.shutil.which", return_value="/usr/bin/protontricks-launch"
            ), mock.patch("wandlinux.launch.subprocess.Popen", return_value=proc):
                self.assertIs(launch.launch_wemod(42, exe), proc)

    def test_zero_grace_skips_wait(self):
        with tempfile.TemporaryDirectory() as d:
            exe = Path(d) / "WeMod.exe"
            exe.write_bytes(b"MZ")
            proc = mock.Mock()
            with mock.patch(
                "wandlinux.launch.shutil.which", return_value="/usr/bin/protontricks-launch"
            ), mock.patch("wandlinux.launch.subprocess.Popen", return_value=proc):
                launch.launch_wemod(42, exe, grace_seconds=0)
            proc.wait.assert_not_called()

    def test_popen_oserror(self):
        with tempfile.TemporaryDirectory() as d:
            exe = Path(d) / "WeMod.exe"
            exe.write_bytes(b"MZ")
            with mock.patch(
                "wandlinux.launch.shutil.which", return_value="/usr/bin/protontricks-launch"
            ), mock.patch(
                "wandlinux.launch.subprocess.Popen", side_effect=FileNotFoundError("boom")
            ):
                with self.assertRaises(launch.LaunchError):
                    launch.launch_wemod(42, exe)


if __name__ == "__main__":
    unittest.main()


class LaunchEnvTests(unittest.TestCase):
    def _dir(self, t, wand):
        d = Path(t)
        (d / ("Wand.exe" if wand else "WeMod.exe")).write_bytes(b"MZ")
        return d / ("Wand.exe" if wand else "WeMod.exe")

    def test_wand_gets_builtin_d3d(self):
        with tempfile.TemporaryDirectory() as t:
            env = launch.launch_env(self._dir(t, True), {"WINEDLLOVERRIDES": "winmm=n"})
            self.assertEqual(
                env["WINEDLLOVERRIDES"], "winmm=n;" + launch.WAND_DLL_OVERRIDES
            )

    def test_wemod_11_untouched(self):
        with tempfile.TemporaryDirectory() as t:
            env = launch.launch_env(self._dir(t, False), {})
            self.assertNotIn("WINEDLLOVERRIDES", env)

    def test_opt_out(self):
        with tempfile.TemporaryDirectory() as t:
            env = launch.launch_env(self._dir(t, True), {"WANDLINUX_D3D": "dxvk"})
            self.assertNotIn("WINEDLLOVERRIDES", env)


class UmuLaunchTests(unittest.TestCase):
    def test_build_umu_command(self):
        cmd = launch.build_umu_command(Path("/w/WeMod.exe"), ["--foo"])
        self.assertEqual(cmd, ["umu-run", "/w/WeMod.exe", "--foo", "--no-sandbox"])

    def test_umu_env(self):
        with tempfile.TemporaryDirectory() as t:
            exe = Path(t) / "WeMod.exe"
            exe.write_bytes(b"MZ")
            env = launch.umu_env(
                Path("/g/default"), Path("/p/Proton"), exe, "umu-1", {"LD_PRELOAD": "x", "A": "b"}
            )
            self.assertEqual(env["WINEPREFIX"], "/g/default")
            self.assertEqual(env["PROTONPATH"], "/p/Proton")
            self.assertEqual(env["GAMEID"], "umu-1")
            self.assertNotIn("LD_PRELOAD", env)
            self.assertEqual(env["A"], "b")
            self.assertEqual(env["PROTON_VERB"], "run")
            kept = launch.umu_env(Path("/g"), Path("/p"), exe, None, {"PROTON_VERB": "runinprefix"})
            self.assertEqual(kept["PROTON_VERB"], "runinprefix")

    def test_missing_umu_run(self):
        with mock.patch("wandlinux.launch.shutil.which", return_value=None):
            with self.assertRaises(launch.LaunchError):
                launch.launch_wemod_umu(Path("/g"), Path("/p"), Path("/x/WeMod.exe"))

    def test_launch_wemod_sets_proton_version(self):
        with tempfile.TemporaryDirectory() as t:
            exe = Path(t) / "WeMod.exe"
            exe.write_bytes(b"MZ")
            fake_proc = mock.Mock()
            with mock.patch("wandlinux.launch.shutil.which", return_value="/usr/bin/protontricks-launch"), \
                 mock.patch("wandlinux.launch._spawn", return_value=fake_proc) as spawn_mock:
                launch.launch_wemod(
                    1868140, exe, proton=Path("/steam/common/Proton 11.0")
                )
            env = spawn_mock.call_args.args[1]
            self.assertEqual(env["PROTON_VERSION"], "Proton 11.0")
            self.assertEqual(env["SteamAppId"], "1868140")
            self.assertEqual(env["SteamGameId"], "1868140")

    def test_launch_wemod_uses_proton_display_name_and_resolve_proton(self):
        with tempfile.TemporaryDirectory() as t:
            root = Path(t)
            exe = root / "WeMod.exe"
            exe.write_bytes(b"MZ")
            steamapps = root / "steamapps"
            proton = steamapps / "common" / "Proton - Experimental"
            proton.mkdir(parents=True)
            (steamapps / "appmanifest_1493710.acf").write_text(
                '"AppState"\n{\n  "name" "Proton Experimental"\n  "installdir" "Proton - Experimental"\n}\n'
            )
            (root / "config").mkdir()
            (root / "config/config.vdf").write_text(
                '"CompatToolMapping" { "42" { "name" "proton_experimental" } }'
            )
            fake_proc = mock.Mock()
            with mock.patch("wandlinux.launch.shutil.which", return_value="/usr/bin/protontricks-launch"), \
                 mock.patch("wandlinux.launch._spawn", return_value=fake_proc) as spawn_mock:
                launch.launch_wemod(42, exe, steam_root=root)
            env = spawn_mock.call_args.args[1]
            self.assertEqual(env["PROTON_VERSION"], "Proton Experimental")
