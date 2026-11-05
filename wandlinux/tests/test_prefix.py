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
