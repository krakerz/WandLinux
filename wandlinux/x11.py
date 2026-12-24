"""Gamescope X11 window tagging and IconicState restore via libX11.so.6.

Pure stdlib ``ctypes`` wrapper with no external dependencies. Every X11
function declares explicit ``argtypes`` and ``restype`` to avoid 64-bit
pointer truncation, and every entry point degrades to a silent no-op if
``libX11.so.6`` is unavailable or ``DISPLAY`` cannot be opened.
"""

from __future__ import annotations

import ctypes
import os
import time
from collections.abc import Iterable

XA_CARDINAL = 6
ANY_PROPERTY_TYPE = 0
PROP_MODE_REPLACE = 0
NORMAL_STATE = 1
ICONIC_STATE = 3
MIN_GAME_WINDOW_SIZE = 200
WEMOD_WM_CLASSES = frozenset({"wemod.exe", "wand.exe", "wemod", "wand"})

_XERROR_CB = ctypes.CFUNCTYPE(ctypes.c_int, ctypes.c_void_p, ctypes.c_void_p)
_IGNORE_XERROR = _XERROR_CB(lambda _disp, _err: 0)


class XWindowAttributes(ctypes.Structure):
    """Subset-compatible ctypes mirror of Xlib's ``XWindowAttributes``."""

    _fields_ = [
        ("x", ctypes.c_int),
        ("y", ctypes.c_int),
        ("width", ctypes.c_int),
        ("height", ctypes.c_int),
        ("border_width", ctypes.c_int),
        ("depth", ctypes.c_int),
        ("visual", ctypes.c_void_p),
        ("root", ctypes.c_ulong),
        ("c_class", ctypes.c_int),
        ("bit_gravity", ctypes.c_int),
        ("win_gravity", ctypes.c_int),
        ("backing_store", ctypes.c_int),
        ("backing_planes", ctypes.c_ulong),
        ("backing_pixel", ctypes.c_ulong),
        ("save_under", ctypes.c_int),
        ("colormap", ctypes.c_ulong),
        ("map_installed", ctypes.c_int),
        ("map_state", ctypes.c_int),
        ("all_event_masks", ctypes.c_long),
        ("your_event_mask", ctypes.c_long),
        ("do_not_propagate_mask", ctypes.c_long),
        ("override_redirect", ctypes.c_int),
        ("screen", ctypes.c_void_p),
    ]


def _load_x11() -> ctypes.CDLL | None:
    """Load ``libX11.so.6`` and bind argument/return types, or return None."""
    try:
        lib = ctypes.CDLL("libX11.so.6")
    except OSError:
        return None

    lib.XOpenDisplay.argtypes = [ctypes.c_char_p]
    lib.XOpenDisplay.restype = ctypes.c_void_p

    lib.XCloseDisplay.argtypes = [ctypes.c_void_p]
    lib.XCloseDisplay.restype = ctypes.c_int

    lib.XDefaultRootWindow.argtypes = [ctypes.c_void_p]
    lib.XDefaultRootWindow.restype = ctypes.c_ulong

    lib.XInternAtom.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_int]
    lib.XInternAtom.restype = ctypes.c_ulong

    lib.XQueryTree.argtypes = [
        ctypes.c_void_p,
        ctypes.c_ulong,
        ctypes.POINTER(ctypes.c_ulong),
        ctypes.POINTER(ctypes.c_ulong),
        ctypes.POINTER(ctypes.POINTER(ctypes.c_ulong)),
        ctypes.POINTER(ctypes.c_uint),
    ]
    lib.XQueryTree.restype = ctypes.c_int

    lib.XGetWindowAttributes.argtypes = [
        ctypes.c_void_p,
        ctypes.c_ulong,
        ctypes.POINTER(XWindowAttributes),
    ]
    lib.XGetWindowAttributes.restype = ctypes.c_int

    lib.XGetWindowProperty.argtypes = [
        ctypes.c_void_p,
        ctypes.c_ulong,
        ctypes.c_ulong,
        ctypes.c_long,
        ctypes.c_long,
        ctypes.c_int,
        ctypes.c_ulong,
        ctypes.POINTER(ctypes.c_ulong),
        ctypes.POINTER(ctypes.c_int),
        ctypes.POINTER(ctypes.c_ulong),
        ctypes.POINTER(ctypes.c_ulong),
        ctypes.POINTER(ctypes.c_void_p),
    ]
    lib.XGetWindowProperty.restype = ctypes.c_int

    lib.XChangeProperty.argtypes = [
        ctypes.c_void_p,
        ctypes.c_ulong,
        ctypes.c_ulong,
        ctypes.c_ulong,
        ctypes.c_int,
        ctypes.c_int,
        ctypes.c_void_p,
        ctypes.c_int,
    ]
    lib.XChangeProperty.restype = ctypes.c_int

    lib.XResizeWindow.argtypes = [
        ctypes.c_void_p,
        ctypes.c_ulong,
        ctypes.c_uint,
        ctypes.c_uint,
    ]
    lib.XResizeWindow.restype = ctypes.c_int

    lib.XMapRaised.argtypes = [ctypes.c_void_p, ctypes.c_ulong]
    lib.XMapRaised.restype = ctypes.c_int

    lib.XSync.argtypes = [ctypes.c_void_p, ctypes.c_int]
    lib.XSync.restype = ctypes.c_int

    lib.XFree.argtypes = [ctypes.c_void_p]
    lib.XFree.restype = ctypes.c_int

    lib.XSetErrorHandler.argtypes = [ctypes.c_void_p]
    lib.XSetErrorHandler.restype = ctypes.c_void_p

    return lib


def _open_display(display: str | None) -> tuple[ctypes.CDLL, int] | None:
    """Open the X11 display if configured and libX11 is available."""
    disp_name = os.environ.get("DISPLAY", "") if display is None else display
    if not disp_name:
        return None
    lib = _load_x11()
    if lib is None:
        return None
    disp = lib.XOpenDisplay(disp_name.encode("utf-8"))
    if not disp:
        return None
    return lib, disp


def _top_level_windows(lib: ctypes.CDLL, disp: int) -> list[int]:
    """Return all top-level child windows of the default root window."""
    root = lib.XDefaultRootWindow(disp)
    root_ret = ctypes.c_ulong()
    parent_ret = ctypes.c_ulong()
    children_ptr = ctypes.POINTER(ctypes.c_ulong)()
    nchildren = ctypes.c_uint()
    status = lib.XQueryTree(
        disp,
        root,
        ctypes.byref(root_ret),
        ctypes.byref(parent_ret),
        ctypes.byref(children_ptr),
        ctypes.byref(nchildren),
    )
    try:
        if not status or not children_ptr or nchildren.value == 0:
            return []
        return [int(children_ptr[i]) for i in range(nchildren.value)]
    finally:
        if children_ptr:
            lib.XFree(children_ptr)


def _get_cardinal_prop(lib: ctypes.CDLL, disp: int, win: int, prop_atom: int) -> int | None:
    """Read the first 32-bit value of a window property, or None if absent."""
    actual_type = ctypes.c_ulong()
    actual_format = ctypes.c_int()
    nitems = ctypes.c_ulong()
    bytes_after = ctypes.c_ulong()
    prop_ptr = ctypes.c_void_p()
    status = lib.XGetWindowProperty(
        disp,
        win,
        prop_atom,
        0,
        2,
        0,
        ANY_PROPERTY_TYPE,
        ctypes.byref(actual_type),
        ctypes.byref(actual_format),
        ctypes.byref(nitems),
        ctypes.byref(bytes_after),
        ctypes.byref(prop_ptr),
    )
    try:
        if status != 0 or not prop_ptr.value or actual_format.value != 32 or nitems.value < 1:
            return None
        arr = ctypes.cast(prop_ptr.value, ctypes.POINTER(ctypes.c_ulong))
        return int(arr[0])
    finally:
        if prop_ptr.value:
            lib.XFree(prop_ptr)


def _get_string_list_prop(
    lib: ctypes.CDLL, disp: int, win: int, prop_atom: int
) -> tuple[str, ...]:
    """Read a null-separated 8-bit window property (e.g. ``WM_CLASS``)."""
    actual_type = ctypes.c_ulong()
    actual_format = ctypes.c_int()
    nitems = ctypes.c_ulong()
    bytes_after = ctypes.c_ulong()
    prop_ptr = ctypes.c_void_p()
    status = lib.XGetWindowProperty(
        disp,
        win,
        prop_atom,
        0,
        256,
        0,
        ANY_PROPERTY_TYPE,
        ctypes.byref(actual_type),
        ctypes.byref(actual_format),
        ctypes.byref(nitems),
        ctypes.byref(bytes_after),
        ctypes.byref(prop_ptr),
    )
    try:
        if status != 0 or not prop_ptr.value or actual_format.value != 8 or nitems.value < 1:
            return ()
        raw = ctypes.string_at(prop_ptr.value, nitems.value)
        return tuple(
            s
            for part in raw.split(b"\x00")
            if (s := part.decode("utf-8", errors="replace").strip().lower())
        )
    finally:
        if prop_ptr.value:
            lib.XFree(prop_ptr)


def tag_wemod_windows(
    appid: int,
    wemod_pids: Iterable[int],
    display: str | None = None,
    *,
    allow_class_only: bool = False,
) -> int:
    """Tag mapped top-level WeMod windows with ``STEAM_GAME = appid``."""
    pid_set = set(wemod_pids)
    if not pid_set and not allow_class_only:
        return 0
    opened = _open_display(display)
    if opened is None:
        return 0
    lib, disp = opened
    prev_handler = lib.XSetErrorHandler(_IGNORE_XERROR)
    tagged = 0
    steam_class = f"steam_app_{appid}"
    try:
        a_pid = lib.XInternAtom(disp, b"_NET_WM_PID", 0)
        a_steam_game = lib.XInternAtom(disp, b"STEAM_GAME", 0)
        a_wm_class = lib.XInternAtom(disp, b"WM_CLASS", 0)
        for win in _top_level_windows(lib, disp):
            attrs = XWindowAttributes()
            if not lib.XGetWindowAttributes(disp, win, ctypes.byref(attrs)):
                continue
            if attrs.map_state == 0 or attrs.override_redirect != 0:
                continue
            if _get_cardinal_prop(lib, disp, win, a_steam_game) == appid:
                continue
            pid = _get_cardinal_prop(lib, disp, win, a_pid)
            if pid not in pid_set:
                wm_classes = _get_string_list_prop(lib, disp, win, a_wm_class)
                class_match = any(c in WEMOD_WM_CLASSES for c in wm_classes)
                steam_app_match = (
                    steam_class in wm_classes
                    and attrs.width >= MIN_GAME_WINDOW_SIZE
                    and attrs.height >= MIN_GAME_WINDOW_SIZE
                )
                if not (class_match or steam_app_match):
                    continue
            val = (ctypes.c_ulong * 1)(appid)
            lib.XChangeProperty(
                disp,
                win,
                a_steam_game,
                XA_CARDINAL,
                32,
                PROP_MODE_REPLACE,
                ctypes.cast(val, ctypes.c_void_p),
                1,
            )
            tagged += 1
        if tagged:
            lib.XSync(disp, 0)
    finally:
        lib.XSetErrorHandler(prev_handler)
        lib.XCloseDisplay(disp)
    return tagged


def restore_iconic_game_windows(
    appid: int,
    wemod_pids: Iterable[int] = (),
    display: str | None = None,
    sleep=time.sleep,
) -> int:
    """Restore mapped game windows stuck in ``WM_STATE == 3`` (IconicState)."""
    wemod_pid_set = set(wemod_pids)
    opened = _open_display(display)
    if opened is None:
        return 0
    lib, disp = opened
    prev_handler = lib.XSetErrorHandler(_IGNORE_XERROR)
    restored = 0
    try:
        a_pid = lib.XInternAtom(disp, b"_NET_WM_PID", 0)
        a_steam_game = lib.XInternAtom(disp, b"STEAM_GAME", 0)
        a_wm_state = lib.XInternAtom(disp, b"WM_STATE", 0)
        for win in _top_level_windows(lib, disp):
            attrs = XWindowAttributes()
            if not lib.XGetWindowAttributes(disp, win, ctypes.byref(attrs)):
                continue
            if attrs.map_state == 0 or attrs.override_redirect != 0:
                continue
            if attrs.width < MIN_GAME_WINDOW_SIZE or attrs.height < MIN_GAME_WINDOW_SIZE:
                continue
            if _get_cardinal_prop(lib, disp, win, a_steam_game) != appid:
                continue
            pid = _get_cardinal_prop(lib, disp, win, a_pid)
            if pid is not None and pid in wemod_pid_set:
                continue
            if _get_cardinal_prop(lib, disp, win, a_wm_state) != ICONIC_STATE:
                continue
            state_arr = (ctypes.c_ulong * 2)(NORMAL_STATE, 0)
            lib.XChangeProperty(
                disp,
                win,
                a_wm_state,
                a_wm_state,
                32,
                PROP_MODE_REPLACE,
                ctypes.cast(state_arr, ctypes.c_void_p),
                2,
            )
            width, height = attrs.width, attrs.height
            lib.XResizeWindow(disp, win, max(1, width - 1), height)
            lib.XSync(disp, 0)
            sleep(0.05)
            lib.XResizeWindow(disp, win, width, height)
            lib.XMapRaised(disp, win)
            lib.XSync(disp, 0)
            restored += 1
    finally:
        lib.XSetErrorHandler(prev_handler)
        lib.XCloseDisplay(disp)
    return restored


def sync_gamescope_windows(
    appid: int | str,
    wemod_pids: Iterable[int],
    display: str | None = None,
) -> tuple[int, int]:
    """Tag WeMod windows and restore any IconicState game windows for ``appid``."""
    raw_appid = str(appid)
    if not raw_appid.isdigit():
        return (0, 0)
    numeric_appid = int(raw_appid)
    pids = tuple(wemod_pids)
    try:
        tagged = tag_wemod_windows(numeric_appid, pids, display=display) if pids else 0
        restored = restore_iconic_game_windows(numeric_appid, pids, display=display)
        return (tagged, restored)
    except Exception:  # noqa: BLE001 - watchdog must never crash on X11 errors
        return (0, 0)


def screen_size(display: str | None = None) -> tuple[int, int] | None:
    """Return ``(width, height)`` of the default X11 root window, or None."""
    opened = _open_display(display)
    if opened is None:
        return None
    lib, disp = opened
    prev_handler = lib.XSetErrorHandler(_IGNORE_XERROR)
    try:
        root = lib.XDefaultRootWindow(disp)
        attrs = XWindowAttributes()
        status = lib.XGetWindowAttributes(disp, root, ctypes.byref(attrs))
        if status and attrs.width > 0 and attrs.height > 0:
            return (int(attrs.width), int(attrs.height))
        return None
    finally:
        lib.XSetErrorHandler(prev_handler)
        lib.XCloseDisplay(disp)
