import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from wandlinux import launch


class LaunchTests(unittest.TestCase):
    def test_clean_env_scrubs_overlays_and_isolates_vulkan_layers(self):
        env = launch.clean_env(
            {
                "LSFGVK_CONFIG": "/tmp/conf.toml",
                "LSFG_PROCESS": "game",
                "MANGOHUD": "1",
                "MANGOHUD_CONFIG": "fps",
                "MANGOHUD_CONFIGFILE": "/tmp/mh.conf",
                "ENABLE_VKBASALT": "1",
                "VKBASALT_CONFIG_FILE": "/tmp/vkb.conf",
                "OBS_VKCAPTURE": "1",
                "ENABLE_VK_LAYER_CUSTOM_FRAMEGEN_1": "1",
                "VK_INSTANCE_LAYERS": "VK_LAYER_CUSTOM_foo",
                "VK_LOADER_LAYERS_ENABLE": "*framegen*",
                "VK_ADD_IMPLICIT_LAYER_PATH": "/tmp/layers",
                "DXVK_HUD": "full",
                "DXVK_FRAME_RATE": "40",
                "GALLIUM_HUD": "fps",
                "PROTON_ENABLE_HDR": "1",
                "LD_PRELOAD": "/tmp/overlay.so",
                "LD_AUDIT": "/tmp/audit.so",
                "PATH": "/usr/bin:/home/x/.local/share/Steam/steam-runtime/bin",
            }
        )
        for k in (
            "LSFGVK_CONFIG",
            "LSFG_PROCESS",
            "MANGOHUD",
            "MANGOHUD_CONFIG",
            "MANGOHUD_CONFIGFILE",
            "ENABLE_VKBASALT",
            "VKBASALT_CONFIG_FILE",
            "OBS_VKCAPTURE",
            "ENABLE_VK_LAYER_CUSTOM_FRAMEGEN_1",
            "VK_INSTANCE_LAYERS",
            "VK_LOADER_LAYERS_ENABLE",
            "VK_ADD_IMPLICIT_LAYER_PATH",
            "DXVK_HUD",
            "DXVK_FRAME_RATE",
            "GALLIUM_HUD",
            "PROTON_ENABLE_HDR",
            "LD_PRELOAD",
            "LD_AUDIT",
        ):
            self.assertNotIn(k, env)
        self.assertEqual(env["VK_LOADER_LAYERS_DISABLE"], "~all~")
        self.assertEqual(env["VK_LOADER_LAYERS_ALLOW"], "VK_LAYER_MESA_device_select")
        self.assertEqual(env["ENABLE_GAMESCOPE_WSI"], "0")
        self.assertEqual(env["DISABLE_LSFGVK"], "1")
        self.assertEqual(env["DISABLE_LSFG"], "1")
        self.assertEqual(env["PATH"], "/usr/bin")

    def test_clean_env_keep_layers_opt_out(self):
        env = launch.clean_env({"WANDLINUX_KEEP_LAYERS": "1"})
        self.assertNotIn("VK_LOADER_LAYERS_DISABLE", env)
        self.assertNotIn("VK_LOADER_LAYERS_ALLOW", env)
        self.assertNotIn("ENABLE_GAMESCOPE_WSI", env)

    def test_clean_env_strips_dxgi_dll_override_only(self):
        self.assertNotIn("WINEDLLOVERRIDES", launch.clean_env({"WINEDLLOVERRIDES": "dxgi=n"}))
        self.assertNotIn("WINEDLLOVERRIDES", launch.clean_env({"WINEDLLOVERRIDES": "DXGI=n"}))
        self.assertNotIn("WINEDLLOVERRIDES", launch.clean_env({"WINEDLLOVERRIDES": "dxgi=n;"}))
        self.assertEqual(
            launch.clean_env({"WINEDLLOVERRIDES": "winmm=n;dxgi=n"})["WINEDLLOVERRIDES"],
            "winmm=n",
        )
        self.assertEqual(
            launch.clean_env({"WINEDLLOVERRIDES": "d3d11,dxgi.dll=n,b;winmm=n"})[
                "WINEDLLOVERRIDES"
            ],
            "d3d11=n,b;winmm=n",
        )
        self.assertNotIn(
            "WINEDLLOVERRIDES",
            launch.clean_env({"WINEDLLOVERRIDES": "dxgi.dll"}),
        )
        self.assertEqual(
            launch.clean_env({"WINEDLLOVERRIDES": "winmm;dxgi"})["WINEDLLOVERRIDES"],
            "winmm",
        )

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

    def test_launch_env_strips_dxgi_override(self):
        with tempfile.TemporaryDirectory() as t:
            env = launch.launch_env(
                self._dir(t, False), {"WINEDLLOVERRIDES": "dxgi=n"}
            )
            self.assertNotIn("WINEDLLOVERRIDES", env)

    def test_launch_env_wand_strips_dxgi_keeps_other_overrides(self):
        with tempfile.TemporaryDirectory() as t:
            env = launch.launch_env(
                self._dir(t, True), {"WINEDLLOVERRIDES": "dxgi=n;winmm=n"}
            )
            self.assertEqual(
                env["WINEDLLOVERRIDES"], "winmm=n;" + launch.WAND_DLL_OVERRIDES
            )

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


class FlatpakLaunchTests(unittest.TestCase):
    def test_has_flatpak_protontricks_true_and_false(self):
        with mock.patch("wandlinux.launch.shutil.which", return_value="/usr/bin/flatpak"), \
             mock.patch("wandlinux.launch.subprocess.run", return_value=mock.Mock(returncode=0)) as run:
            self.assertTrue(launch.has_flatpak_protontricks())
            run.assert_called_once_with(
                ["flatpak", "info", launch.PROTONTRICKS_FLATPAK_ID],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=5,
                check=False,
            )

        with mock.patch("wandlinux.launch.shutil.which", return_value="/usr/bin/flatpak"), \
             mock.patch("wandlinux.launch.subprocess.run", return_value=mock.Mock(returncode=1)):
            self.assertFalse(launch.has_flatpak_protontricks())

    def test_has_flatpak_protontricks_no_binary_or_exception(self):
        with mock.patch("wandlinux.launch.shutil.which", return_value=None):
            self.assertFalse(launch.has_flatpak_protontricks())

        with mock.patch("wandlinux.launch.shutil.which", return_value="/usr/bin/flatpak"), \
             mock.patch("wandlinux.launch.subprocess.run", side_effect=OSError("no flatpak")):
            self.assertFalse(launch.has_flatpak_protontricks())

        with mock.patch("wandlinux.launch.shutil.which", return_value="/usr/bin/flatpak"), \
             mock.patch(
                 "wandlinux.launch.subprocess.run",
                 side_effect=subprocess.TimeoutExpired(cmd="flatpak", timeout=5),
             ):
            self.assertFalse(launch.has_flatpak_protontricks())

    def test_find_protontricks_launch_priority(self):
        with mock.patch("wandlinux.launch.shutil.which", return_value="/usr/bin/protontricks-launch"), \
             mock.patch("wandlinux.launch.has_flatpak_protontricks") as fp:
            self.assertEqual(launch.find_protontricks_launch(), ["protontricks-launch"])
            fp.assert_not_called()

        with mock.patch("wandlinux.launch.shutil.which", return_value=None), \
             mock.patch("wandlinux.launch.has_flatpak_protontricks", return_value=True):
            self.assertEqual(
                launch.find_protontricks_launch(),
                [
                    "flatpak",
                    "run",
                    "--command=protontricks-launch",
                    launch.PROTONTRICKS_FLATPAK_ID,
                ],
            )

        with mock.patch("wandlinux.launch.shutil.which", return_value=None), \
             mock.patch("wandlinux.launch.has_flatpak_protontricks", return_value=False):
            self.assertIsNone(launch.find_protontricks_launch())

        with tempfile.TemporaryDirectory() as t:
            shim = Path(t) / "protontricks-launch"
            shim.write_text(
                f'#!/bin/sh\nexec flatpak run --command=protontricks-launch {launch.PROTONTRICKS_FLATPAK_ID} "$@"\n'
            )
            with mock.patch(
                "wandlinux.launch.shutil.which",
                side_effect=lambda b: str(shim) if b == "protontricks-launch" else "/usr/bin/flatpak",
            ):
                self.assertEqual(
                    launch.find_protontricks_launch(),
                    [
                        "flatpak",
                        "run",
                        "--command=protontricks-launch",
                        launch.PROTONTRICKS_FLATPAK_ID,
                    ],
                )

    def test_flatpak_run_args_mounts_and_forwards_env(self):
        with tempfile.TemporaryDirectory() as t:
            root = Path(t)
            wandlinux_dir = root / "wandlinux"
            wemod_dir = wandlinux_dir / "wemod-11.0"
            wemod_dir.mkdir(parents=True)
            exe = wemod_dir / "WeMod.exe"
            exe.write_bytes(b"MZ")

            ext_pfx = root / "sdcard/steamapps/compatdata/42/pfx"
            ext_pfx.mkdir(parents=True)

            env = {
                "PROTON_VERSION": "Proton Experimental",
                "SteamAppId": "42",
                "SteamGameId": "42",
                "WINEDLLOVERRIDES": "d3d11=b",
                "VK_LOADER_LAYERS_DISABLE": "~all~",
                "DISPLAY": ":0",
                "WAYLAND_DISPLAY": "wayland-0",
                "UNRELATED_VAR": "ignore-me",
            }
            args = launch.flatpak_run_args(exe, env, wine_prefix=ext_pfx)
            self.assertIn(f"--filesystem={wandlinux_dir.resolve()}", args)
            self.assertIn(f"--filesystem={ext_pfx.resolve().parent}", args)
            self.assertIn("--env=PROTON_VERSION=Proton Experimental", args)
            self.assertIn("--env=SteamAppId=42", args)
            self.assertIn("--env=SteamGameId=42", args)
            self.assertIn("--env=WINEDLLOVERRIDES=d3d11=b", args)
            self.assertIn("--env=VK_LOADER_LAYERS_DISABLE=~all~", args)
            self.assertIn("--env=DISPLAY=:0", args)
            self.assertIn("--env=WAYLAND_DISPLAY=wayland-0", args)
            self.assertFalse(any("UNRELATED_VAR" in a for a in args))

    def test_flatpak_run_args_mounts_steam_root_and_dedups_prefix(self):
        with tempfile.TemporaryDirectory() as t:
            home = Path(t)
            exe_dir = home / "plain"
            exe_dir.mkdir()
            exe = exe_dir / "WeMod.exe"
            exe.write_bytes(b"MZ")

            steam_root = home / ".local/share/Steam"
            native_pfx = steam_root / "steamapps/compatdata/42/pfx"
            native_pfx.mkdir(parents=True)

            with mock.patch("wandlinux.launch.Path.home", return_value=home):
                args_native = launch.flatpak_run_args(
                    exe, {}, steam_root=steam_root, wine_prefix=native_pfx
                )

            self.assertEqual(
                args_native,
                [f"--filesystem={exe_dir.resolve()}", f"--filesystem={steam_root.resolve()}"],
            )

    def test_build_command_with_flatpak_launcher(self):
        launcher = [
            "flatpak",
            "run",
            "--command=protontricks-launch",
            launch.PROTONTRICKS_FLATPAK_ID,
        ]
        fp_args = ["--filesystem=/opt/wandlinux", "--env=SteamAppId=42"]
        cmd = launch.build_command(
            42, Path("/opt/wandlinux/wemod/WeMod.exe"), ["--foo"], launcher=launcher, flatpak_args=fp_args
        )
        self.assertEqual(
            cmd,
            [
                "flatpak",
                "run",
                "--command=protontricks-launch",
                "--filesystem=/opt/wandlinux",
                "--env=SteamAppId=42",
                launch.PROTONTRICKS_FLATPAK_ID,
                "--appid",
                "42",
                "/opt/wandlinux/wemod/WeMod.exe",
                "--foo",
                "--no-sandbox",
            ],
        )

    def test_launch_wemod_falls_back_to_flatpak(self):
        with tempfile.TemporaryDirectory() as t:
            root = Path(t)
            wemod_dir = root / "wandlinux/wemod-11"
            wemod_dir.mkdir(parents=True)
            exe = wemod_dir / "WeMod.exe"
            exe.write_bytes(b"MZ")
            ext_pfx = root / "lib/steamapps/compatdata/42/pfx"
            ext_pfx.mkdir(parents=True)
            (ext_pfx.parent / "version").write_text("9.0")

            def fake_which(name: str):
                if name == "protontricks-launch":
                    return None
                if name == "flatpak":
                    return "/usr/bin/flatpak"
                return None

            fake_proc = mock.Mock()
            with mock.patch("wandlinux.launch.shutil.which", side_effect=fake_which), \
                 mock.patch("wandlinux.launch.has_flatpak_protontricks", return_value=True), \
                 mock.patch("wandlinux.launch.prefix.find_prefix", return_value=ext_pfx), \
                 mock.patch("wandlinux.launch._spawn", return_value=fake_proc) as spawn_mock:
                got = launch.launch_wemod(42, exe, ["--foo"], proton=Path("/p/Proton 9.0"))

            self.assertIs(got, fake_proc)
            cmd = spawn_mock.call_args.args[0]
            self.assertEqual(cmd[:3], ["flatpak", "run", "--command=protontricks-launch"])
            id_idx = cmd.index(launch.PROTONTRICKS_FLATPAK_ID)
            self.assertIn(f"--filesystem={(root / 'wandlinux').resolve()}", cmd[:id_idx])
            self.assertIn(f"--filesystem={ext_pfx.resolve().parent}", cmd[:id_idx])
            self.assertIn("--env=PROTON_VERSION=Proton 9.0", cmd[:id_idx])
            self.assertIn("--env=SteamAppId=42", cmd[:id_idx])
            self.assertEqual(
                cmd[id_idx + 1 :],
                ["--appid", "42", str(exe), "--foo", "--no-sandbox"],
            )

    def test_launch_wemod_bypasses_flatpak_via_umu_run(self):
        with tempfile.TemporaryDirectory() as t:
            root = Path(t)
            wemod_dir = root / "wandlinux/wemod-11"
            wemod_dir.mkdir(parents=True)
            exe = wemod_dir / "WeMod.exe"
            exe.write_bytes(b"MZ")
            pfx = root / "lib/steamapps/compatdata/204360/pfx"
            pfx.mkdir(parents=True)
            (pfx.parent / "version").write_text("11.0-100")
            proton = root / "lib/steamapps/common/Proton 11.0"
            proton.mkdir(parents=True)

            def fake_which(name: str):
                if name == "protontricks-launch":
                    return None
                if name == "flatpak":
                    return "/usr/bin/flatpak"
                if name == "umu-run":
                    return "/usr/bin/umu-run"
                return None

            fake_proc = mock.Mock()
            with mock.patch("wandlinux.launch.shutil.which", side_effect=fake_which), \
                 mock.patch("wandlinux.launch.has_flatpak_protontricks", return_value=True), \
                 mock.patch("wandlinux.launch.prefix.find_prefix", return_value=pfx), \
                 mock.patch("wandlinux.launch._spawn", return_value=fake_proc) as spawn_mock:
                got = launch.launch_wemod(204360, exe, ["--foo"], proton=proton)

            self.assertIs(got, fake_proc)
            cmd, env, _grace = spawn_mock.call_args.args
            self.assertEqual(cmd, ["umu-run", str(exe), "--foo", "--no-sandbox"])
            self.assertEqual(env["WINEPREFIX"], str(pfx.parent))
            self.assertEqual(env["PROTONPATH"], str(proton))
            self.assertEqual(env["GAMEID"], "umu-204360")
            self.assertEqual(env["PROTON_VERB"], "run")

    def test_umu_steam_target_ignores_native_protontricks(self):
        with tempfile.TemporaryDirectory() as t:
            proton = Path(t) / "Proton 11.0"
            proton.mkdir()
            pfx = Path(t) / "compatdata/204360/pfx"
            with mock.patch("wandlinux.launch.shutil.which", return_value="/usr/bin/umu-run"):
                self.assertIsNone(
                    launch.umu_steam_target(204360, pfx, proton, ["protontricks-launch"])
                )
                self.assertEqual(
                    launch.umu_steam_target(
                        204360,
                        pfx,
                        proton,
                        ["flatpak", "run", "--command=protontricks-launch", launch.PROTONTRICKS_FLATPAK_ID],
                    ),
                    (pfx.parent, proton, "umu-204360"),
                )

    def test_build_slr_command_dedups_no_sandbox(self):
        entry = Path("/steam/SteamLinuxRuntime_4/_v2-entry-point")
        proton = Path("/steam/Proton 11.0")
        exe = Path("/opt/wandlinux/WeMod.exe")
        self.assertEqual(
            launch.build_slr_command(entry, proton, exe, ["--foo"]),
            [
                str(entry),
                "--verb=run",
                "--",
                str(proton / "proton"),
                "runinprefix",
                str(exe),
                "--foo",
                "--no-sandbox",
            ],
        )
        self.assertEqual(
            launch.build_slr_command(entry, proton, exe, ["--no-sandbox", "--bar"]),
            [
                str(entry),
                "--verb=run",
                "--",
                str(proton / "proton"),
                "runinprefix",
                str(exe),
                "--no-sandbox",
                "--bar",
            ],
        )

    def test_slr_env_scrubs_and_mirrors_sync_flags(self):
        with tempfile.TemporaryDirectory() as t:
            root = Path(t)
            wand_dir = root / "wandlinux/wand-12"
            wand_dir.mkdir(parents=True)
            exe = wand_dir / "Wand.exe"
            exe.write_bytes(b"MZ")
            proton = root / "steam/steamapps/common/Proton 11.0"
            proton.mkdir(parents=True)
            compat_dir = root / "steam/steamapps/compatdata/204360"
            pfx = compat_dir / "pfx"
            pfx.mkdir(parents=True)
            existing_xa = root / "xauth"
            existing_xa.write_text("cookie")
            missing_xa = root / "missing-xauth"
            proc_root = root / "proc"
            pdir = proc_root / "1234"
            pdir.mkdir(parents=True)
            (pdir / "cmdline").write_bytes(b"/steam/Proton/files/bin/wineserver\0-p\0")
            (pdir / "environ").write_bytes(
                f"WINEPREFIX={pfx}\0WINEFSYNC=0\0WINEESYNC=0\0".encode()
            )
            base_env = {
                "WINEPREFIX": "/old/pfx",
                "UMU_ID": "umu-204360",
                "XAUTHORITY": str(missing_xa),
                "STEAM_COMPAT_MOUNTS": "/already/mounted",
            }
            env = launch.slr_env(
                compat_dir,
                proton,
                exe,
                204360,
                root / "steam",
                env=base_env,
                proc_root=proc_root,
            )
            self.assertNotIn("WINEPREFIX", env)
            self.assertNotIn("UMU_ID", env)
            self.assertNotIn("XAUTHORITY", env)
            self.assertEqual(env["STEAM_COMPAT_DATA_PATH"], str(compat_dir))
            self.assertEqual(env["STEAM_COMPAT_CLIENT_INSTALL_PATH"], str(root / "steam"))
            self.assertEqual(env["STEAM_COMPAT_APP_ID"], "204360")
            self.assertEqual(env["SteamAppId"], "204360")
            self.assertEqual(env["SteamGameId"], "204360")
            self.assertEqual(env["WINEDLLOVERRIDES"], launch.WAND_DLL_OVERRIDES)
            self.assertEqual(env["PROTON_NO_FSYNC"], "1")
            self.assertEqual(env["PROTON_NO_ESYNC"], "1")
            self.assertNotIn("PROTON_NO_NTSYNC", env)
            mounts = env["STEAM_COMPAT_MOUNTS"].split(":")
            self.assertEqual(mounts[0], "/already/mounted")
            self.assertIn(str(wand_dir.resolve()), mounts)
            self.assertIn(str(proton.resolve()), mounts)

            # Existing XAUTHORITY is preserved
            env_keep = launch.slr_env(
                compat_dir,
                proton,
                exe,
                204360,
                root / "steam",
                env={"XAUTHORITY": str(existing_xa), "PROTON_NO_FSYNC": "0"},
                proc_root=proc_root,
            )
            self.assertEqual(env_keep["XAUTHORITY"], str(existing_xa))
            # Explicit user env wins over setdefault
            self.assertEqual(env_keep["PROTON_NO_FSYNC"], "0")

    def test_slr_env_strips_dxgi_override(self):
        with tempfile.TemporaryDirectory() as t:
            root = Path(t)
            wemod_dir = root / "wandlinux/wemod-11"
            wemod_dir.mkdir(parents=True)
            exe = wemod_dir / "WeMod.exe"
            exe.write_bytes(b"MZ")
            proton = root / "steam/steamapps/common/Proton 11.0"
            proton.mkdir(parents=True)
            compat_dir = root / "steam/steamapps/compatdata/274190"
            (compat_dir / "pfx").mkdir(parents=True)
            env = launch.slr_env(
                compat_dir,
                proton,
                exe,
                274190,
                root / "steam",
                env={"WINEDLLOVERRIDES": "dxgi=n"},
                proc_root=root / "proc",
            )
            self.assertNotIn("WINEDLLOVERRIDES", env)

    def _slr_dirs(self, root, exe_name="WeMod.exe", dll_head=b"\x0e\x1f\xba\x0e"):
        """Fake build, Proton and compatdata; ``dll_head`` follows the D3D DLLs' DOS header."""
        exe = root / "build" / exe_name
        proton = root / "Proton 11.0"
        compat_dir = root / "compatdata/204360"
        system32 = compat_dir / "pfx/drive_c/windows/system32"
        for d in (exe.parent, proton, system32):
            d.mkdir(parents=True)
        exe.write_bytes(b"MZ")
        if dll_head is not None:
            for name in ("d3d11.dll", "dxgi.dll"):
                (system32 / name).write_bytes(b"MZ".ljust(0x40, b"\0") + dll_head)
        return exe, proton, compat_dir, system32

    def _slr_overrides(self, root, dirs, env):
        exe, proton, compat_dir, _ = dirs
        return launch.slr_env(
            compat_dir, proton, exe, 204360, root, env=env, proc_root=root / "proc"
        ).get("WINEDLLOVERRIDES")

    def test_slr_env_enables_dxvk_for_wemod_11(self):
        with tempfile.TemporaryDirectory() as t:
            root = Path(t)
            dirs = self._slr_dirs(root)
            dxvk = launch.DXVK_DLL_OVERRIDES
            self.assertEqual(self._slr_overrides(root, dirs, {}), dxvk)
            # What Steam hands the watcher on Bazzite.
            self.assertEqual(self._slr_overrides(root, dirs, {"WINEDLLOVERRIDES": "dxgi=n"}), dxvk)
            self.assertEqual(
                self._slr_overrides(root, dirs, {"WINEDLLOVERRIDES": "dxgi=n;winmm=n"}),
                "winmm=n;" + dxvk,
            )
            self.assertIsNone(self._slr_overrides(root, dirs, {"WANDLINUX_D3D": "builtin"}))

    def test_slr_env_wand_12_keeps_builtin_d3d(self):
        with tempfile.TemporaryDirectory() as t:
            root = Path(t)
            dirs = self._slr_dirs(root, "Wand.exe")
            self.assertEqual(self._slr_overrides(root, dirs, {}), launch.WAND_DLL_OVERRIDES)
            self.assertEqual(
                self._slr_overrides(root, dirs, {"WANDLINUX_D3D": "dxvk"}),
                launch.DXVK_DLL_OVERRIDES,
            )

    def test_prefix_has_dxvk(self):
        for head, expected in (
            (b"\x0e\x1f\xba\x0e", True),
            (b"Wine builtin DLL\0", False),
            (b"Wine placeholder DLL\0", False),
            (None, False),
        ):
            with self.subTest(head=head), tempfile.TemporaryDirectory() as t:
                system32 = self._slr_dirs(Path(t), dll_head=head)[3]
                pfx = Path(t) / "compatdata/204360/pfx"
                self.assertEqual(launch._prefix_has_dxvk(pfx), expected)
                (system32 / "dxgi.dll").unlink(missing_ok=True)
                self.assertFalse(launch._prefix_has_dxvk(pfx))

    def test_launch_slr_disables_gpu_only_without_dxvk(self):
        for exe_name, head, extra, count in (
            ("WeMod.exe", b"\x0e\x1f\xba\x0e", [], 0),
            ("WeMod.exe", b"Wine builtin DLL\0", [], 1),
            ("WeMod.exe", b"Wine builtin DLL\0", ["--disable-gpu"], 1),
            ("Wand.exe", b"Wine builtin DLL\0", [], 0),
        ):
            with (
                self.subTest(exe=exe_name, head=head, extra=extra),
                tempfile.TemporaryDirectory() as t,
                mock.patch("wandlinux.launch._spawn") as spawn,
                mock.patch.dict("os.environ", {}, clear=True),
            ):
                root = Path(t)
                exe, proton, compat_dir, _ = self._slr_dirs(root, exe_name, head)
                launch.launch_wemod_slr(
                    root / "entry", compat_dir, proton, exe, 204360, root, extra
                )
                self.assertEqual(spawn.call_args[0][0].count("--disable-gpu"), count)

    def test_slr_steam_target_and_launch_priority(self):
        with tempfile.TemporaryDirectory() as t:
            root = Path(t)
            steam_root = root / "Steam"
            proton = steam_root / "steamapps/common/Proton 11.0"
            proton.mkdir(parents=True)
            (proton / "proton").write_text("#!/usr/bin/env python3\n")
            (proton / "toolmanifest.vdf").write_text(
                '"manifest" { "require_tool_appid" "4183110" }'
            )
            rt = steam_root / "steamapps/common/SteamLinuxRuntime_4"
            rt.mkdir(parents=True)
            entry = rt / "_v2-entry-point"
            entry.write_text("#!/bin/sh\n")
            (steam_root / "steamapps/appmanifest_4183110.acf").write_text(
                '"AppState" { "installdir" "SteamLinuxRuntime_4" }'
            )
            pfx = steam_root / "steamapps/compatdata/204360/pfx"
            pfx.mkdir(parents=True)
            (pfx.parent / "version").write_text("11.0")
            system32 = pfx / "drive_c/windows/system32"
            system32.mkdir(parents=True)
            for name in ("d3d11.dll", "dxgi.dll"):
                (system32 / name).write_bytes(b"MZ")
            exe = root / "wandlinux/wemod-11/WeMod.exe"
            exe.parent.mkdir(parents=True)
            exe.write_bytes(b"MZ")

            # Native protontricks never uses SLR
            self.assertIsNone(
                launch.slr_steam_target(
                    204360, pfx, proton, ["protontricks-launch"], steam_root=steam_root
                )
            )
            fp_launcher = [
                "flatpak",
                "run",
                "--command=protontricks-launch",
                launch.PROTONTRICKS_FLATPAK_ID,
            ]
            self.assertEqual(
                launch.slr_steam_target(
                    204360, pfx, proton, fp_launcher, steam_root=steam_root
                ),
                (entry, pfx.parent, proton, steam_root),
            )

            # SLR wins over umu-run when Flatpak protontricks is detected
            def fake_which(name: str):
                if name == "protontricks-launch":
                    return None
                if name == "flatpak":
                    return "/usr/bin/flatpak"
                if name == "umu-run":
                    return "/usr/bin/umu-run"
                return None

            fake_proc = mock.Mock()
            with mock.patch("wandlinux.launch.shutil.which", side_effect=fake_which), \
                 mock.patch("wandlinux.launch.has_flatpak_protontricks", return_value=True), \
                 mock.patch("wandlinux.launch.prefix.find_prefix", return_value=pfx), \
                 mock.patch("wandlinux.launch._spawn", return_value=fake_proc) as spawn_mock:
                got = launch.launch_wemod(
                    204360, exe, ["--foo"], proton=proton, steam_root=steam_root
                )
            self.assertIs(got, fake_proc)
            cmd, env, _grace = spawn_mock.call_args.args
            self.assertEqual(
                cmd,
                [
                    str(entry),
                    "--verb=run",
                    "--",
                    str(proton / "proton"),
                    "runinprefix",
                    str(exe),
                    "--foo",
                    "--no-sandbox",
                ],
            )
            self.assertEqual(env["STEAM_COMPAT_DATA_PATH"], str(pfx.parent))
            self.assertEqual(env["STEAM_COMPAT_CLIENT_INSTALL_PATH"], str(steam_root))
            self.assertNotIn("WINEPREFIX", env)
