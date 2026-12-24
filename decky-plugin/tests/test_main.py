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
            self.assertTrue(res["plugin_version"])
            self.assertTrue(res["wandlinux"]["ok"])
            self.assertFalse(res["wemod"]["ok"])

    async def test_get_launch_option_uses_wandlinux(self):
        with tempfile.TemporaryDirectory() as d:
            home = Path(d)
            with mock.patch.object(decky_main, "_target_user", return_value=("deck", home, 1000)), \
                 mock.patch.object(decky_main, "_find_wandlinux_bin", return_value="/home/deck/.local/bin/wandlinux"):
                res = await decky_main.Plugin().get_launch_option()
            self.assertEqual(res["command"], "/home/deck/.local/bin/wandlinux steam -- %command%")

    async def test_get_launch_option_prefers_home_wrapper(self):
        with tempfile.TemporaryDirectory() as d:
            home = Path(d)
            wrapper = home / ".wandlinux"
            wrapper.write_text("#!/bin/sh\n")
            wrapper.chmod(0o755)
            with mock.patch.object(decky_main, "_target_user", return_value=("deck", home, 1000)):
                res = await decky_main.Plugin().get_launch_option()
            self.assertEqual(res["command"], "~/.wandlinux %command%")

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

    async def test_copy_to_clipboard_requires_text(self):
        res = await decky_main.Plugin().copy_to_clipboard("")
        self.assertFalse(res["ok"])
        self.assertIn("required", res["error"])

    async def test_copy_to_clipboard_uses_wl_copy(self):
        with tempfile.TemporaryDirectory() as d:
            fake_proc = mock.Mock(returncode=0, stderr="")
            with mock.patch.object(decky_main, "_target_user", return_value=("deck", Path(d), 1000)), \
                 mock.patch.object(decky_main, "_user_env", return_value={"WAYLAND_DISPLAY": "gamescope-0"}), \
                 mock.patch.object(decky_main.shutil, "which", side_effect=lambda b: "/usr/bin/wl-copy" if b == "wl-copy" else None), \
                 mock.patch.object(decky_main.subprocess, "run", return_value=fake_proc) as run_mock:
                res = await decky_main.Plugin().copy_to_clipboard("wandlinux steam -- %command%")
            self.assertTrue(res["ok"])
            self.assertEqual(res["method"], "wl-copy")
            run_mock.assert_called_once()
            self.assertEqual(run_mock.call_args.kwargs["input"], "wandlinux steam -- %command%")

    async def test_prepare_prefix_patches_and_returns_compatdata(self):
        with tempfile.TemporaryDirectory() as d:
            home = Path(d)
            compat = home / "compatdata" / "1868140"
            pfx = compat / "pfx"
            (pfx / "drive_c").mkdir(parents=True)
            fake_res = mock.Mock(path=pfx / "mscorlib.dll", status="patched", message="ok")
            with mock.patch.object(decky_main, "_target_user", return_value=("deck", home, 1000)), \
                 mock.patch.object(decky_main, "_ensure_wandlinux_importable", return_value=True), \
                 mock.patch("wandlinux.patch.patch_prefix", return_value=[fake_res]):
                res = await decky_main.Plugin().prepare_prefix(prefix_path=str(pfx), shared_login=False)
            self.assertTrue(res["ok"])
            self.assertEqual(res["compatdata"], str(compat))

    async def test_prepare_prefix_standalone_uninitialized(self):
        with tempfile.TemporaryDirectory() as d:
            home = Path(d)
            with mock.patch.object(decky_main, "_target_user", return_value=("deck", home, 1000)), \
                 mock.patch.object(decky_main, "_ensure_wandlinux_importable", return_value=True):
                res = await decky_main.Plugin().prepare_prefix(shared_login=False)
            self.assertTrue(res["ok"])
            self.assertFalse(res["initialized"])
            self.assertEqual(res["compatdata"], str(home / ".local/share/wandlinux/prefix"))

    def test_find_shortcut_by_exe(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            cfg = root / "userdata" / "12345" / "config"
            cfg.mkdir(parents=True)
            vdf = (
                b"\x000\x00\x02appid\x00\x78\x56\x34\x12"
                b"\x01AppName\x00WeMod\x00"
                b'\x01Exe\x00"/home/deck/.local/share/wandlinux/wemod-11.6.0/WeMod.exe"\x00'
            )
            (cfg / "shortcuts.vdf").write_bytes(vdf)
            found = decky_main._find_shortcut_by_exe(
                root, "/home/deck/.local/share/wandlinux/wemod-11.6.0/WeMod.exe"
            )
            self.assertEqual(found, 0x12345678)

    def test_as_user_cmd_preserves_display_under_root(self):
        env = {
            "HOME": "/home/deck",
            "DISPLAY": ":1",
            "WAYLAND_DISPLAY": "gamescope-0",
            "XAUTHORITY": "/run/user/1000/xauth_test",
        }
        with mock.patch("os.geteuid", return_value=0), mock.patch("os.getuid", return_value=0):
            cmd = decky_main._as_user_cmd("deck", 1000, ["wandlinux", "attach"], env)
        self.assertEqual(cmd[:5], ["runuser", "-u", "deck", "--", "env"])
        self.assertIn("DISPLAY=:1", cmd)
        self.assertIn("WAYLAND_DISPLAY=gamescope-0", cmd)
        self.assertIn("XAUTHORITY=/run/user/1000/xauth_test", cmd)
        self.assertEqual(cmd[-2:], ["wandlinux", "attach"])

    def test_user_env_replaces_empty_display(self):
        with mock.patch.dict("os.environ", {"DISPLAY": ""}, clear=False), \
             mock.patch.object(decky_main.Path, "exists", return_value=True):
            env = decky_main._user_env(Path("/home/deck"), 1000)
        self.assertEqual(env["DISPLAY"], ":0")

    def test_running_game_display_prefers_game_exe_and_ignores_helpers(self):
        with tempfile.TemporaryDirectory() as d:
            proc = Path(d)
            # pid 100: srt-bwrap on :0 (ignored)
            (proc / "100").mkdir()
            (proc / "100" / "cmdline").write_bytes(b"/usr/bin/srt-bwrap\x00--game\x00")
            (proc / "100" / "environ").write_bytes(b"DISPLAY=:0\x00SteamAppId=1868140\x00")
            # pid 101: protontricks via python on :0 (ignored)
            (proc / "101").mkdir()
            (proc / "101" / "cmdline").write_bytes(b"/usr/bin/python3\x00/usr/bin/protontricks\x001868140\x00")
            (proc / "101" / "environ").write_bytes(b"DISPLAY=:0\x00SteamAppId=1868140\x00")
            # pid 102: helper .exe on :0 (fallback only)
            (proc / "102").mkdir()
            (proc / "102" / "cmdline").write_bytes(b"C:\\windows\\system32\\explorer.exe\x00")
            (proc / "102" / "environ").write_bytes(b"DISPLAY=:0\x00SteamAppId=1868140\x00")
            # pid 103: actual game .exe on :1 (preferred)
            (proc / "103").mkdir()
            (proc / "103" / "cmdline").write_bytes(b"Z:\\games\\Game\\MyGame.exe\x00")
            (proc / "103" / "environ").write_bytes(
                b"DISPLAY=:1\x00WAYLAND_DISPLAY=gamescope-0\x00"
                b"XAUTHORITY=/run/user/1000/xauth_1\x00SteamAppId=1868140\x00"
            )

            orig_path = decky_main.Path

            def fake_path(p):
                if isinstance(p, str) and p.startswith("/proc/"):
                    return orig_path(str(proc / p[len("/proc/"):]))
                return orig_path(p)

            with mock.patch.object(decky_main.os, "listdir", return_value=["100", "101", "102", "103"]), \
                 mock.patch.object(decky_main, "Path", side_effect=fake_path):
                disp = decky_main._running_game_display(appid="1868140")
                genv = decky_main._running_game_env(appid="1868140")
            self.assertEqual(disp, ":1")
            self.assertEqual(
                genv,
                {
                    "DISPLAY": ":1",
                    "WAYLAND_DISPLAY": "gamescope-0",
                    "XAUTHORITY": "/run/user/1000/xauth_1",
                },
            )

    async def test_attach_game_custom_prefix_uses_prefix_flag_and_compatdata_uses_appid(self):
        with tempfile.TemporaryDirectory() as d:
            home = Path(d)
            fake_proc = mock.Mock(returncode=0)
            with mock.patch.object(decky_main, "_target_user", return_value=("deck", home, 1000)), \
                 mock.patch.object(decky_main, "_find_wandlinux_bin", return_value="/usr/bin/wandlinux"), \
                 mock.patch.object(
                     decky_main,
                     "_running_game_env",
                     return_value={
                         "DISPLAY": ":1",
                         "WAYLAND_DISPLAY": "gamescope-0",
                         "XAUTHORITY": "/run/user/1000/xauth_game",
                     },
                 ), \
                 mock.patch.object(decky_main.subprocess, "run", return_value=fake_proc) as run_mock:
                res_custom = await decky_main.Plugin().attach_game(
                    appid="3012345678",
                    prefix_path=str(home / "Games/custom-prefix/pfx"),
                )
                custom_cmd = run_mock.call_args.args[0]
                custom_env = run_mock.call_args.kwargs["env"]
                res_steam = await decky_main.Plugin().attach_game(
                    appid="1868140",
                    prefix_path=str(home / ".local/share/Steam/steamapps/compatdata/1868140/pfx"),
                )
                steam_cmd = run_mock.call_args.args[0]
            self.assertTrue(res_custom["ok"])
            self.assertIn("--prefix", custom_cmd)
            self.assertNotIn("--appid", custom_cmd)
            self.assertEqual(custom_env["DISPLAY"], ":1")
            self.assertEqual(custom_env["WAYLAND_DISPLAY"], "gamescope-0")
            self.assertEqual(custom_env["XAUTHORITY"], "/run/user/1000/xauth_game")
            self.assertTrue(res_steam["ok"])
            self.assertIn("--appid", steam_cmd)
            self.assertIn("1868140", steam_cmd)

    def test_resolve_prefix_custom_non_compatdata_ignores_appid(self):
        with tempfile.TemporaryDirectory() as d:
            custom_pfx = Path(d) / "custom" / "pfx"
            (custom_pfx / "drive_c").mkdir(parents=True)
            with mock.patch("wandlinux.prefix.find_prefix") as find_mock:
                resolved = decky_main._resolve_prefix(
                    appid="3012345678",
                    prefix_path=str(custom_pfx),
                )
            find_mock.assert_not_called()
            self.assertEqual(resolved, custom_pfx.resolve())

    def test_user_env_drops_decky_bundled_library_path(self):
        with mock.patch.dict("os.environ", {"LD_LIBRARY_PATH": "/tmp/_MEIabc"}):
            sys_env = decky_main._user_env(Path("/home/deck"), 1000)
        self.assertNotIn("LD_LIBRARY_PATH", sys_env)

    def test_user_env_restores_original_library_path(self):
        with mock.patch.dict(
            "os.environ",
            {"LD_LIBRARY_PATH": "/tmp/_MEIabc", "LD_LIBRARY_PATH_ORIG": "/opt/lib"},
        ):
            sys_env = decky_main._user_env(Path("/home/deck"), 1000)
        self.assertEqual(sys_env["LD_LIBRARY_PATH"], "/opt/lib")
        self.assertNotIn("LD_LIBRARY_PATH_ORIG", sys_env)

    def test_init_proton_prefix_passes_compat_env_via_as_user_cmd(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            home = root / "home"
            home.mkdir()
            compat = home / ".local/share/wandlinux/prefix"
            compat.mkdir(parents=True)
            proton_dir = root / "Proton - Experimental"
            proton_dir.mkdir()
            proton_bin = proton_dir / "proton"
            proton_bin.write_text("#!/bin/sh\n")
            steam_root = root / "Steam"
            steam_root.mkdir()

            def fake_run(cmd, **kwargs):
                (compat / "pfx" / "drive_c").mkdir(parents=True, exist_ok=True)
                return mock.Mock(returncode=0)

            pw = mock.Mock(pw_gid=1001)
            with mock.patch("os.geteuid", return_value=0), \
                 mock.patch("os.getuid", return_value=0), \
                 mock.patch("pwd.getpwnam", return_value=pw), \
                 mock.patch("os.chown"), \
                 mock.patch("os.fchown") as fchown_mock, \
                 mock.patch("subprocess.run", side_effect=fake_run) as run_mock:
                ok, err = decky_main._init_proton_prefix(
                    compat, proton_dir, steam_root, "deck", home, 1000
                )

            self.assertTrue(ok, err)
            self.assertEqual(err, "")
            fchown_mock.assert_called_once()
            self.assertEqual(fchown_mock.call_args.args[1:], (1000, 1001))
            cmd = run_mock.call_args.args[0]
            self.assertEqual(cmd[:5], ["runuser", "-u", "deck", "--", "env"])
            self.assertIn(f"STEAM_COMPAT_DATA_PATH={compat}", cmd)
            self.assertIn(f"STEAM_COMPAT_CLIENT_INSTALL_PATH={steam_root}", cmd)
            self.assertEqual(cmd[-4:], [str(proton_bin), "run", "cmd", "/c", "exit"][-4:])

    async def test_prepare_prefix_standalone_auto_initializes_patches_and_links(self):
        with tempfile.TemporaryDirectory() as d:
            home = Path(d)
            steam_root = home / ".local/share/Steam"
            (steam_root / "config").mkdir(parents=True)
            (steam_root / "config/config.vdf").write_text(
                '"CompatToolMapping" { "0" { "name" "proton_experimental" } }'
            )
            proton_dir = steam_root / "steamapps/common/Proton - Experimental"
            proton_dir.mkdir(parents=True)
            (proton_dir / "proton").write_text("#!/bin/sh\n")

            compat = home / ".local/share/wandlinux/prefix"
            pfx = compat / "pfx"
            fake_res = mock.Mock(path=pfx / "mscorlib.dll", status="patched", message="ok")

            def fake_run(cmd, **kwargs):
                (pfx / "drive_c").mkdir(parents=True, exist_ok=True)
                return mock.Mock(returncode=0)

            with mock.patch.object(decky_main, "_target_user", return_value=("deck", home, 1000)), \
                 mock.patch.object(decky_main, "_ensure_wandlinux_importable", return_value=True), \
                 mock.patch("subprocess.run", side_effect=fake_run) as run_mock, \
                 mock.patch("wandlinux.patch.patch_prefix", return_value=[fake_res]) as patch_mock, \
                 mock.patch("wandlinux.userdata.link_userdata") as link_mock:
                res = await decky_main.Plugin().prepare_prefix("", "", shared_login=True)

            self.assertTrue(res["ok"])
            self.assertTrue(res["initialized"])
            self.assertEqual(res["proton_tool_name"], "proton_experimental")
            self.assertEqual(res["proton_name"], "Proton - Experimental")
            run_mock.assert_called_once()
            patch_mock.assert_called_once_with(pfx, dry_run=False)
            link_mock.assert_called_once_with(pfx, dry_run=False, app_dir="WeMod")

    async def test_get_settings_defaults_when_missing(self):
        with tempfile.TemporaryDirectory() as d:
            home = Path(d)
            with mock.patch.object(decky_main, "_target_user", return_value=("deck", home, 1000)), \
                 mock.patch.dict("os.environ", {"XDG_CONFIG_HOME": ""}, clear=False):
                res = await decky_main.Plugin().get_settings()
            self.assertEqual(res, {"ok": True, "launch_delay": 5, "check_updates": True})

    async def test_get_settings_reads_config_respecting_xdg(self):
        with tempfile.TemporaryDirectory() as d:
            home = Path(d) / "home"
            xdg = Path(d) / "xdg"
            cfg = xdg / "wandlinux" / "config.json"
            cfg.parent.mkdir(parents=True)
            cfg.write_text('{"launch_delay": 14, "other": "keep"}\n')
            with mock.patch.object(decky_main, "_target_user", return_value=("deck", home, 1000)), \
                 mock.patch.dict("os.environ", {"XDG_CONFIG_HOME": str(xdg)}, clear=False):
                res = await decky_main.Plugin().get_settings()
            self.assertEqual(res, {"ok": True, "launch_delay": 14, "check_updates": True})

    async def test_set_launch_delay_merges_clamps_and_chowns_when_root(self):
        with tempfile.TemporaryDirectory() as d:
            home = Path(d)
            cfg = home / ".config" / "wandlinux" / "config.json"
            cfg.parent.mkdir(parents=True)
            cfg.write_text('{"existing": true}\n')
            pw = mock.Mock(pw_gid=1001)
            with mock.patch.object(decky_main, "_target_user", return_value=("deck", home, 1000)), \
                 mock.patch.dict("os.environ", {"XDG_CONFIG_HOME": ""}, clear=False), \
                 mock.patch("os.geteuid", return_value=0), \
                 mock.patch("pwd.getpwnam", return_value=pw), \
                 mock.patch("os.chown") as chown_mock:
                res = await decky_main.Plugin().set_launch_delay(99)
            self.assertEqual(res, {"ok": True, "launch_delay": 30})
            saved = decky_main.json.loads(cfg.read_text())
            self.assertEqual(saved, {"existing": True, "launch_delay": 30})
            self.assertEqual(
                chown_mock.call_args_list,
                [
                    mock.call(cfg.parent, 1000, 1001, follow_symlinks=False),
                    mock.call(cfg, 1000, 1001, follow_symlinks=False),
                ],
            )

    def test_summarize_attach_error_skips_flatpak_warning_noise(self):
        out = (
            "protontricks (WARNING): Unknown Flatpak file system permission 'xdg-run/gamescope-0', ignoring.\n"
            "[1/4] prefix: /home/deck/.local/share/Steam/steamapps/compatdata/42/pfx (appid 42)\n"
            "[4/4] launch: protontricks-launch --appid 42 /home/deck/.local/share/wandlinux/WeMod.exe --no-sandbox\n"
            "error: WeMod exited immediately (code 1); check the Proton prefix and the launcher output\n"
        )
        self.assertEqual(
            decky_main._summarize_attach_error(out),
            "error: WeMod exited immediately (code 1); check the Proton prefix and the launcher output",
        )

    def test_summarize_attach_error_prefers_root_cause_over_generic_exit(self):
        out = (
            "protontricks (WARNING): Unknown Flatpak file system permission 'host-etc', ignoring.\n"
            "protontricks (ERROR): Steam library folder /run/media/sd is not accessible\n"
            "error: WeMod exited immediately (code 1); check the Proton prefix and the launcher output\n"
        )
        self.assertEqual(
            decky_main._summarize_attach_error(out),
            "protontricks (ERROR): Steam library folder /run/media/sd is not accessible",
        )

    def test_summarize_attach_error_fallback_when_only_warnings(self):
        out = "protontricks (WARNING): Unknown Flatpak file system permission 'foo', ignoring.\n"
        self.assertEqual(
            decky_main._summarize_attach_error(out),
            "protontricks (WARNING): Unknown Flatpak file system permission 'foo', ignoring.",
        )

    async def test_attach_game_summarizes_stderr_and_keeps_full_stdout(self):
        full_log = (
            "protontricks (WARNING): Unknown Flatpak file system permission 'foo', ignoring.\n"
            "error: WeMod.exe not found: /tmp/WeMod.exe (run `wandlinux setup`)\n"
        )

        def fake_run(cmd, **kwargs):
            kwargs["stdout"].write(full_log)
            return mock.Mock(returncode=1)

        with tempfile.TemporaryDirectory() as d:
            home = Path(d)
            with mock.patch.object(decky_main, "_target_user", return_value=("deck", home, 1000)), \
                 mock.patch.object(decky_main, "_find_wandlinux_bin", return_value="/usr/bin/wandlinux"), \
                 mock.patch.object(decky_main, "_running_game_display", return_value=":1"), \
                 mock.patch.object(decky_main.subprocess, "run", side_effect=fake_run):
                res = await decky_main.Plugin().attach_game(appid="42")
            self.assertFalse(res["ok"])
            self.assertEqual(
                res["stderr"],
                "error: WeMod.exe not found: /tmp/WeMod.exe (run `wandlinux setup`)",
            )
            self.assertEqual(res["stdout"], full_log.strip())
            self.assertEqual(Path(res["log"]).read_text(), full_log)

    async def test_attach_game_rotates_previous_log(self):
        def fake_run(cmd, **kwargs):
            kwargs["stdout"].write("new run\n")
            return mock.Mock(returncode=0)

        with tempfile.TemporaryDirectory() as d:
            home = Path(d)
            log_dir = home / ".local/state/wandlinux"
            log_dir.mkdir(parents=True)
            log_path = log_dir / "decky-attach.log"
            log_path.write_text("old crashed run\n", encoding="utf-8")
            with mock.patch.object(decky_main, "_target_user", return_value=("deck", home, 1000)), \
                 mock.patch.object(decky_main, "_find_wandlinux_bin", return_value="/usr/bin/wandlinux"), \
                 mock.patch.object(decky_main, "_running_game_display", return_value=":1"), \
                 mock.patch.object(decky_main.subprocess, "run", side_effect=fake_run):
                res = await decky_main.Plugin().attach_game(appid="42")
            self.assertTrue(res["ok"])
            self.assertEqual((log_dir / "decky-attach.prev.log").read_text(), "old crashed run\n")
            self.assertEqual(log_path.read_text(), "new run\n")

    async def test_set_check_updates_persists_setting(self):
        with tempfile.TemporaryDirectory() as d:
            home = Path(d)
            with mock.patch.object(decky_main, "_target_user", return_value=("deck", home, 1000)), \
                 mock.patch.dict("os.environ", {"XDG_CONFIG_HOME": ""}, clear=False):
                plugin = decky_main.Plugin()
                res = await plugin.set_check_updates(False)
                settings = await plugin.get_settings()
            self.assertEqual(res, {"ok": True, "check_updates": False})
            self.assertFalse(settings["check_updates"])

    async def test_check_update_and_get_update_state(self):
        fake_check = {
            "latest": "9.9.0",
            "decky_available": True,
            "decky_download_url": "https://github.com/krakerz/WandLinux/releases/download/v9.9.0/wandlinux-decky-v9.9.0.zip",
            "decky_digest": "sha256:aaa",
            "wandlinux_available": True,
            "wandlinux_download_url": "https://github.com/krakerz/WandLinux/releases/download/v9.9.0/wandlinux-v9.9.0.tar.gz",
            "wandlinux_digest": "sha256:bbb",
            "release_url": "https://github.com/krakerz/WandLinux/releases/tag/v9.9.0",
            "release_notes": "New release",
        }
        with tempfile.TemporaryDirectory() as d:
            home = Path(d)
            local_init = home / ".local/lib/wandlinux/wandlinux/__init__.py"
            local_init.parent.mkdir(parents=True)
            local_init.write_text('__version__ = "1.0.0"\n')
            with mock.patch.object(decky_main, "_target_user", return_value=("deck", home, 1000)), \
                 mock.patch.object(decky_main._updater, "check", return_value=fake_check):
                plugin = decky_main.Plugin()
                res = await plugin.check_update()
                state = await plugin.get_update_state()
            self.assertTrue(res["ok"])
            self.assertEqual(state["latest"], "9.9.0")
            self.assertEqual(state["wandlinux_current"], "1.0.0")
            self.assertTrue(state["wandlinux_can_update"])
            self.assertTrue(state["decky_available"])
            self.assertTrue(state["wandlinux_available"])
            self.assertTrue(state["available"])
            self.assertEqual(state["release_notes"], "New release")

    async def test_apply_update_both_components_wandlinux_first(self):
        order: list[str] = []
        with tempfile.TemporaryDirectory() as d:
            home = Path(d)
            local_init = home / ".local/lib/wandlinux/wandlinux/__init__.py"
            local_init.parent.mkdir(parents=True)
            local_init.write_text('__version__ = "1.0.0"\n')

            plugin = decky_main.Plugin()
            plugin._update.update(
                {
                    "latest": "2.0.0",
                    "decky_available": True,
                    "decky_download_url": "https://github.com/krakerz/WandLinux/releases/download/v2.0.0/wandlinux-decky-v2.0.0.zip",
                    "decky_digest": "sha256:d",
                    "wandlinux_available": True,
                    "wandlinux_download_url": "https://github.com/krakerz/WandLinux/releases/download/v2.0.0/wandlinux-v2.0.0.tar.gz",
                    "wandlinux_digest": "sha256:w",
                }
            )

            def fake_install_wand(url, uhome, run_install, digest=None):
                order.append("wand")
                ok, err = run_install(uhome / "install.sh")
                assert ok, err

            def fake_install_decky(url, pdir, digest=None):
                order.append("decky")

            with mock.patch.object(decky_main, "_target_user", return_value=("deck", home, 1000)), \
                 mock.patch.object(decky_main._updater, "install_wandlinux", side_effect=fake_install_wand), \
                 mock.patch.object(decky_main._updater, "install_decky", side_effect=fake_install_decky), \
                 mock.patch.object(decky_main.subprocess, "run", return_value=mock.Mock(returncode=0, stdout="")):
                res = await plugin.apply_update()

            self.assertTrue(res["ok"])
            self.assertTrue(res["wandlinux_updated"])
            self.assertTrue(res["decky_updated"])
            self.assertEqual(order, ["wand", "decky"])
            self.assertEqual(res["installed_version"], "2.0.0")

    async def test_apply_update_refuses_non_local_wandlinux_install(self):
        with tempfile.TemporaryDirectory() as d:
            home = Path(d)
            plugin = decky_main.Plugin()
            plugin._update.update(
                {
                    "latest": "2.0.0",
                    "decky_available": False,
                    "decky_download_url": None,
                    "decky_digest": None,
                    "wandlinux_available": True,
                    "wandlinux_download_url": "https://github.com/krakerz/WandLinux/releases/download/v2.0.0/wandlinux-v2.0.0.tar.gz",
                    "wandlinux_digest": None,
                }
            )
            with mock.patch.object(decky_main, "_target_user", return_value=("deck", home, 1000)), \
                 mock.patch.object(decky_main, "_find_wandlinux_bin", return_value="/usr/local/bin/wandlinux"), \
                 mock.patch.object(decky_main._updater, "install_wandlinux") as inst_mock:
                res = await plugin.apply_update()
            self.assertFalse(res["ok"])
            self.assertFalse(res["wandlinux_updated"])
            self.assertIn("outside", res["error"])
            inst_mock.assert_not_called()

    async def test_apply_update_wandlinux_only_and_decky_only(self):
        with tempfile.TemporaryDirectory() as d:
            home = Path(d)
            local_init = home / ".local/lib/wandlinux/wandlinux/__init__.py"
            local_init.parent.mkdir(parents=True)
            local_init.write_text('__version__ = "1.0.0"\n')

            plugin = decky_main.Plugin()
            plugin._update.update(
                {
                    "latest": "2.0.0",
                    "decky_available": False,
                    "decky_download_url": None,
                    "wandlinux_available": True,
                    "wandlinux_download_url": "https://example.com/w.tar.gz",
                }
            )
            with mock.patch.object(decky_main, "_target_user", return_value=("deck", home, 1000)), \
                 mock.patch.object(decky_main._updater, "install_wandlinux"):
                res_w = await plugin.apply_update()
            self.assertTrue(res_w["ok"])
            self.assertTrue(res_w["wandlinux_updated"])
            self.assertFalse(res_w["decky_updated"])

            plugin._update.update(
                {
                    "latest": "2.0.0",
                    "decky_available": True,
                    "decky_download_url": "https://example.com/d.zip",
                    "wandlinux_available": False,
                    "wandlinux_download_url": None,
                }
            )
            with mock.patch.object(decky_main, "_target_user", return_value=("deck", home, 1000)), \
                 mock.patch.object(decky_main._updater, "install_decky"):
                res_d = await plugin.apply_update()
            self.assertTrue(res_d["ok"])
            self.assertFalse(res_d["wandlinux_updated"])
            self.assertTrue(res_d["decky_updated"])

    async def test_apply_update_error_propagates(self):
        with tempfile.TemporaryDirectory() as d:
            home = Path(d)
            plugin = decky_main.Plugin()
            plugin._update.update(
                {
                    "latest": "2.0.0",
                    "decky_available": True,
                    "decky_download_url": "https://example.com/d.zip",
                    "wandlinux_available": False,
                }
            )
            with mock.patch.object(decky_main, "_target_user", return_value=("deck", home, 1000)), \
                 mock.patch.object(decky_main._updater, "install_decky", side_effect=decky_main._updater.UpdateError("bad zip")):
                res = await plugin.apply_update()
            self.assertFalse(res["ok"])
            self.assertIn("bad zip", res["error"])

    async def test_health_check_detects_flatpak_protontricks(self):
        with tempfile.TemporaryDirectory() as d:
            home = Path(d)
            fake_ok = mock.Mock(returncode=0)
            with mock.patch.object(decky_main, "_target_user", return_value=("deck", home, 1000)), \
                 mock.patch.object(
                     decky_main.shutil,
                     "which",
                     side_effect=lambda b: "/usr/bin/flatpak" if b == "flatpak" else None,
                 ), \
                 mock.patch.object(decky_main.subprocess, "run", return_value=fake_ok) as run_mock:
                res = await decky_main.Plugin().health_check()
            self.assertEqual(res["protontricks"], "flatpak:com.github.Matoking.protontricks")
            self.assertEqual(res["protontricks_source"], "flatpak")
            run_mock.assert_called_once()
            self.assertIn("com.github.Matoking.protontricks", run_mock.call_args.args[0])

    async def test_health_check_detects_flatpak_wrapper_shim(self):
        with tempfile.TemporaryDirectory() as d:
            home = Path(d)
            shim = home / ".local/bin/protontricks-launch"
            shim.parent.mkdir(parents=True)
            shim.write_text(
                "#!/bin/sh\nexec flatpak run --command=protontricks-launch "
                "com.github.Matoking.protontricks \"$@\"\n",
                encoding="utf-8",
            )
            with mock.patch.object(decky_main, "_target_user", return_value=("deck", home, 1000)), \
                 mock.patch.object(
                     decky_main.shutil,
                     "which",
                     side_effect=lambda b: str(shim) if b == "protontricks-launch" else None,
                 ):
                res = await decky_main.Plugin().health_check()
            self.assertEqual(res["protontricks"], str(shim))
            self.assertEqual(res["protontricks_source"], "flatpak")

    async def test_stop_wemod_success(self):
        with tempfile.TemporaryDirectory() as d:
            home = Path(d)
            fake_proc = mock.Mock(
                returncode=0, stdout="stopped 2 process(es) (1 watcher(s), 1 wemod)\n"
            )
            with mock.patch.object(decky_main, "_target_user", return_value=("deck", home, 1000)), \
                 mock.patch.object(decky_main, "_find_wandlinux_bin", return_value="/usr/bin/wandlinux"), \
                 mock.patch.object(decky_main.subprocess, "run", return_value=fake_proc) as run_mock:
                res = await decky_main.Plugin().stop_wemod()
            self.assertTrue(res["ok"])
            self.assertEqual(res["returncode"], 0)
            self.assertEqual(res["stdout"], "stopped 2 process(es) (1 watcher(s), 1 wemod)")
            self.assertEqual(res["stderr"], "")
            self.assertIn("stop", run_mock.call_args.args[0])

    async def test_stop_wemod_failure_summary(self):
        with tempfile.TemporaryDirectory() as d:
            home = Path(d)
            fake_proc = mock.Mock(returncode=1, stdout="detail line\nerror: stop failed\n")
            with mock.patch.object(decky_main, "_target_user", return_value=("deck", home, 1000)), \
                 mock.patch.object(decky_main, "_find_wandlinux_bin", return_value=None), \
                 mock.patch.object(decky_main, "_ensure_wandlinux_importable", return_value=True), \
                 mock.patch.object(decky_main.subprocess, "run", return_value=fake_proc):
                res = await decky_main.Plugin().stop_wemod()
            self.assertFalse(res["ok"])
            self.assertEqual(res["returncode"], 1)
            self.assertIn("stop failed", res["stderr"])

    async def test_stop_wemod_missing_cli(self):
        with tempfile.TemporaryDirectory() as d:
            home = Path(d)
            with mock.patch.object(decky_main, "_target_user", return_value=("deck", home, 1000)), \
                 mock.patch.object(decky_main, "_find_wandlinux_bin", return_value=None), \
                 mock.patch.object(decky_main, "_ensure_wandlinux_importable", return_value=False):
                res = await decky_main.Plugin().stop_wemod()
            self.assertFalse(res["ok"])
            self.assertEqual(res["error"], "wandlinux CLI not found")

    async def test_export_diagnostics_success_and_forwards_display_env(self):
        with tempfile.TemporaryDirectory() as d:
            home = Path(d)
            bundle = home / "wandlinux-debug-20261224-120000.tar.gz"
            fake_proc = mock.Mock(returncode=0, stdout=f"debug bundle saved: {bundle}\n")
            with mock.patch.object(decky_main, "_target_user", return_value=("deck", home, 1000)), \
                 mock.patch.object(decky_main, "_find_wandlinux_bin", return_value="/usr/bin/wandlinux"), \
                 mock.patch.object(
                     decky_main,
                     "_running_game_env",
                     return_value={"DISPLAY": ":1", "WAYLAND_DISPLAY": "gamescope-0"},
                 ), \
                 mock.patch.object(decky_main.subprocess, "run", return_value=fake_proc) as run_mock:
                res = await decky_main.Plugin().export_diagnostics("12345")
            self.assertTrue(res["ok"])
            self.assertEqual(res["returncode"], 0)
            self.assertEqual(res["path"], str(bundle))
            self.assertEqual(res["stderr"], "")
            cmd = run_mock.call_args.args[0]
            self.assertIn("diag", cmd)
            self.assertIn("--appid", cmd)
            self.assertIn("12345", cmd)
            forwarded_env = run_mock.call_args.kwargs["env"]
            self.assertEqual(forwarded_env["DISPLAY"], ":1")
            self.assertEqual(forwarded_env["WAYLAND_DISPLAY"], "gamescope-0")

    async def test_export_diagnostics_failure_summary(self):
        with tempfile.TemporaryDirectory() as d:
            home = Path(d)
            fake_proc = mock.Mock(returncode=1, stdout="detail\nerror: disk full\n")
            with mock.patch.object(decky_main, "_target_user", return_value=("deck", home, 1000)), \
                 mock.patch.object(decky_main, "_find_wandlinux_bin", return_value=None), \
                 mock.patch.object(decky_main, "_ensure_wandlinux_importable", return_value=True), \
                 mock.patch.object(decky_main.subprocess, "run", return_value=fake_proc):
                res = await decky_main.Plugin().export_diagnostics()
            self.assertFalse(res["ok"])
            self.assertEqual(res["returncode"], 1)
            self.assertIn("disk full", res["stderr"])

    async def test_export_diagnostics_missing_cli(self):
        with tempfile.TemporaryDirectory() as d:
            home = Path(d)
            with mock.patch.object(decky_main, "_target_user", return_value=("deck", home, 1000)), \
                 mock.patch.object(decky_main, "_find_wandlinux_bin", return_value=None), \
                 mock.patch.object(decky_main, "_ensure_wandlinux_importable", return_value=False):
                res = await decky_main.Plugin().export_diagnostics()
            self.assertFalse(res["ok"])
            self.assertEqual(res["error"], "wandlinux CLI not found")

    async def test_restart_decky_requires_root(self):
        with mock.patch("os.geteuid", return_value=1000), \
             mock.patch.object(decky_main._updater, "restart_decky") as restart_mock:
            res = await decky_main.Plugin().restart_decky()
        self.assertFalse(res["ok"])
        self.assertIn("root", res["error"])
        restart_mock.assert_not_called()

        with mock.patch("os.geteuid", return_value=0), \
             mock.patch.object(decky_main._updater, "restart_decky") as restart_mock:
            res_root = await decky_main.Plugin().restart_decky()
        self.assertTrue(res_root["ok"])
        restart_mock.assert_called_once()

    def test_mkdir_as_user_and_patch_chown_when_root(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            nested = root / "a" / "b"
            pw = mock.Mock(pw_gid=1001)
            with mock.patch("os.geteuid", return_value=0), \
                 mock.patch("pwd.getpwnam", return_value=pw), \
                 mock.patch("os.chown") as chown_mock:
                decky_main._mkdir_as_user(nested, "deck", 1000)
            self.assertEqual(
                chown_mock.call_args_list,
                [
                    mock.call(root / "a", 1000, 1001, follow_symlinks=False),
                    mock.call(nested, 1000, 1001, follow_symlinks=False),
                ],
            )

    async def test_prepare_prefix_chowns_created_parent_dirs_when_root(self):
        with tempfile.TemporaryDirectory() as d:
            home = Path(d) / "home"
            home.mkdir()
            pfx = Path(d) / "game/pfx"
            (pfx / "drive_c").mkdir(parents=True)
            shared_dir = home / ".local/share/wandlinux/wemod-userdata"
            roaming_dir = pfx / "drive_c/users/steamuser/AppData/Roaming"
            lib_vdf = pfx / "drive_c/Program Files (x86)/Steam/steamapps/libraryfolders.vdf"
            pw = mock.Mock(pw_gid=1001)

            def fake_link(_pfx, dry_run=False, app_dir="WeMod"):
                shared_dir.mkdir(parents=True, exist_ok=True)
                roaming_dir.mkdir(parents=True, exist_ok=True)
                (roaming_dir / app_dir).symlink_to(shared_dir, target_is_directory=True)
                return "linked"

            def fake_sync(_pfx, dry_run=False):
                lib_vdf.parent.mkdir(parents=True, exist_ok=True)
                lib_vdf.write_text('"LibraryFolders"\n{}\n', encoding="utf-8")
                return "synced"

            from wandlinux import extract, patch, prefix, userdata

            with mock.patch.object(decky_main, "_target_user", return_value=("deck", home, 1000)), \
                 mock.patch.object(decky_main, "_ensure_wandlinux_importable", return_value=True), \
                 mock.patch.object(decky_main, "_resolve_prefix", return_value=pfx), \
                 mock.patch.object(decky_main, "_inspect_mscorlib", return_value=None), \
                 mock.patch.object(patch, "patch_prefix", return_value=[]), \
                 mock.patch.object(extract, "find_shared_dir", side_effect=extract.ExtractError("none")), \
                 mock.patch.object(userdata, "link_userdata", side_effect=fake_link), \
                 mock.patch.object(prefix, "sync_library_folders", side_effect=fake_sync), \
                 mock.patch.object(prefix, "proton_for_prefix", return_value=None), \
                 mock.patch("os.geteuid", return_value=0), \
                 mock.patch("pwd.getpwnam", return_value=pw), \
                 mock.patch("os.chown") as chown_mock:
                res = await decky_main.Plugin().prepare_prefix(appid="123", shared_login=True)

            self.assertFalse(res["ok"])
            chowned = {call.args[0] for call in chown_mock.call_args_list}
            self.assertIn(home / ".local/share/wandlinux", chowned)
            self.assertIn(shared_dir, chowned)
            self.assertIn(roaming_dir, chowned)
            self.assertIn(roaming_dir.parent, chowned)
            self.assertIn(roaming_dir / "WeMod", chowned)
            self.assertIn(lib_vdf.parent, chowned)
            self.assertIn(lib_vdf, chowned)
            for call in chown_mock.call_args_list:
                self.assertEqual(call.args[1:], (1000, 1001))
                self.assertEqual(call.kwargs, {"follow_symlinks": False})
