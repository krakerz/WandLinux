"""Tests for anonymized diagnostics bundle generation."""

from __future__ import annotations

import os
import stat
import tarfile
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from wandlinux import diag


class TestAnonymizeText(unittest.TestCase):
    def test_scrubs_home_and_resolved_home_longest_first(self):
        with tempfile.TemporaryDirectory() as d:
            real_home = Path(d) / "var" / "home" / "bazziter"
            real_home.mkdir(parents=True)
            link_home = Path(d) / "home" / "bazziter"
            link_home.parent.mkdir(parents=True)
            link_home.symlink_to(real_home)

            text = f"a={link_home}/.local/share b={real_home}/.config"
            out = diag.anonymize_text(text, username="bazziter", home_dir=link_home)
            self.assertEqual(out, "a=~/.local/share b=~/.config")

    def test_preserves_var_home_vs_home(self):
        text = "link=/home/alice/game real=/var/home/alice/game"
        out = diag.anonymize_text(text)
        self.assertEqual(out, "link=/home/<user>/game real=/var/home/<user>/game")

    def test_username_word_boundary_preserves_decky(self):
        text = "user=deck plugin=decky deck_home=deck path=/opt/deck/run"
        out = diag.anonymize_text(text, username="deck")
        self.assertIn("user=<user>", out)
        self.assertIn("plugin=decky", out)
        self.assertIn("deck_home=<user>", out)
        self.assertIn("/opt/<user>/run", out)

    def test_generic_username_not_scrubbed(self):
        text = "steam user root game home linux wine"
        for generic in ("steam", "user", "root", "game", "home", "linux", "wine"):
            self.assertEqual(diag.anonymize_text(text, username=generic), text)

    def test_scrubs_uid_userdata_and_xauth(self):
        text = (
            "XDG_RUNTIME_DIR=/run/user/1000 "
            "other=/run/user/10001 "
            "steam=/opt/Steam/userdata/123456789/config/localconfig.vdf "
            "xa1=/run/user/1000/.mutter-Xwaylandauth.ABC123xyz "
            "xa2=/tmp/xauth_Zq99_test"
        )
        out = diag.anonymize_text(text, uid=1000)
        self.assertIn("/run/user/<uid> ", out)
        self.assertIn("other=/run/user/10001", out)
        self.assertIn("/userdata/<id>/config/", out)
        self.assertIn(".mutter-Xwaylandauth.<redacted>", out)
        self.assertIn("xauth_<redacted>", out)

    def test_scrubs_urls_emails_headers_and_secret_fields(self):
        text = (
            "url=https://alice:hunter2@example.com/api\n"
            "email=alice.smith+dev@example.org\n"
            "Authorization: Bearer eyJhbGciOiJIUzI1NiJ9.payload.sig\n"
            "Cookie: session=abc123; theme=dark\n"
            "Set-Cookie: sid=xyz789; HttpOnly\n"
            "note=Bearer my-raw-token\n"
            '{"access_token": "tok_123", "refresh_token": "ref_456", '
            '"client_secret": "sec_789", "api_key": "ak_0", "auth-key": "au_1", '
            '"session_id": "sid_2", "password": "pw_3", "credential": "cr_4"}\n'
            "passwd=supersecret token=bare_tok api-key=mykey123\n"
        )
        out = diag.anonymize_text(text)
        for leak in (
            "hunter2",
            "alice.smith+dev@example.org",
            "eyJhbGciOiJIUzI1NiJ9",
            "abc123",
            "xyz789",
            "my-raw-token",
            "tok_123",
            "ref_456",
            "sec_789",
            "ak_0",
            "au_1",
            "sid_2",
            "pw_3",
            "cr_4",
            "supersecret",
            "bare_tok",
            "mykey123",
        ):
            self.assertNotIn(leak, out)
        self.assertIn("https://[REDACTED]@example.com/api", out)
        self.assertIn("email=<email>", out)
        self.assertIn("Authorization: [REDACTED]", out)
        self.assertIn("Cookie: [REDACTED]", out)
        self.assertIn("Set-Cookie: [REDACTED]", out)
        self.assertIn('"access_token": "[REDACTED]"', out)
        self.assertIn("passwd=[REDACTED]", out)

    def test_preserves_version_strings(self):
        text = "mscorlib=4.8.4084.0 wemod=11.6.0.1 dotnet=4.7.2556.0"
        self.assertEqual(diag.anonymize_text(text), text)


class TestCollectProcesses(unittest.TestCase):
    def test_filters_and_allowlists_env(self):
        procs = [
            (101, 1, ("/usr/bin/bash", "-c", "sleep 10")),
            (202, 1, ("/home/gamer/.local/bin/wandlinux", "attach", "--appid", "42")),
            (303, 202, ("/opt/game/Game.exe",)),
        ]
        envs = {
            101: {"SECRET_LEAK": "should-never-appear"},
            202: {
                "DISPLAY": ":1",
                "XAUTHORITY": "/run/user/1000/.mutter-Xwaylandauth.XYZ999",
                "STEAM_COMPAT_APP_ID": "42",
                "API_TOKEN": "tok_should_not_appear",
                "UNRELATED_VAR": "hidden",
            },
            303: {
                "SteamAppId": "42",
                "DISPLAY": ":1",
                "PASSWORD": "pw_should_not_appear",
            },
        }
        with mock.patch.object(
            diag, "_resolve_identity", return_value=("gamer", Path("/home/gamer"), 1000)
        ):
            out = diag.collect_processes(
                appid="42", procs=procs, read_environ=lambda pid: envs[pid]
            )
        self.assertNotIn("pid=101", out)
        self.assertIn("pid=202 ppid=1", out)
        self.assertIn("pid=303 ppid=202", out)
        self.assertIn("DISPLAY=:1", out)
        self.assertIn("STEAM_COMPAT_APP_ID=42", out)
        self.assertIn("SteamAppId=42", out)
        self.assertIn(".mutter-Xwaylandauth.<redacted>", out)
        self.assertNotIn("gamer", out)
        self.assertNotIn("XYZ999", out)
        self.assertNotIn("API_TOKEN", out)
        self.assertNotIn("tok_should_not_appear", out)
        self.assertNotIn("UNRELATED_VAR", out)
        self.assertNotIn("pw_should_not_appear", out)


class TestCollectLogs(unittest.TestCase):
    def test_truncates_limits_files_and_anonymizes(self):
        with tempfile.TemporaryDirectory() as d:
            home = Path(d) / "home" / "gamer"
            home.mkdir(parents=True)
            sdir = home / ".local/state/wandlinux"
            sdir.mkdir(parents=True)
            for i in range(4):
                p = sdir / f"log{i}.log"
                p.write_text(
                    f"HEAD_{i} " + ("x" * 200) + f" {home} token=secret_{i}\n",
                    encoding="utf-8",
                )
                os.utime(p, (1000 + i, 1000 + i))

            with mock.patch.object(
                diag, "_resolve_identity", return_value=("gamer", home, 1000)
            ):
                logs = diag.collect_logs(state_dir=sdir, max_files=2, max_bytes=80)

            self.assertEqual(sorted(logs.keys()), ["log2.log", "log3.log"])
            for name, content in logs.items():
                self.assertTrue(content.startswith("... (truncated earlier output)\n"), name)
                self.assertNotIn("gamer", content)
                self.assertNotIn("secret_", content)
                self.assertIn("token=[REDACTED]", content)


class TestBuildBundle(unittest.TestCase):
    def test_creates_private_anonymized_tarball(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            home = root / "home" / "gamer"
            sdir = home / ".local/state/wandlinux"
            sdir.mkdir(parents=True)
            (sdir / "decky-attach.log").write_text(
                f"home={home} Authorization: Bearer super_secret_tok\n"
                "email=gamer@example.com mscorlib=4.8.4084.0\n",
                encoding="utf-8",
            )
            cfg = root / "config.json"
            cfg.write_text('{"launch_delay": 7, "secret_extra": "nope"}', encoding="utf-8")
            out_path = root / "bundle.tar.gz"

            with mock.patch.object(
                diag, "_resolve_identity", return_value=("gamer", home, 1000)
            ), mock.patch.object(
                diag, "collect_processes", return_value="pid=1 ppid=0\ncmdline=wandlinux\n"
            ), mock.patch.object(
                diag, "collect_x11_windows", return_value="X11 unavailable: DISPLAY is unset.\n"
            ), mock.patch.object(
                diag.targets, "running_targets", return_value=[]
            ), mock.patch.object(
                diag.launch, "has_flatpak_protontricks", return_value=False
            ), mock.patch.object(
                diag.shutil, "which", return_value=None
            ):
                result = diag.build_bundle(
                    out_path,
                    appid="12345",
                    home_dir=home,
                    state_dir=sdir,
                    config_path=cfg,
                )

            self.assertEqual(result, out_path)
            mode = stat.S_IMODE(out_path.stat().st_mode)
            self.assertEqual(mode, 0o600)

            with tarfile.open(out_path, "r:gz") as tf:
                names = tf.getnames()
                self.assertTrue(all(n.startswith("wandlinux-debug/") for n in names))
                for expected in (
                    "wandlinux-debug/summary.json",
                    "wandlinux-debug/summary.txt",
                    "wandlinux-debug/processes.txt",
                    "wandlinux-debug/x11-windows.txt",
                    "wandlinux-debug/logs/decky-attach.log",
                ):
                    self.assertIn(expected, names)
                for member in tf.getmembers():
                    f = tf.extractfile(member)
                    self.assertIsNotNone(f)
                    body = f.read().decode("utf-8")
                    self.assertNotIn("gamer", body, member.name)
                    self.assertNotIn("super_secret_tok", body, member.name)
                    self.assertNotIn("secret_extra", body, member.name)
                log_body = tf.extractfile("wandlinux-debug/logs/decky-attach.log").read().decode("utf-8")
                self.assertIn("4.8.4084.0", log_body)
                self.assertIn("[REDACTED]", log_body)


class TestCollectX11Windows(unittest.TestCase):
    def test_iterates_sorted_x11_sockets_and_includes_wm_class_without_titles(self):
        with tempfile.TemporaryDirectory() as d:
            sock_dir = Path(d)
            (sock_dir / "X1").touch()
            (sock_dir / "X0").touch()
            (sock_dir / "Xnotnum").touch()

            class _FakeLib:
                def XSetErrorHandler(self, _h):
                    return 0

                def XCloseDisplay(self, _d):
                    return 0

                def XInternAtom(self, _d, name, _only):
                    return {
                        b"_NET_WM_PID": 1,
                        b"STEAM_GAME": 2,
                        b"WM_STATE": 3,
                        b"WM_CLASS": 4,
                    }[name]

                def XGetWindowAttributes(self, disp, _win, attrs_ptr):
                    attrs = attrs_ptr._obj
                    attrs.map_state = 2
                    attrs.width = 1280 if disp == 10 else 800
                    attrs.height = 800 if disp == 10 else 600
                    attrs.override_redirect = 0
                    return 1

            fake_lib = _FakeLib()
            opened_displays = []

            def fake_open(name):
                opened_displays.append(name)
                return (fake_lib, 10 if name == ":0" else 20)

            def fake_top_level(_lib, disp):
                return [0x100] if disp == 10 else [0x200]

            def fake_cardinal(_lib, disp, _win, atom):
                if disp == 10:
                    return {1: 111, 2: None, 3: 1}[atom]
                return {1: 222, 2: 204360, 3: 1}[atom]

            def fake_str_list(_lib, disp, _win, _atom):
                return ("steam",) if disp == 10 else ("wemod.exe", "wemod.exe")

            with mock.patch.object(diag.x11, "_open_display", side_effect=fake_open), \
                 mock.patch.object(diag.x11, "_top_level_windows", side_effect=fake_top_level), \
                 mock.patch.object(diag.x11, "_get_cardinal_prop", side_effect=fake_cardinal), \
                 mock.patch.object(diag.x11, "_get_string_list_prop", side_effect=fake_str_list):
                out = diag.collect_x11_windows(sockets_dir=sock_dir)

            self.assertEqual(opened_displays, [":0", ":1"])
            self.assertIn("=== DISPLAY=:0 ===", out)
            self.assertIn("=== DISPLAY=:1 ===", out)
            self.assertIn("wid=0x100 pid=111 wm_class=steam STEAM_GAME=None", out)
            self.assertIn("wid=0x200 pid=222 wm_class=wemod.exe,wemod.exe STEAM_GAME=204360", out)
            self.assertNotIn("title=", out)
            self.assertNotIn("WM_NAME", out)

    def test_unset_display_without_sockets(self):
        with tempfile.TemporaryDirectory() as d, \
             mock.patch.dict("os.environ", {}, clear=True):
            self.assertEqual(
                diag.collect_x11_windows(sockets_dir=Path(d) / "missing"),
                "X11 unavailable: DISPLAY is unset.\n",
            )

    def test_launcher_mode_and_wine_sockets(self):
        self.assertEqual(diag._launcher_mode("/usr/bin/protontricks-launch", False, False, "/usr/bin/umu-run"), "native-protontricks")
        self.assertEqual(diag._launcher_mode("/usr/bin/protontricks-launch", True, True, "/usr/bin/umu-run", "/steam/SteamLinuxRuntime_4/_v2-entry-point"), "slr-bypass-flatpak")
        self.assertEqual(diag._launcher_mode("/usr/bin/protontricks-launch", True, True, "/usr/bin/umu-run"), "umu-bypass-flatpak")
        self.assertEqual(diag._launcher_mode("/usr/bin/protontricks-launch", True, True, None), "flatpak-protontricks")
        self.assertEqual(diag._launcher_mode(None, False, False, None, "/steam/SteamLinuxRuntime_4/_v2-entry-point"), "slr-bypass-flatpak")
        self.assertEqual(diag._launcher_mode(None, False, False, "/usr/bin/umu-run"), "umu-only")
        self.assertEqual(diag._launcher_mode(None, False, False, None), "missing")
        for var in (
            "STEAM_COMPAT_CLIENT_INSTALL_PATH",
            "STEAM_COMPAT_MOUNTS",
            "WINEFSYNC",
            "WINEESYNC",
            "WINENTSYNC",
        ):
            self.assertIn(var, diag._ALLOWLIST_ENV)
        with tempfile.TemporaryDirectory() as d:
            wine_dir = Path(d) / ".wine-1000"
            wine_dir.mkdir()
            (wine_dir / "server-1-2").mkdir()
            (wine_dir / "server-1-3").mkdir()
            (wine_dir / "unrelated").mkdir()
            self.assertEqual(
                diag._list_wine_sockets(1000, Path(d)),
                [".wine-<uid>/server-1-2", ".wine-<uid>/server-1-3"],
            )

    def test_collect_wineservers_and_duplicate_warning_in_summary(self):
        procs = [
            (100, ("/steam/Proton 11.0/files/bin/wineserver",)),
            (200, ("/steam/Proton 11.0/files/bin/wineserver",)),
            (300, ("/steam/Proton 11.0/files/bin/wineserver",)),
            (400, ("/usr/bin/python3", "other")),
        ]
        envs = {
            100: {"SteamAppId": "204360", "WINEPREFIX": "/pfx/204360"},
            200: {"SteamAppId": "204360", "STEAM_COMPAT_DATA_PATH": "/pfx/204360"},
            300: {"SteamAppId": "999", "WINEPREFIX": "/pfx/999"},
        }
        ws = diag._collect_wineservers(
            appid="204360", procs=procs, read_environ=lambda pid: envs.get(pid, {})
        )
        self.assertEqual([w["pid"] for w in ws], [100, 200])
        txt = diag._format_summary_text(
            {
                "launcher_mode": "slr-bypass-flatpak",
                "steam_runtime": "~/.local/share/Steam/steamapps/common/SteamLinuxRuntime_4/_v2-entry-point",
                "wineservers": {"count": 2, "duplicate_warning": True, "instances": ws},
                "wine_sockets": [".wine-<uid>/server-1-2"],
                "steam": {"steam_root": "~/.local/share/Steam", "libraries": ["~/.local/share/Steam"]},
            }
        )
        self.assertIn("Steam runtime: ~/.local/share/Steam/steamapps/common/SteamLinuxRuntime_4/_v2-entry-point", txt)
        self.assertIn("Launcher mode: slr-bypass-flatpak", txt)
        self.assertIn("Wineservers: 2 (DUPLICATE WINESERVER!)", txt)
        self.assertIn("Steam libraries (1): ~/.local/share/Steam", txt)

    def test_build_bundle_includes_prefix_libraryfolders(self):
        with tempfile.TemporaryDirectory() as d:
            home = Path(d)
            pfx = home / ".local/share/Steam/steamapps/compatdata/204360/pfx"
            vdf = pfx / "drive_c/Program Files (x86)/Steam/steamapps/libraryfolders.vdf"
            vdf.parent.mkdir(parents=True)
            vdf.write_text(f'"LibraryFolders" {{ "0" {{ "path" "Z:{home}/.local/share/Steam" }} }}\n')
            out = home / "bundle.tar.gz"
            with mock.patch("wandlinux.diag.prefix.find_prefix", return_value=pfx):
                diag.build_bundle(out, appid="204360", home_dir=home, state_dir=home / "state")
            with tarfile.open(out, "r:gz") as tf:
                names = tf.getnames()
                self.assertIn("wandlinux-debug/prefix-libraryfolders.vdf", names)
                content = tf.extractfile("wandlinux-debug/prefix-libraryfolders.vdf").read().decode()
                self.assertNotIn(str(home), content)


class TestV124Diagnostics(unittest.TestCase):
    def test_collect_logs_with_meta_and_default_limit_20(self):
        with tempfile.TemporaryDirectory() as d:
            home = Path(d) / "home" / "gamer"
            sdir = home / ".local/state/wandlinux"
            sdir.mkdir(parents=True)
            for i in range(25):
                p = sdir / f"app-{i:02d}.log"
                p.write_text(f"line {i}\n", encoding="utf-8")
                os.utime(p, (2000 + i, 2000 + i))
            with mock.patch.object(
                diag, "_resolve_identity", return_value=("gamer", home, 1000)
            ):
                logs, meta = diag.collect_logs_with_meta(state_dir=sdir, home_dir=home)
            self.assertEqual(len(logs), 20)
            self.assertEqual(len(meta), 20)
            self.assertEqual(meta[0]["name"], "app-24.log")
            self.assertTrue(meta[0]["mtime_utc"].endswith("Z"))
            self.assertIn("size", meta[0])
            self.assertIn("truncated", meta[0])

    def test_collect_processes_captures_via_prefix_env(self):
        procs = [
            (500, 1, (r"Z:\Games\SomeGame.exe",)),
            (501, 1, ("/usr/bin/unrelated",)),
        ]
        envs = {
            500: {
                "WINEPREFIX": "/home/gamer/.local/share/Steam/steamapps/compatdata/99/pfx",
                "WINEDEBUG": "-all",
                "SECRET_VAR": "never-leak",
            },
            501: {"FOO": "bar"},
        }
        with mock.patch.object(
            diag, "_resolve_identity", return_value=("gamer", Path("/home/gamer"), 1000)
        ):
            out = diag.collect_processes(procs=procs, read_environ=lambda pid: envs[pid])
        self.assertIn("pid=500 ppid=1", out)
        self.assertIn("SomeGame.exe", out)
        self.assertIn("WINEDEBUG=-all", out)
        self.assertNotIn("pid=501", out)
        self.assertNotIn("never-leak", out)
        self.assertNotIn("gamer", out)

    def test_collect_userdata_safe_and_anonymized(self):
        with tempfile.TemporaryDirectory() as d:
            home = Path(d) / "home" / "gamer"
            ud = home / ".local/share/wandlinux/wemod-userdata"
            (ud / "games/logs/overlay").mkdir(parents=True)
            (ud / "games/crash").mkdir(parents=True)
            (ud / "weobs").mkdir(parents=True)
            (ud / "App/trainers").mkdir(parents=True)
            (ud / "Crashpad/reports").mkdir(parents=True)
            (ud / "Network").mkdir(parents=True)

            (ud / "games/logs/overlay/ov.log").write_text(
                f"path={home} token=tok_ov\n", encoding="utf-8"
            )
            (ud / "games/crash/crash.dmp").write_bytes(b"\x00\x01BINARY_DUMP")
            (ud / "games/crash/crash.txt").write_text("oops gamer\n", encoding="utf-8")
            (ud / "weobs/weobs.log").write_text("weobs ok\n", encoding="utf-8")
            (ud / "App/init.json").write_text(
                '{"version": "11.6.0", "token": "secret_init"}', encoding="utf-8"
            )
            (ud / "App/trainers/trainer1.dat").write_bytes(b"abc")
            (ud / "Crashpad/reports/r1.dmp").write_bytes(b"dumpdata")
            # Sensitive files that must never be collected
            (ud / "Preferences").write_text("prefs_secret", encoding="utf-8")
            (ud / "Local State").write_text("ls_secret", encoding="utf-8")
            (ud / "Network/Cookies").write_text("cookie_secret", encoding="utf-8")

            with mock.patch.object(
                diag, "_resolve_identity", return_value=("gamer", home, 1000)
            ):
                meta, files = diag.collect_userdata(home_dir=home)

            self.assertIn("wemod-userdata", meta)
            self.assertEqual(meta["wemod-userdata"]["crashpad_count"], 1)
            self.assertEqual(meta["wemod-userdata"]["trainer_count"], 1)
            self.assertEqual(len(meta["wemod-userdata"]["crash_files"]), 2)

            self.assertIn("wemod-logs/weobs/weobs.log", files)
            self.assertIn("wemod-logs/games/logs/overlay/ov.log", files)
            self.assertIn("wemod-logs/games/crash/crash.txt", files)
            self.assertIn("wemod-logs/App/init.json", files)
            self.assertNotIn("wemod-logs/games/crash/crash.dmp", files)
            for key, body in files.items():
                self.assertNotIn("gamer", body, key)
                self.assertNotIn("tok_ov", body, key)
                self.assertNotIn("secret_init", body, key)
                self.assertNotIn("prefs_secret", body, key)
                self.assertNotIn("cookie_secret", body, key)

    def test_collect_prefix_health_compat_mapping_and_temp(self):
        with tempfile.TemporaryDirectory() as d:
            home = Path(d) / "home" / "gamer"
            steam_root = home / ".local/share/Steam"
            (steam_root / "config").mkdir(parents=True)
            (steam_root / "config/config.vdf").write_text(
                '"InstallConfigStore" { "Software" { "Valve" { "Steam" { '
                '"Accounts" { "secretuser" { "SteamID" "7656119" } } '
                '"CompatToolMapping" { '
                '"0" { "name" "proton_experimental" "config" "" } '
                '"274190" { "name" "GE-Proton10-1" "config" "" } '
                '} } } } }\n',
                encoding="utf-8",
            )
            (steam_root / "steamapps").mkdir(parents=True)
            (steam_root / "steamapps/appmanifest_274190.acf").write_text(
                '"AppState" { "name" "Broforce" "installdir" "Broforce" "buildid" "1234" "StateFlags" "4" }\n',
                encoding="utf-8",
            )
            proton = steam_root / "steamapps/common/Proton 11.0"
            proton.mkdir(parents=True)
            (proton / "version").write_text("1700000000 proton-11.0\n", encoding="utf-8")
            (proton / "toolmanifest.vdf").write_text('"require_tool_appid" "4183110"\n', encoding="utf-8")

            pfx = steam_root / "steamapps/compatdata/274190/pfx"
            (pfx / "dosdevices").mkdir(parents=True)
            (pfx / "dosdevices/c:").symlink_to("../drive_c")
            roaming = pfx / "drive_c/users/steamuser/AppData/Roaming"
            roaming.mkdir(parents=True)
            (roaming / "WeMod").symlink_to(home / ".local/share/wandlinux/wemod-userdata")
            (pfx / "drive_c/windows/Microsoft.NET/Framework64/v4.0.30319").mkdir(parents=True)
            temp_dir = pfx / "drive_c/users/steamuser/AppData/Local/Temp"
            temp_dir.mkdir(parents=True)
            (temp_dir / "wemod-install.log").write_text(f"hello {home}\n", encoding="utf-8")
            (temp_dir / "unrelated.log").write_text("ignored body\n", encoding="utf-8")

            with mock.patch.object(
                diag, "_resolve_identity", return_value=("gamer", home, 1000)
            ):
                txt, syms = diag.collect_prefix_health(
                    "274190",
                    steam_root=steam_root,
                    focus_pfx=pfx,
                    focus_proton=proton,
                    home_dir=home,
                    steam_runtime=str(steam_root / "slr/_v2-entry-point"),
                )
            self.assertIn("274190: GE-Proton10-1", txt)
            self.assertIn("0: proton_experimental", txt)
            self.assertNotIn("7656119", txt)
            self.assertNotIn("secretuser", txt)
            self.assertIn("name: Broforce", txt)
            self.assertIn("c: -> ../drive_c", txt)
            self.assertIn("v4.0.30319", txt)
            self.assertIn("Temp tail: wemod-install.log", txt)
            self.assertNotIn("ignored body", txt)
            self.assertNotIn("gamer", txt)
            self.assertTrue(syms["WeMod"]["is_symlink"])
            self.assertTrue(syms["WeMod"]["broken"])

    def test_collect_crash_info_and_system_health_mocked(self):
        def fake_run(cmd, **_kwargs):
            if cmd[0] == "coredumpctl":
                return mock.Mock(
                    returncode=0,
                    stdout=(
                        "TIME PID UID GID SIG COREFILE EXE\n"
                        "Mon 100 1000 1000 SIGSEGV present /home/gamer/wine64-preloader\n"
                        "Mon 101 1000 1000 SIGABRT present /usr/bin/unrelated_app\n"
                    ),
                )
            if cmd[0] == "journalctl" and "--user" in cmd:
                return mock.Mock(
                    returncode=0,
                    stdout=(
                        "Dec 24 wemod segfault at 0\n"
                        "Dec 24 unrelated normal log\n"
                    ),
                )
            if cmd[0] == "journalctl" and "-k" in cmd:
                raise OSError("permission denied")
            return mock.Mock(returncode=0, stdout="Version: 1.0\n")

        with tempfile.TemporaryDirectory() as d:
            home = Path(d) / "home" / "gamer"
            home.mkdir(parents=True)
            with mock.patch.object(
                diag, "_resolve_identity", return_value=("gamer", home, 1000)
            ), mock.patch.object(diag.subprocess, "run", side_effect=fake_run):
                crash_txt, counts = diag.collect_crash_info(home_dir=home)
                sys_txt = diag.collect_system_health(home_dir=home)

            self.assertEqual(counts["coredump_hits"], 1)
            self.assertEqual(counts["user_journal_hits"], 1)
            self.assertEqual(counts["kernel_journal_hits"], 0)
            self.assertIn("wine64-preloader", crash_txt)
            self.assertNotIn("unrelated_app", crash_txt)
            self.assertIn("unavailable (permission/empty)", crash_txt)
            self.assertNotIn("gamer", crash_txt)
            self.assertIn("=== System Health ===", sys_txt)
            self.assertNotIn("gamer", sys_txt)

    def test_build_bundle_contains_new_members(self):
        with tempfile.TemporaryDirectory() as d:
            home = Path(d) / "home" / "gamer"
            sdir = home / ".local/state/wandlinux"
            sdir.mkdir(parents=True)
            (sdir / "decky-attach.log").write_text("attach ok\n", encoding="utf-8")
            out_path = Path(d) / "bundle.tar.gz"
            with mock.patch.object(
                diag, "_resolve_identity", return_value=("gamer", home, 1000)
            ), mock.patch.object(
                diag, "collect_x11_windows", return_value="X11 unavailable\n"
            ), mock.patch.object(
                diag, "collect_crash_info", return_value=("crash ok\n", {"coredump_hits": 0, "user_journal_hits": 0, "kernel_journal_hits": 0})
            ), mock.patch.object(
                diag, "collect_system_health", return_value="sys ok\n"
            ), mock.patch.object(
                diag.targets, "running_targets", return_value=[]
            ), mock.patch.object(
                diag.launch, "has_flatpak_protontricks", return_value=False
            ), mock.patch.object(
                diag.shutil, "which", return_value=None
            ):
                diag.build_bundle(out_path, home_dir=home, state_dir=sdir)
            with tarfile.open(out_path, "r:gz") as tf:
                names = tf.getnames()
                for expected in (
                    "wandlinux-debug/prefix-health.txt",
                    "wandlinux-debug/system-health.txt",
                    "wandlinux-debug/crash-info.txt",
                    "wandlinux-debug/summary.json",
                    "wandlinux-debug/summary.txt",
                ):
                    self.assertIn(expected, names)
                summary_txt = tf.extractfile("wandlinux-debug/summary.txt").read().decode()
                self.assertIn("Crash hints:", summary_txt)
                self.assertIn("Logs (1):", summary_txt)


if __name__ == "__main__":
    unittest.main()
