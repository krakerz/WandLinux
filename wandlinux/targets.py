"""Running/known game targets: Steam compatdata prefixes and umu prefixes."""

from __future__ import annotations

import os
import re
import struct
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable

from . import extract, prefix

_HELPERS = frozenset(
    {
        "explorer.exe",
        "services.exe",
        "winedevice.exe",
        "plugplay.exe",
        "svchost.exe",
        "rpcss.exe",
        "lsass.exe",
        "csrss.exe",
        "winlogon.exe",
        "smss.exe",
        "spoolsv.exe",
        "tabtip.exe",
        "conhost.exe",
        "start.exe",
        "wineboot.exe",
        "rundll32.exe",
        "steam.exe",
        "steamwebhelper.exe",
        "winemenubuilder.exe",
        "cmd.exe",
        "wemod.exe",
        "wemodauxiliaryservice.exe",
        "wand.exe",
        "squirrel.exe",
        "update.exe",
        "unitycrashhandler64.exe",
        "unitycrashhandler32.exe",
        "crashpad_handler.exe",
    }
)

_ACF_RE = re.compile(r'"name"\s+"((?:[^"\\]|\\.)*)"')
_VDF_APPID_RE = re.compile(rb"\x02appid\x00([\x00-\xff]{4})")
_EXE_TOKEN_RE = re.compile(r'^(.+?\.exe)(?:\s|"|$)', re.IGNORECASE)


def _exe_display_name(arg: str) -> str:
    """Extract exe basename preserving case even when Wine packs args into argv[0]."""
    name = Path(arg.replace("\\", "/")).name.strip().strip('"')
    if not name:
        return ""
    m = _EXE_TOKEN_RE.match(name)
    if m:
        return m.group(1).strip().strip('"')
    return name.split()[0]


def _exe_token(arg: str) -> str:
    """Extract lowercased exe basename even when Wine packs args into argv[0]."""
    return _exe_display_name(arg).lower()


@dataclass(frozen=True)
class Target:
    kind: str  # "steam" | "umu"
    prefix: Path  # dir holding drive_c
    appid: str | None = None  # steam only
    name: str = ""
    running: bool = False
    wemod_running: bool = False
    exes: tuple[str, ...] = ()  # game .exe basenames seen running


def running_targets(
    proc_root: Path = Path("/proc"), steam_root=None
) -> list[Target]:
    """Targets seen running right now, scanned from /proc."""
    out: list[Target] = []
    by_prefix: dict[Path, dict] = {}
    standalone = extract.data_home() / "prefix"
    ignored_prefixes = {standalone, standalone / "pfx"}
    for entry in os.listdir(proc_root):
        if not entry.isdigit():
            continue
        try:
            environ = (proc_root / entry / "environ").read_bytes()
        except OSError:
            continue
        env = _parse_environ(environ)
        compat = env.get("STEAM_COMPAT_DATA_PATH") or env.get("WINEPREFIX")
        if not compat:
            continue
        pfx = _resolve(compat)
        if pfx is None or pfx in ignored_prefixes:
            continue
        try:
            cmdline = (proc_root / entry / "cmdline").read_bytes()
        except OSError:
            cmdline = b""
        argv = tuple(
            part.decode("utf-8", "replace") for part in cmdline.rstrip(b"\0").split(b"\0")
        )
        raw_base = _exe_display_name(argv[0]) if argv else ""
        bases = [_exe_token(a) for a in argv]
        base = bases[0] if bases else ""
        # Ignore idle protontricks / pressure-vessel launcher daemons that outlive the game.
        if (
            any("protontricks" in a for a in argv)
            or base in ("srt-bwrap", "pv-adverb")
            or "srt-launcher-service" in base
        ):
            continue
        group = by_prefix.setdefault(
            pfx,
            {
                "exes": [],
                "wemod": False,
                "kind": None,
                "appid": None,
            },
        )
        low = base
        if low.endswith(".exe") and low not in _HELPERS:
            if raw_base not in group["exes"]:
                group["exes"].append(raw_base)
        if any(b in ("wemod.exe", "wand.exe") for b in bases):
            group["wemod"] = True
        is_steam = "compatdata" in compat and re.search(r"compatdata/(\d+)", compat)
        if is_steam:
            group["kind"] = "steam"
            m = re.search(r"compatdata/(\d+)", compat)
            if m and not group["appid"]:
                group["appid"] = m.group(1)
        else:
            group["kind"] = "umu"
            env_appid = env.get("SteamAppId") or env.get("STEAM_COMPAT_APP_ID")
            if (
                env_appid
                and env_appid.isdigit()
                and int(env_appid) > 0
                and not group["appid"]
            ):
                group["appid"] = env_appid
    for pfx, g in by_prefix.items():
        if not g["exes"]:
            continue
        kind = g["kind"] or ("steam" if "compatdata" in str(pfx) else "umu")
        appid = g["appid"]
        name = ""
        if kind == "steam":
            try:
                name = app_name(appid, steam_root) or f"appid {appid}"
            except prefix.PrefixError:
                name = f"appid {appid}"
        else:
            name = pfx.parent.name
        out.append(
            Target(
                kind=kind,
                prefix=pfx,
                appid=appid,
                name=name,
                running=True,
                wemod_running=bool(g["wemod"]),
                exes=tuple(g["exes"]),
            )
        )
    out.sort(key=lambda t: (not bool(t.exes), t.kind != "steam", t.name))
    return out


def _parse_environ(raw: bytes) -> dict[str, str]:
    out: dict[str, str] = {}
    for item in raw.split(b"\0"):
        if not item:
            continue
        if b"=" not in item:
            continue
        k, v = item.split(b"=", 1)
        try:
            out[k.decode("utf-8", "replace")] = v.decode("utf-8", "replace")
        except UnicodeDecodeError:
            pass
    return out


def _resolve(compat: str) -> Path | None:
    """Directory holding drive_c: the value itself or its pfx child."""
    p = Path(compat).expanduser()
    for cand in (p, p / "pfx"):
        if (cand / "drive_c").is_dir():
            return cand
    return None


def app_name(appid: str, steam_root=None) -> str | None:
    """Game name from appmanifest, else from shortcuts.vdf best effort."""
    try:
        root = prefix.find_steam_root(steam_root)
    except prefix.PrefixError:
        return None
    for lib in prefix.library_paths(root):
        acf = lib / "steamapps" / f"appmanifest_{appid}.acf"
        if acf.is_file():
            try:
                text = acf.read_text(errors="replace")
            except OSError:
                continue
            m = _ACF_RE.search(text)
            if m:
                return m.group(1).replace('\\"', '"').replace("\\\\", "\\")
    names = shortcut_names(root)
    return names.get(appid)


def shortcut_names(steam_root: Path) -> dict[str, str]:
    """Best-effort appid -> name from every user's shortcuts.vdf (binary VDF)."""
    out: dict[str, str] = {}
    try:
        root = prefix.find_steam_root(steam_root)
    except prefix.PrefixError:
        return out
    for lib in prefix.library_paths(root):
        users = lib / "steamapps" / ".." / "userdata"
        if not users.is_dir():
            continue
        try:
            entries = sorted(users.iterdir())
        except OSError:
            continue
        for user in entries:
            vdf = user / "config" / "shortcuts.vdf"
            if not vdf.is_file():
                continue
            try:
                data = vdf.read_bytes()
            except OSError:
                continue
            try:
                out.update(_parse_shortcuts(data))
            except Exception:  # noqa: BLE001 - best effort, any file may fail
                pass
    return out


def _parse_shortcuts(data: bytes) -> dict[str, str]:
    out: dict[str, str] = {}
    # binary VDF: each entry is \x02appid\x00 + 4-byte LE uint32, followed by
    # key/value pairs; we pair appid with the following "appname" value.
    appids = [m.group(1) for m in _VDF_APPID_RE.finditer(data)]
    names = _vdf_values(data, b"appname")
    for i, raw in enumerate(appids):
        try:
            aid = str(struct.unpack("<I", raw)[0])
        except struct.error:
            continue
        if i < len(names):
            out[aid] = names[i]
    return out


def _vdf_values(data: bytes, key: bytes) -> list[str]:
    """NUL-terminated UTF-8 string values for a given binary-VDF key, in order."""
    out: list[str] = []
    pat = re.compile(re.escape(key) + rb"\x00([^\x00]*)\x00")
    for m in pat.finditer(data):
        try:
            out.append(m.group(1).decode("utf-8"))
        except UnicodeDecodeError:
            pass
    return out


def known_targets(steam_root=None, extra_dirs: Iterable[Path] | None = None) -> list[Target]:
    """Known (on-disk) targets: Steam compatdata prefixes + umu prefixes."""
    out: list[Target] = []
    try:
        root = prefix.find_steam_root(steam_root)
    except prefix.PrefixError:
        root = None
    if root is not None:
        for lib in prefix.library_paths(root):
            cd = lib / "steamapps" / "compatdata"
            if not cd.is_dir():
                continue
            try:
                children = sorted(cd.iterdir())
            except OSError:
                continue
            for appid_dir in children:
                if not appid_dir.is_dir() or not appid_dir.name.isdigit():
                    continue
                if appid_dir.name == "0":
                    continue
                pfx = appid_dir / "pfx"
                if not (pfx / "drive_c").is_dir():
                    continue
                name = ""
                try:
                    name = app_name(appid_dir.name, root) or appid_dir.name
                except prefix.PrefixError:
                    name = appid_dir.name
                out.append(
                    Target(
                        kind="steam",
                        prefix=pfx,
                        appid=appid_dir.name,
                        name=name,
                    )
                )
    dirs = list(extra_dirs) if extra_dirs is not None else None
    if dirs is None:
        home = Path.home()
        dirs = [home / "Games"]
    dirs = [d.expanduser() for d in dirs]
    seen = {str(t.prefix) for t in out}
    for d in dirs:
        if not d.is_dir():
            continue
        try:
            children = sorted(d.iterdir())
        except OSError:
            continue
        for child in children:
            if not child.is_dir():
                continue
            pfx = _resolve(str(child))
            if pfx is None:
                continue
            if str(pfx) in seen:
                continue
            seen.add(str(pfx))
            try:
                prefix.resolve_wine_prefix(pfx)
            except prefix.PrefixError:
                continue
            out.append(
                Target(kind="umu", prefix=pfx, name=pfx.parent.name)
            )
    out.sort(key=lambda t: (not bool(t.exes), t.kind != "steam", t.name))
    return out


def merge(running: list[Target], known: list[Target]) -> list[Target]:
    """Running first; a known target with the same prefix is dropped."""
    running_prefixes = {str(t.prefix) for t in running}
    merged = list(running)
    for t in known:
        if str(t.prefix) in running_prefixes:
            continue
        merged.append(t)
        running_prefixes.add(str(t.prefix))
    return merged


def attach_argv(
    t: Target,
    build: str | None = None,
    game_exe: str | None = None,
    proton: str | None = None,
    shared_login: bool = True,
    autoquit: bool = True,
    dry: bool = False,
) -> list[str]:
    """Build the argv for `wandlinux attach ...` targeting ``t``."""
    if t.kind == "steam":
        argv = ["attach", "--appid", t.appid or ""]
    else:
        argv = ["attach", "--prefix", str(t.prefix)]
        if proton:
            argv += ["--proton", proton]
    if not shared_login:
        argv.append("--no-shared-login")
    if not autoquit:
        argv.append("--no-autoquit")
    if game_exe:
        argv += ["--game-exe", game_exe]
    if build:
        argv += ["--dir", build]
    if dry:
        argv.append("--dry-run")
    return argv


def patch_argv(t: Target, undo: bool = False, dry: bool = False) -> list[str]:
    """Build the argv for `wandlinux patch|unpatch ...` targeting ``t``."""
    verb = "unpatch" if undo else "patch"
    if t.kind == "steam":
        return [verb, "--appid", t.appid or "", *(["--dry-run"] if dry else [])]
    return [verb, "--prefix", str(t.prefix), *(["--dry-run"] if dry else [])]

