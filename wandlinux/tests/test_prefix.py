import tempfile
import unittest
from pathlib import Path

from wandlinux import prefix

VDF = r'''"libraryfolders"
{
	"0"
	{
		"path"		"/home/u/.local/share/Steam"
		"apps" { "1868140" "1" }
	}
	"1"
	{
		"path"		"D:\\SteamLibrary"
	}
	"2"
	{
		"path"		"/mnt/games/Steam Library"
	}
}
'''


class PrefixTests(unittest.TestCase):
    def test_parse_vdf(self):
        self.assertEqual(
            prefix.parse_libraryfolders(VDF),
            [Path("/home/u/.local/share/Steam"), Path("D:\\SteamLibrary"),
             Path("/mnt/games/Steam Library")],
        )

    def test_find_and_env(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            lib = root / "lib2"
            (root / "steamapps").mkdir()
            (root / "steamapps/libraryfolders.vdf").write_text(
                f'"libraryfolders" {{ "1" {{ "path" "{lib}" }} }}'
            )
            cd = lib / "steamapps/compatdata/42"
            (cd / "pfx").mkdir(parents=True)
            (cd / "version").write_text("x")
            self.assertEqual(prefix.find_prefix(42, root), cd / "pfx")
            self.assertEqual(
                prefix.from_steam_env({"STEAM_COMPAT_DATA_PATH": str(cd)}),
                ("42", cd / "pfx"),
            )
            with self.assertRaises(prefix.PrefixError):
                prefix.find_prefix(43, root)
            with self.assertRaises(prefix.PrefixError):
                prefix.from_steam_env({})


if __name__ == "__main__":
    unittest.main()


class NonSteamPrefixTests(unittest.TestCase):
    def test_resolve_direct_and_pfx_child(self):
        import tempfile
        from pathlib import Path

        with tempfile.TemporaryDirectory() as t:
            direct = Path(t) / "default"
            (direct / "drive_c").mkdir(parents=True)
            self.assertEqual(prefix.resolve_wine_prefix(direct), direct)
            nested = Path(t) / "cd"
            (nested / "pfx/drive_c").mkdir(parents=True)
            self.assertEqual(prefix.resolve_wine_prefix(nested), nested / "pfx")
            with self.assertRaises(prefix.PrefixError):
                prefix.resolve_wine_prefix(Path(t) / "nope")

    def test_proton_for_prefix_reads_config_info(self):
        import tempfile
        from pathlib import Path

        with tempfile.TemporaryDirectory() as t:
            proton = Path(t) / "Proton X"
            (proton / "files/share/fonts").mkdir(parents=True)
            pfx = Path(t) / "default"
            (pfx / "drive_c").mkdir(parents=True)
            (pfx / "config_info").write_text(f"v1\n{proton}/files/share/fonts/\n")
            self.assertEqual(prefix.proton_for_prefix(pfx), proton)
            (pfx / "config_info").write_text("v1\n")
            self.assertIsNone(prefix.proton_for_prefix(pfx))


def _write_proc_entry(proc_root: Path, pid: int, environ: dict[str, str], argv: list[str]):
    d = proc_root / str(pid)
    d.mkdir(parents=True, exist_ok=True)
    (d / "environ").write_bytes(
        b"".join(k.encode() + b"=" + v.encode() + b"\0" for k, v in environ.items())
    )
    (d / "cmdline").write_bytes(b"\0".join(a.encode() for a in argv) + b"\0")


class ProtonResolutionTests(unittest.TestCase):
    def test_running_game_steam_compat_tool_paths_and_prefers_game_exe(self):
        with tempfile.TemporaryDirectory() as t:
            root = Path(t)
            proc = root / "proc"
            runtime = root / "SteamLinuxRuntime_sniper"
            runtime.mkdir()
            helper_proton = root / "Proton-Old"
            (helper_proton / "files").mkdir(parents=True)
            game_proton = root / "Proton - Experimental"
            (game_proton / "files").mkdir(parents=True)

            # Ignored processes (protontricks, srt-bwrap, pv-adverb, srt-launcher-service)
            _write_proc_entry(
                proc,
                10,
                {"SteamAppId": "42", "STEAM_COMPAT_TOOL_PATHS": str(helper_proton)},
                ["protontricks-launch", "--appid", "42"],
            )
            _write_proc_entry(
                proc,
                11,
                {"SteamAppId": "42", "STEAM_COMPAT_TOOL_PATHS": str(helper_proton)},
                ["/usr/bin/srt-bwrap", "--args", "1"],
            )
            _write_proc_entry(
                proc,
                12,
                {"SteamAppId": "42", "STEAM_COMPAT_TOOL_PATHS": str(helper_proton)},
                ["/usr/bin/pv-adverb", "--"],
            )
            _write_proc_entry(
                proc,
                13,
                {"SteamAppId": "42", "STEAM_COMPAT_TOOL_PATHS": str(helper_proton)},
                ["/usr/bin/x86_64-linux-gnu-srt-launcher-service"],
            )
            # Helper exe (should be lower priority than game exe)
            _write_proc_entry(
                proc,
                20,
                {"SteamAppId": "42", "STEAM_COMPAT_TOOL_PATHS": str(helper_proton)},
                ["explorer.exe"],
            )
            # Game exe with runtime first, then real Proton
            _write_proc_entry(
                proc,
                21,
                {
                    "SteamAppId": "42",
                    "STEAM_COMPAT_TOOL_PATHS": f"{runtime}:{game_proton}",
                },
                ["Z:\\games\\MyGame.exe"],
            )

            self.assertEqual(
                prefix.proton_for_running_game(appid=42, proc_root=proc),
                game_proton,
            )

    def test_running_game_protonpath_and_argv_proton_by_prefix(self):
        with tempfile.TemporaryDirectory() as t:
            root = Path(t)
            proc = root / "proc"
            p1 = root / "GE-Proton9-20"
            p1.mkdir()
            pfx1 = root / "compatdata/100/pfx"
            _write_proc_entry(
                proc,
                100,
                {"STEAM_COMPAT_DATA_PATH": str(pfx1.parent), "PROTONPATH": str(p1)},
                ["Game.exe"],
            )
            self.assertEqual(
                prefix.proton_for_running_game(wine_prefix=pfx1, proc_root=proc),
                p1,
            )

            p2 = root / "Proton 9.0"
            p2.mkdir()
            (p2 / "proton").write_text("#!/bin/sh\n")
            pfx2 = root / "umu/pfx"
            _write_proc_entry(
                proc,
                101,
                {"WINEPREFIX": str(pfx2)},
                ["python3", str(p2 / "proton"), "waitforexitandrun", "Game.exe"],
            )
            self.assertEqual(
                prefix.proton_for_running_game(wine_prefix=pfx2, proc_root=proc),
                p2,
            )

    def test_steam_config_override_default_custom_and_official(self):
        with tempfile.TemporaryDirectory() as t:
            root = Path(t)
            (root / "config").mkdir()
            custom_dir = root / "compatibilitytools.d" / "ge-folder"
            custom_dir.mkdir(parents=True)
            (custom_dir / "compatibilitytool.vdf").write_text(
                '"compatibilitytools"\n{\n  "compat_tools"\n  {\n'
                '    "GE-Proton9-20"\n    {\n      "display_name" "GE-Proton9-20"\n    }\n'
                "  }\n}\n"
            )
            common = root / "steamapps/common"
            exp = common / "Proton - Experimental"
            exp.mkdir(parents=True)
            p9 = common / "Proton 9.0"
            p9.mkdir(parents=True)

            (root / "config/config.vdf").write_text(
                '"InstallConfigStore"\n{\n  "Software"\n  {\n    "Valve"\n    {\n      "Steam"\n      {\n'
                '        "CompatToolMapping"\n        {\n'
                '          "0"\n          {\n            "name" "proton_experimental"\n          }\n'
                '          "100"\n          {\n            "name" "GE-Proton9-20"\n          }\n'
                '          "200"\n          {\n            "name" "proton_9"\n          }\n'
                '          "300"\n          {\n            "name" ""\n          }\n'
                "        }\n      }\n    }\n  }\n}\n"
            )

            self.assertEqual(prefix.proton_from_steam_config(100, root), custom_dir)
            self.assertEqual(prefix.proton_from_steam_config(200, root), p9)
            self.assertEqual(prefix.proton_from_steam_config(300, root), exp)
            self.assertEqual(prefix.proton_from_steam_config(999, root), exp)

    def test_proton_display_name(self):
        with tempfile.TemporaryDirectory() as t:
            root = Path(t)
            custom = root / "custom-folder"
            custom.mkdir()
            (custom / "compatibilitytool.vdf").write_text(
                '"compatibilitytools" { "compat_tools" { "k" { "display_name" "GE-Proton9-20 (Custom)" } } }'
            )
            self.assertEqual(
                prefix.proton_display_name(custom), "GE-Proton9-20 (Custom)"
            )

            steamapps = root / "steamapps"
            official = steamapps / "common" / "Proton - Experimental"
            official.mkdir(parents=True)
            (steamapps / "appmanifest_1493710.acf").write_text(
                '"AppState"\n{\n  "name" "Proton Experimental"\n  "installdir" "Proton - Experimental"\n}\n'
            )
            self.assertEqual(
                prefix.proton_display_name(official), "Proton Experimental"
            )

            plain = root / "Proton 11.0"
            plain.mkdir()
            self.assertEqual(prefix.proton_display_name(plain), "Proton 11.0")

    def test_resolve_proton_priority(self):
        with tempfile.TemporaryDirectory() as t:
            root = Path(t)
            proc = root / "proc"
            p_live = root / "LiveProton"
            (p_live / "files").mkdir(parents=True)
            p_cfg = root / "steamapps/common/Proton - Experimental"
            p_cfg.mkdir(parents=True)
            p_pfx = root / "PrefixProton"
            (p_pfx / "files/share/fonts").mkdir(parents=True)

            (root / "config").mkdir()
            (root / "config/config.vdf").write_text(
                '"CompatToolMapping" { "0" { "name" "proton_experimental" } }'
            )
            pfx = root / "steamapps/compatdata/42/pfx"
            (pfx / "drive_c").mkdir(parents=True)
            (pfx / "config_info").write_text(f"v1\n{p_pfx}/files/share/fonts/\n")

            # Fallback to config_info when no config.vdf / proc
            self.assertEqual(
                prefix.resolve_proton(appid="42", wine_prefix=pfx, steam_root=root / "missing", proc_root=proc),
                p_pfx,
            )
            # Steam config beats config_info
            self.assertEqual(
                prefix.resolve_proton(appid="42", wine_prefix=pfx, steam_root=root, proc_root=proc),
                p_cfg,
            )
            # Live running game beats Steam config
            _write_proc_entry(
                proc,
                55,
                {"SteamAppId": "42", "STEAM_COMPAT_TOOL_PATHS": str(p_live)},
                ["Game.exe"],
            )
            self.assertEqual(
                prefix.resolve_proton(appid="42", wine_prefix=pfx, steam_root=root, proc_root=proc),
                p_live,
            )
