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
        env = {"HOME": "/home/deck", "DISPLAY": ":1", "WAYLAND_DISPLAY": "gamescope-0"}
        with mock.patch("os.geteuid", return_value=0), mock.patch("os.getuid", return_value=0):
            cmd = decky_main._as_user_cmd("deck", 1000, ["wandlinux", "attach"], env)
        self.assertEqual(cmd[:5], ["runuser", "-u", "deck", "--", "env"])
        self.assertIn("DISPLAY=:1", cmd)
        self.assertIn("WAYLAND_DISPLAY=gamescope-0", cmd)
        self.assertEqual(cmd[-2:], ["wandlinux", "attach"])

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
            (proc / "103" / "environ").write_bytes(b"DISPLAY=:1\x00SteamAppId=1868140\x00")

            orig_path = decky_main.Path

            def fake_path(p):
                if isinstance(p, str) and p.startswith("/proc/"):
                    return orig_path(str(proc / p[len("/proc/"):]))
                return orig_path(p)

            with mock.patch.object(decky_main.os, "listdir", return_value=["100", "101", "102", "103"]), \
                 mock.patch.object(decky_main, "Path", side_effect=fake_path):
                disp = decky_main._running_game_display(appid="1868140")
            self.assertEqual(disp, ":1")

    async def test_attach_game_custom_prefix_uses_prefix_flag_and_compatdata_uses_appid(self):
        with tempfile.TemporaryDirectory() as d:
            home = Path(d)
            fake_proc = mock.Mock(returncode=0)
            with mock.patch.object(decky_main, "_target_user", return_value=("deck", home, 1000)), \
                 mock.patch.object(decky_main, "_find_wandlinux_bin", return_value="/usr/bin/wandlinux"), \
                 mock.patch.object(decky_main, "_running_game_display", return_value=":1"), \
                 mock.patch.object(decky_main.subprocess, "run", return_value=fake_proc) as run_mock:
                res_custom = await decky_main.Plugin().attach_game(
                    appid="3012345678",
                    prefix_path=str(home / "Games/custom-prefix/pfx"),
                )
                custom_cmd = run_mock.call_args.args[0]
                res_steam = await decky_main.Plugin().attach_game(
                    appid="1868140",
                    prefix_path=str(home / ".local/share/Steam/steamapps/compatdata/1868140/pfx"),
                )
                steam_cmd = run_mock.call_args.args[0]
            self.assertTrue(res_custom["ok"])
            self.assertIn("--prefix", custom_cmd)
            self.assertNotIn("--appid", custom_cmd)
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

            with mock.patch("os.geteuid", return_value=0), \
                 mock.patch("os.getuid", return_value=0), \
                 mock.patch("subprocess.run", side_effect=fake_run) as run_mock:
                ok, err = decky_main._init_proton_prefix(
                    compat, proton_dir, steam_root, "deck", home, 1000
                )

            self.assertTrue(ok, err)
            self.assertEqual(err, "")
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
            self.assertEqual(res, {"ok": True, "launch_delay": 5})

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
            self.assertEqual(res, {"ok": True, "launch_delay": 14})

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
                [mock.call(cfg.parent, 1000, 1001), mock.call(cfg, 1000, 1001)],
            )
