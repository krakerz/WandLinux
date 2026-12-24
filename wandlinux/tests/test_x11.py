import ctypes
import os
import unittest
from dataclasses import dataclass, field
from unittest import mock

from wandlinux import x11


@dataclass
class FakeWindow:
    wid: int
    width: int = 1280
    height: int = 800
    map_state: int = 2
    override_redirect: int = 0
    props: dict[str, tuple[int, list[int] | bytes]] = field(default_factory=dict)


class FakeX11:
    """In-memory mock of libX11.so.6 that exercises ctypes struct/pointer marshaling."""

    def __init__(self, windows: list[FakeWindow]):
        self.windows = {w.wid: w for w in windows}
        self._order = [w.wid for w in windows]
        self._atoms = {
            "_NET_WM_PID": 101,
            "STEAM_GAME": 102,
            "WM_STATE": 103,
            "WM_CLASS": 104,
        }
        self._atom_names = {v: k for k, v in self._atoms.items()}
        self._allocs: list[object] = []
        self.freed = 0
        self.closed = 0
        self.open_returns = 0x1234
        self.calls: list[tuple] = []

    def XOpenDisplay(self, _name):
        return self.open_returns

    def XCloseDisplay(self, disp):
        self.closed += 1
        return 0

    def XSetErrorHandler(self, handler):
        return 0

    def XDefaultRootWindow(self, disp):
        return 1

    def XInternAtom(self, disp, name, only_if_exists):
        key = name.decode("utf-8")
        if key not in self._atoms:
            self._atoms[key] = 200 + len(self._atoms)
            self._atom_names[self._atoms[key]] = key
        return self._atoms[key]

    def XQueryTree(self, disp, root, root_ret, parent_ret, children_ptr, nchildren):
        count = len(self._order)
        nchildren._obj.value = count
        if count:
            arr = (ctypes.c_ulong * count)(*self._order)
            self._allocs.append(arr)
            ptr = ctypes.cast(arr, ctypes.POINTER(ctypes.c_ulong))
            ctypes.memmove(children_ptr, ctypes.byref(ptr), ctypes.sizeof(ctypes.c_void_p))
        return 1

    def XGetWindowAttributes(self, disp, win, attrs_ptr):
        w = self.windows.get(win)
        if w is None:
            return 0
        attrs = attrs_ptr._obj
        attrs.width = w.width
        attrs.height = w.height
        attrs.map_state = w.map_state
        attrs.override_redirect = w.override_redirect
        return 1

    def XGetWindowProperty(
        self,
        disp,
        win,
        prop_atom,
        offset,
        length,
        delete,
        req_type,
        actual_type,
        actual_format,
        nitems,
        bytes_after,
        prop_ptr,
    ):
        w = self.windows.get(win)
        name = self._atom_names.get(prop_atom)
        if w is None or name not in w.props:
            actual_type._obj.value = 0
            actual_format._obj.value = 0
            nitems._obj.value = 0
            bytes_after._obj.value = 0
            return 0
        prop_type, values = w.props[name]
        actual_type._obj.value = prop_type
        bytes_after._obj.value = 0
        if isinstance(values, (bytes, bytearray)):
            raw = bytes(values)
            actual_format._obj.value = 8
            nitems._obj.value = len(raw)
            buf = ctypes.create_string_buffer(raw, max(1, len(raw)))
            self._allocs.append(buf)
            addr = ctypes.c_void_p(ctypes.addressof(buf))
        else:
            actual_format._obj.value = 32
            nitems._obj.value = len(values)
            arr = (ctypes.c_ulong * len(values))(*values)
            self._allocs.append(arr)
            addr = ctypes.c_void_p(ctypes.addressof(arr))
        ctypes.memmove(prop_ptr, ctypes.byref(addr), ctypes.sizeof(ctypes.c_void_p))
        return 0

    def XChangeProperty(self, disp, win, prop_atom, prop_type, fmt, mode, data, nelements):
        name = self._atom_names[prop_atom]
        arr = ctypes.cast(data, ctypes.POINTER(ctypes.c_ulong))
        values = [int(arr[i]) for i in range(nelements)]
        self.windows[win].props[name] = (prop_type, values)
        self.calls.append(("XChangeProperty", win, name, prop_type, fmt, mode, values))
        return 1

    def XResizeWindow(self, disp, win, width, height):
        self.calls.append(("XResizeWindow", win, width, height))
        return 1

    def XMapRaised(self, disp, win):
        self.calls.append(("XMapRaised", win))
        return 1

    def XSync(self, disp, discard):
        self.calls.append(("XSync", discard))
        return 0

    def XFree(self, ptr):
        self.freed += 1
        return 0


class X11Helpers(unittest.TestCase):
    def test_noop_when_display_unset(self):
        with mock.patch.dict("os.environ", {}, clear=True):
            self.assertEqual(x11.tag_wemod_windows(1091500, [100]), 0)
            self.assertEqual(x11.restore_iconic_game_windows(1091500, [100]), 0)
            self.assertEqual(x11.sync_gamescope_windows(1091500, [100]), (0, 0))

    def test_noop_when_libx11_missing(self):
        with mock.patch.dict("os.environ", {"DISPLAY": ":1"}, clear=False), mock.patch(
            "wandlinux.x11.ctypes.CDLL", side_effect=OSError("missing")
        ):
            self.assertEqual(x11.tag_wemod_windows(1091500, [100]), 0)
            self.assertEqual(x11.restore_iconic_game_windows(1091500, [100]), 0)

    def test_noop_when_open_display_fails(self):
        fake = FakeX11([])
        fake.open_returns = 0
        with mock.patch("wandlinux.x11._load_x11", return_value=fake):
            self.assertEqual(x11.tag_wemod_windows(1091500, [100], display=":1"), 0)
            self.assertEqual(x11.restore_iconic_game_windows(1091500, [100], display=":1"), 0)
        self.assertEqual(fake.closed, 0)

    def test_tag_wemod_windows_only_tags_untagged_mapped_wemod_windows(self):
        w_wemod_untagged = FakeWindow(
            10,
            props={"_NET_WM_PID": (x11.XA_CARDINAL, [200])},
        )
        w_wemod_already_tagged = FakeWindow(
            11,
            props={
                "_NET_WM_PID": (x11.XA_CARDINAL, [201]),
                "STEAM_GAME": (x11.XA_CARDINAL, [1091500]),
            },
        )
        w_wemod_unmapped = FakeWindow(
            12,
            map_state=0,
            props={"_NET_WM_PID": (x11.XA_CARDINAL, [200])},
        )
        w_wemod_override = FakeWindow(
            13,
            override_redirect=1,
            props={"_NET_WM_PID": (x11.XA_CARDINAL, [200])},
        )
        w_other_pid = FakeWindow(
            14,
            props={"_NET_WM_PID": (x11.XA_CARDINAL, [999])},
        )
        fake = FakeX11(
            [
                w_wemod_untagged,
                w_wemod_already_tagged,
                w_wemod_unmapped,
                w_wemod_override,
                w_other_pid,
            ]
        )

        with mock.patch("wandlinux.x11._load_x11", return_value=fake):
            tagged = x11.tag_wemod_windows(1091500, [200, 201], display=":1")

        self.assertEqual(tagged, 1)
        self.assertEqual(w_wemod_untagged.props["STEAM_GAME"], (x11.XA_CARDINAL, [1091500]))
        self.assertNotIn("STEAM_GAME", w_wemod_unmapped.props)
        self.assertNotIn("STEAM_GAME", w_wemod_override.props)
        self.assertNotIn("STEAM_GAME", w_other_pid.props)
        self.assertEqual(fake.closed, 1)
        self.assertGreater(fake.freed, 0)

    def test_restore_iconic_game_windows_filters_and_nudges(self):
        w_game_iconic = FakeWindow(
            20,
            width=1280,
            height=800,
            props={
                "_NET_WM_PID": (x11.XA_CARDINAL, [100]),
                "STEAM_GAME": (x11.XA_CARDINAL, [1091500]),
                "WM_STATE": (103, [x11.ICONIC_STATE, 0]),
            },
        )
        w_game_normal = FakeWindow(
            21,
            width=1280,
            height=800,
            props={
                "_NET_WM_PID": (x11.XA_CARDINAL, [100]),
                "STEAM_GAME": (x11.XA_CARDINAL, [1091500]),
                "WM_STATE": (103, [x11.NORMAL_STATE, 0]),
            },
        )
        w_wemod_iconic = FakeWindow(
            22,
            width=1024,
            height=700,
            props={
                "_NET_WM_PID": (x11.XA_CARDINAL, [200]),
                "STEAM_GAME": (x11.XA_CARDINAL, [1091500]),
                "WM_STATE": (103, [x11.ICONIC_STATE, 0]),
            },
        )
        w_tiny_iconic = FakeWindow(
            23,
            width=160,
            height=31,
            props={
                "_NET_WM_PID": (x11.XA_CARDINAL, [100]),
                "STEAM_GAME": (x11.XA_CARDINAL, [1091500]),
                "WM_STATE": (103, [x11.ICONIC_STATE, 0]),
            },
        )
        w_other_game = FakeWindow(
            24,
            width=1280,
            height=800,
            props={
                "_NET_WM_PID": (x11.XA_CARDINAL, [100]),
                "STEAM_GAME": (x11.XA_CARDINAL, [999999]),
                "WM_STATE": (103, [x11.ICONIC_STATE, 0]),
            },
        )
        fake = FakeX11(
            [w_game_iconic, w_game_normal, w_wemod_iconic, w_tiny_iconic, w_other_game]
        )
        sleeps: list[float] = []

        with mock.patch("wandlinux.x11._load_x11", return_value=fake):
            restored = x11.restore_iconic_game_windows(
                1091500,
                wemod_pids=[200],
                display=":1",
                sleep=sleeps.append,
            )

        self.assertEqual(restored, 1)
        self.assertEqual(w_game_iconic.props["WM_STATE"][1], [x11.NORMAL_STATE, 0])
        self.assertEqual(sleeps, [0.05])
        self.assertEqual(
            fake.calls,
            [
                ("XChangeProperty", 20, "WM_STATE", 103, 32, 0, [1, 0]),
                ("XResizeWindow", 20, 1279, 800),
                ("XSync", 0),
                ("XResizeWindow", 20, 1280, 800),
                ("XMapRaised", 20),
                ("XSync", 0),
            ],
        )
        self.assertEqual(fake.closed, 1)
        self.assertGreater(fake.freed, 0)

    def test_sync_gamescope_windows_skips_non_numeric_appid(self):
        with mock.patch("wandlinux.x11.tag_wemod_windows") as tag, mock.patch(
            "wandlinux.x11.restore_iconic_game_windows"
        ) as restore:
            self.assertEqual(x11.sync_gamescope_windows("umu-1234", [200], display=":1"), (0, 0))
        tag.assert_not_called()
        restore.assert_not_called()

    def test_sync_gamescope_windows_catches_unexpected_errors(self):
        with mock.patch("wandlinux.x11.tag_wemod_windows", side_effect=RuntimeError("boom")):
            self.assertEqual(x11.sync_gamescope_windows(42, [200], display=":1"), (0, 0))

    def test_screen_size_returns_root_dimensions(self):
        root = FakeWindow(wid=1, width=1280, height=800)
        fake = FakeX11([root])
        with mock.patch("wandlinux.x11._load_x11", return_value=fake):
            self.assertEqual(x11.screen_size(display=":1"), (1280, 800))
        self.assertEqual(fake.closed, 1)

    def test_tag_wemod_windows_matches_wm_class_and_steam_app_fallback(self):
        xa_string = 31
        w_wemod_ns = FakeWindow(
            30,
            props={
                "_NET_WM_PID": (x11.XA_CARDINAL, [777]),
                "WM_CLASS": (xa_string, b"wemod.exe\x00WeMod.exe\x00"),
            },
        )
        w_wand_ns = FakeWindow(
            31,
            props={
                "_NET_WM_PID": (x11.XA_CARDINAL, [778]),
                "WM_CLASS": (xa_string, b"wand.exe\x00Wand.exe\x00"),
            },
        )
        w_steam_app_large = FakeWindow(
            32,
            width=1024,
            height=700,
            props={
                "_NET_WM_PID": (x11.XA_CARDINAL, [779]),
                "WM_CLASS": (xa_string, b"steam_app_204360\x00steam_app_204360\x00"),
            },
        )
        w_steam_app_tiny = FakeWindow(
            33,
            width=150,
            height=150,
            props={
                "_NET_WM_PID": (x11.XA_CARDINAL, [780]),
                "WM_CLASS": (xa_string, b"steam_app_204360\x00steam_app_204360\x00"),
            },
        )
        w_steam_app_already = FakeWindow(
            34,
            width=1280,
            height=800,
            props={
                "_NET_WM_PID": (x11.XA_CARDINAL, [781]),
                "WM_CLASS": (xa_string, b"steam_app_204360\x00steam_app_204360\x00"),
                "STEAM_GAME": (x11.XA_CARDINAL, [204360]),
            },
        )
        w_other = FakeWindow(
            35,
            width=1280,
            height=800,
            props={
                "_NET_WM_PID": (x11.XA_CARDINAL, [782]),
                "WM_CLASS": (xa_string, b"steam_app_999999\x00steam_app_999999\x00"),
            },
        )
        fake = FakeX11(
            [
                w_wemod_ns,
                w_wand_ns,
                w_steam_app_large,
                w_steam_app_tiny,
                w_steam_app_already,
                w_other,
            ]
        )

        with mock.patch("wandlinux.x11._load_x11", return_value=fake):
            tagged = x11.tag_wemod_windows(204360, [200], display=":1")

        self.assertEqual(tagged, 3)
        self.assertEqual(w_wemod_ns.props["STEAM_GAME"], (x11.XA_CARDINAL, [204360]))
        self.assertEqual(w_wand_ns.props["STEAM_GAME"], (x11.XA_CARDINAL, [204360]))
        self.assertEqual(w_steam_app_large.props["STEAM_GAME"], (x11.XA_CARDINAL, [204360]))
        self.assertNotIn("STEAM_GAME", w_steam_app_tiny.props)
        self.assertNotIn("STEAM_GAME", w_other.props)
        self.assertEqual(fake.closed, 1)
        self.assertGreater(fake.freed, 0)

    def test_tag_wemod_windows_empty_pids_respects_allow_class_only(self):
        w_wemod = FakeWindow(
            40,
            props={"WM_CLASS": (31, b"wemod.exe\x00WeMod.exe\x00")},
        )
        fake = FakeX11([w_wemod])
        with mock.patch("wandlinux.x11._load_x11", return_value=fake):
            self.assertEqual(x11.tag_wemod_windows(204360, [], display=":1"), 0)
            self.assertEqual(
                x11.tag_wemod_windows(204360, [], display=":1", allow_class_only=True),
                1,
            )
        self.assertEqual(w_wemod.props["STEAM_GAME"], (x11.XA_CARDINAL, [204360]))

    def test_screen_size_returns_none_when_unavailable(self):
        with mock.patch.dict("os.environ", {}, clear=True):
            self.assertIsNone(x11.screen_size())

        fake = FakeX11([])
        fake.open_returns = 0
        with mock.patch("wandlinux.x11._load_x11", return_value=fake):
            self.assertIsNone(x11.screen_size(display=":1"))
        self.assertEqual(fake.closed, 0)

        fake_no_root = FakeX11([])
        with mock.patch("wandlinux.x11._load_x11", return_value=fake_no_root):
            self.assertIsNone(x11.screen_size(display=":1"))
        self.assertEqual(fake_no_root.closed, 1)


if __name__ == "__main__":
    unittest.main()
