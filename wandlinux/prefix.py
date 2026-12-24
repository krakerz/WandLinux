"""Steam prefix discovery."""

from __future__ import annotations

import os
import re
from pathlib import Path


class PrefixError(Exception):
    pass


def steam_root_candidates() -> list[Path]:
    home = Path.home()
    return [
        home / ".local/share/Steam",
        home / ".steam/steam",
        home / ".steam/root",
        home / ".var/app/com.valvesoftware.Steam/.local/share/Steam",
    ]


def find_steam_root(override: str | os.PathLike | None = None) -> Path:
    if override:
        p = Path(override).expanduser()
        if not p.is_dir():
            raise PrefixError(f"Steam root not found: {p}")
        return p
    for c in steam_root_candidates():
        if c.is_dir():
            return c
    raise PrefixError("Steam root not found (use --steam-root)")


_PATH_RE = re.compile(r'"path"\s+"((?:[^"\\]|\\.)*)"')


def parse_libraryfolders(text: str) -> list[Path]:
    """Extract library paths from libraryfolders.vdf text."""
    out = []
    for m in _PATH_RE.finditer(text):
        raw = m.group(1).replace("\\\\", "\\").replace('\\"', '"')
        out.append(Path(raw))
    return out


def library_paths(steam_root: Path) -> list[Path]:
    libs = [steam_root]
    vdf = steam_root / "steamapps/libraryfolders.vdf"
    if vdf.is_file():
        try:
            libs += parse_libraryfolders(vdf.read_text(errors="replace"))
        except OSError:
            pass
    seen, uniq = set(), []
    for lib in libs:
        try:
            key = str(lib.resolve())
        except OSError:
            key = str(lib)
        if key not in seen:
            seen.add(key)
            uniq.append(lib)
    return uniq


def validate_prefix(pfx: Path) -> Path:
    """pfx is `<compatdata>/<appid>/pfx`; Proton needs `<compatdata>/<appid>/version`."""
    if not pfx.is_dir():
        raise PrefixError(f"prefix directory not found: {pfx}")
    if not (pfx.parent / "version").exists():
        raise PrefixError(f"{pfx.parent}/version missing (not a Proton prefix?)")
    return pfx


def find_prefix(
    appid: int | str,
    steam_root: str | os.PathLike | None = None,
    explicit: str | os.PathLike | None = None,
) -> Path:
    if explicit:
        p = Path(explicit).expanduser()
        if p.name != "pfx" and (p / "pfx").is_dir():
            p = p / "pfx"
        return validate_prefix(p)
    root = find_steam_root(steam_root)
    tried = []
    for lib in library_paths(root):
        cand = lib / "steamapps/compatdata" / str(appid) / "pfx"
        tried.append(cand)
        if cand.is_dir():
            return validate_prefix(cand)
    raise PrefixError(
        f"no prefix for appid {appid}; looked in: " + ", ".join(map(str, tried))
    )


def from_steam_env(env: dict[str, str] | None = None) -> tuple[str, Path]:
    """Derive (appid, pfx) from Steam launch environment."""
    env = os.environ if env is None else env
    compat = env.get("STEAM_COMPAT_DATA_PATH")
    appid = env.get("SteamAppId") or env.get("STEAM_COMPAT_APP_ID")
    if not compat:
        raise PrefixError("STEAM_COMPAT_DATA_PATH not set (not run from Steam/Proton?)")
    cdir = Path(compat)
    if not appid and cdir.name.isdigit():
        appid = cdir.name
    if not appid:
        raise PrefixError("appid unknown: SteamAppId/STEAM_COMPAT_APP_ID not set")
    return appid, validate_prefix(cdir / "pfx")


def resolve_wine_prefix(path: str | os.PathLike) -> Path:
    """Directory holding ``drive_c``: ``path`` itself, or its ``pfx`` child (Proton layout)."""
    p = Path(path).expanduser()
    for cand in (p, p / "pfx"):
        if (cand / "drive_c").is_dir():
            return cand
    raise PrefixError(f"not a Wine prefix (no drive_c): {p}")


_WINE_HELPERS = frozenset(
    {
        "explorer.exe",
        "services.exe",
        "winedevice.exe",
        "plugplay.exe",
        "svchost.exe",
        "rpcss.exe",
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
        "wand.exe",
        "squirrel.exe",
        "update.exe",
    }
)

_OFFICIAL_PROTON_NAMES = {
    "proton_experimental": "Proton - Experimental",
    "proton_hotfix": "Proton Hotfix",
}

_DISPLAY_NAME_RE = re.compile(r'"display_name"\s+"((?:[^"\\]|\\.)*)"')
_INSTALLDIR_RE = re.compile(r'"installdir"\s+"((?:[^"\\]|\\.)*)"')
_ACF_NAME_RE = re.compile(r'"name"\s+"((?:[^"\\]|\\.)*)"')
_REQUIRE_TOOL_APPID_RE = re.compile(r'"require_tool_appid"\s+"(\d+)"')


def _unescape_vdf(val: str) -> str:
    return val.replace("\\\\", "\\").replace('\\"', '"')


def _parse_environ(raw: bytes) -> dict[str, str]:
    out: dict[str, str] = {}
    for item in raw.split(b"\0"):
        if not item or b"=" not in item:
            continue
        k, v = item.split(b"=", 1)
        out[k.decode("utf-8", "replace")] = v.decode("utf-8", "replace")
    return out


def _extract_proton_from_proc(env: dict[str, str], argv: tuple[str, ...]) -> Path | None:
    for raw in env.get("STEAM_COMPAT_TOOL_PATHS", "").split(":"):
        if not raw:
            continue
        p = Path(raw)
        if p.is_dir() and (
            (p / "proton").is_file() or (p / "files").is_dir() or (p / "dist").is_dir()
        ):
            return p
    if pp := env.get("PROTONPATH"):
        p = Path(pp)
        if p.is_dir():
            return p
    for a in argv:
        p = Path(a.replace("\\", "/"))
        if p.name == "proton" and p.parent.is_dir():
            return p.parent
    return None


def proton_for_running_game(
    appid: str | int | None = None,
    wine_prefix: Path | None = None,
    proc_root: Path = Path("/proc"),
) -> Path | None:
    """Detect the Proton directory used by a currently running game in /proc."""
    if appid is None and wine_prefix is None:
        return None
    appid_str = str(appid) if appid is not None else None
    try:
        entries = os.listdir(proc_root)
    except OSError:
        return None

    fallback: Path | None = None
    for entry in entries:
        if not entry.isdigit():
            continue
        try:
            environ = (proc_root / entry / "environ").read_bytes()
        except OSError:
            continue
        env = _parse_environ(environ)
        try:
            cmdline = (proc_root / entry / "cmdline").read_bytes()
        except OSError:
            cmdline = b""
        argv = tuple(
            part.decode("utf-8", "replace") for part in cmdline.rstrip(b"\0").split(b"\0")
        )
        base = Path(argv[0].replace("\\", "/")).name if argv and argv[0] else ""
        if (
            any("protontricks" in a for a in argv)
            or base in ("srt-bwrap", "pv-adverb")
            or "srt-launcher-service" in base
        ):
            continue

        matched = False
        if appid_str and (
            env.get("SteamAppId") == appid_str
            or env.get("STEAM_COMPAT_APP_ID") == appid_str
        ):
            matched = True
        if not matched and wine_prefix is not None:
            cands: set[Path] = set()
            if compat := env.get("STEAM_COMPAT_DATA_PATH"):
                cp = Path(compat)
                cands.add(cp)
                cands.add(cp / "pfx")
            if wp := env.get("WINEPREFIX"):
                cands.add(Path(wp))
            if wine_prefix in cands:
                matched = True
        if not matched:
            continue

        proton_dir = _extract_proton_from_proc(env, argv)
        if proton_dir is None:
            continue
        low = base.lower()
        if low.endswith(".exe") and low not in _WINE_HELPERS:
            return proton_dir
        if fallback is None:
            fallback = proton_dir
    return fallback


def _parse_vdf_section(text: str, section_name: str) -> dict:
    """Parse the first ``"<section_name>" { ... }`` block from Valve VDF text."""
    tokens: list[str] = []
    i = 0
    n = len(text)
    while i < n:
        c = text[i]
        if c in " \t\r\n":
            i += 1
        elif c == "/" and i + 1 < n and text[i + 1] == "/":
            nl = text.find("\n", i + 2)
            i = n if nl == -1 else nl + 1
        elif c in "{}":
            tokens.append(c)
            i += 1
        elif c == '"':
            i += 1
            buf: list[str] = []
            while i < n:
                ch = text[i]
                if ch == "\\" and i + 1 < n:
                    nxt = text[i + 1]
                    if nxt in ('"', "\\"):
                        buf.append(nxt)
                        i += 2
                        continue
                if ch == '"':
                    i += 1
                    break
                buf.append(ch)
                i += 1
            tokens.append('"' + "".join(buf))
        else:
            j = i + 1
            while j < n and text[j] not in ' \t\r\n{}"':
                j += 1
            tokens.append(text[i:j])
            i = j

    def parse_block(idx: int) -> tuple[dict, int]:
        out: dict = {}
        while idx < len(tokens):
            tok = tokens[idx]
            if tok == "}":
                return out, idx + 1
            if tok == "{":
                _, idx = parse_block(idx + 1)
                continue
            key = tok[1:] if tok.startswith('"') else tok
            idx += 1
            if idx >= len(tokens):
                break
            nxt = tokens[idx]
            if nxt == "{":
                sub, idx = parse_block(idx + 1)
                out[key] = sub
            elif nxt == "}":
                return out, idx + 1
            else:
                val = nxt[1:] if nxt.startswith('"') else nxt
                out[key] = val
                idx += 1
        return out, idx

    target = '"' + section_name
    for idx, tok in enumerate(tokens):
        if tok == target and idx + 1 < len(tokens) and tokens[idx + 1] == "{":
            block, _ = parse_block(idx + 2)
            return block
    return {}


def _find_custom_compat_tool(root: Path, tool_name: str) -> Path | None:
    tool_low = tool_name.lower()
    bases = [root / "compatibilitytools.d", Path("/usr/share/steam/compatibilitytools.d")]
    ci_match: Path | None = None
    for base in bases:
        if not base.is_dir():
            continue
        direct = base / tool_name
        if direct.is_dir():
            return direct
        try:
            subdirs = sorted(d for d in base.iterdir() if d.is_dir())
        except OSError:
            continue
        for d in subdirs:
            if d.name.lower() == tool_low and ci_match is None:
                ci_match = d
            vdf = d / "compatibilitytool.vdf"
            if vdf.is_file():
                try:
                    compat_tools = _parse_vdf_section(
                        vdf.read_text(errors="replace"), "compat_tools"
                    )
                except OSError:
                    continue
                if tool_name in compat_tools:
                    return d
                if ci_match is None and any(k.lower() == tool_low for k in compat_tools):
                    ci_match = d
    return ci_match


def _find_official_proton(root: Path, tool_name: str) -> Path | None:
    tool_low = tool_name.lower()
    mapped = _OFFICIAL_PROTON_NAMES.get(tool_low)
    ver_match = re.fullmatch(r"proton_(\d+)", tool_low)
    ver_prefix = f"Proton {ver_match.group(1)}.0" if ver_match else None

    for lib in library_paths(root):
        common = lib / "steamapps/common"
        if not common.is_dir():
            continue
        if mapped:
            cand = common / mapped
            if cand.is_dir():
                return cand
        try:
            dirs = sorted(d for d in common.iterdir() if d.is_dir())
        except OSError:
            continue
        if ver_prefix:
            exact = common / ver_prefix
            if exact.is_dir():
                return exact
            for d in dirs:
                if d.name.startswith(ver_prefix):
                    return d
        for d in dirs:
            if d.name.lower() == tool_low:
                return d
    return None


def proton_from_steam_config(
    appid: str | int,
    steam_root: str | os.PathLike | None = None,
) -> Path | None:
    """Resolve Proton directory for ``appid`` from Steam's ``config/config.vdf``."""
    try:
        root = find_steam_root(steam_root)
    except PrefixError:
        return None
    vdf = root / "config/config.vdf"
    try:
        text = vdf.read_text(errors="replace")
    except OSError:
        return None
    mapping = _parse_vdf_section(text, "CompatToolMapping")
    entry = mapping.get(str(appid))
    tool_name = entry.get("name", "") if isinstance(entry, dict) else ""
    if not tool_name:
        default_entry = mapping.get("0")
        tool_name = default_entry.get("name", "") if isinstance(default_entry, dict) else ""
    if not tool_name:
        return None
    return _find_custom_compat_tool(root, tool_name) or _find_official_proton(
        root, tool_name
    )


def default_steam_compat_tool(
    steam_root: str | os.PathLike | None = None,
) -> tuple[str | None, Path | None]:
    """Return ``(tool_name, proton_dir)`` for Steam's default or fallback Proton."""
    try:
        root = find_steam_root(steam_root)
    except PrefixError:
        return None, None

    vdf = root / "config/config.vdf"
    try:
        text = vdf.read_text(errors="replace")
    except OSError:
        text = ""
    if text:
        mapping = _parse_vdf_section(text, "CompatToolMapping")
        default_entry = mapping.get("0")
        tool_name = (
            default_entry.get("name", "") if isinstance(default_entry, dict) else ""
        )
        if tool_name:
            proton_dir = _find_custom_compat_tool(
                root, tool_name
            ) or _find_official_proton(root, tool_name)
            if proton_dir is not None:
                return tool_name, proton_dir

    for name in (
        "proton_experimental",
        "proton_10",
        "proton_9",
        "proton_11",
        "proton_hotfix",
        "proton_8",
    ):
        proton_dir = _find_official_proton(root, name)
        if proton_dir is not None:
            return name, proton_dir

    for lib in library_paths(root):
        common = lib / "steamapps/common"
        if not common.is_dir():
            continue
        try:
            candidates = sorted(common.glob("Proton*"))
        except OSError:
            continue
        for d in candidates:
            if d.is_dir() and (d / "proton").is_file():
                return None, d

    return None, None


def resolve_proton(
    appid: str | int | None = None,
    wine_prefix: Path | None = None,
    steam_root: str | os.PathLike | None = None,
    proc_root: Path = Path("/proc"),
) -> Path | None:
    """Resolve Proton dir: running game -> Steam config.vdf -> prefix config_info."""
    p = proton_for_running_game(appid=appid, wine_prefix=wine_prefix, proc_root=proc_root)
    if p is not None:
        return p
    if appid is not None and str(appid).isdigit():
        p = proton_from_steam_config(appid, steam_root=steam_root)
        if p is not None:
            return p
    if wine_prefix is not None:
        return proton_for_prefix(wine_prefix)
    return None


def proton_display_name(
    proton_dir: Path,
    steam_root: str | os.PathLike | None = None,
) -> str:
    """Return the ``PROTON_VERSION`` name that ``protontricks`` expects for ``proton_dir``.

    For custom compatibility tools (``compatibilitytool.vdf``), ``protontricks``
    matches the internal tool key under ``compat_tools`` (e.g.
    ``proton-cachyos-slr``, ``UMU-Proton-10.0-4-proton``), not ``display_name``.
    For official Steam Proton installs, it matches ``name`` in ``appmanifest_*.acf``.
    """
    vdf = proton_dir / "compatibilitytool.vdf"
    if vdf.is_file():
        try:
            compat_tools = _parse_vdf_section(
                vdf.read_text(errors="replace"), "compat_tools"
            )
        except OSError:
            compat_tools = {}
        for tool_key, entry in compat_tools.items():
            if isinstance(entry, dict) and tool_key:
                return tool_key
    if proton_dir.parent.name == "common":
        steamapps = proton_dir.parent.parent
        for acf in sorted(steamapps.glob("appmanifest_*.acf")):
            try:
                text = acf.read_text(errors="replace")
            except OSError:
                continue
            im = _INSTALLDIR_RE.search(text)
            if im and _unescape_vdf(im.group(1)) == proton_dir.name:
                nm = _ACF_NAME_RE.search(text)
                if nm:
                    return _unescape_vdf(nm.group(1))
    return proton_dir.name


def find_proton_runtime(
    proton: Path,
    steam_root: Path | None = None,
) -> Path | None:
    """Locate the Steam Linux Runtime ``_v2-entry-point`` required by ``proton``.

    Reads ``require_tool_appid`` from ``<proton>/toolmanifest.vdf`` and searches
    every Steam library for ``appmanifest_<id>.acf``. Returns None if missing.
    """
    manifest = proton / "toolmanifest.vdf"
    try:
        text = manifest.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None
    m = _REQUIRE_TOOL_APPID_RE.search(text)
    if not m:
        return None
    tool_appid = m.group(1)
    try:
        root = find_steam_root(steam_root) if steam_root is not None else find_steam_root()
    except PrefixError:
        return None
    for lib in library_paths(root):
        acf = lib / "steamapps" / f"appmanifest_{tool_appid}.acf"
        if not acf.is_file():
            continue
        try:
            acf_text = acf.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        im = _INSTALLDIR_RE.search(acf_text)
        if not im:
            continue
        installdir = _unescape_vdf(im.group(1))
        entry = lib / "steamapps" / "common" / installdir / "_v2-entry-point"
        if entry.is_file():
            return entry
    return None


def proton_for_prefix(wine_prefix: Path) -> Path | None:
    """Proton directory that created the prefix, read from its ``config_info`` file.

    Proton/umu write ``config_info`` next to (or inside) the prefix; its second line is
    ``<proton>/files/share/fonts/``. Returns ``<proton>`` or None when unknown.
    """
    for base in (wine_prefix, wine_prefix.parent):
        info = base / "config_info"
        try:
            lines = info.read_text(errors="replace").splitlines()
        except OSError:
            continue
        if len(lines) < 2:
            continue
        marker = "/files/"
        line = lines[1].strip()
        if marker in line:
            cand = Path(line[: line.index(marker)])
            if cand.is_dir():
                return cand
    return None


def _vdf_escape(value: str) -> str:
    return value.replace("\\", "\\\\").replace('"', '\\"')


def _to_wine_z_path(path: Path) -> str:
    return "Z:" + str(path).replace("/", "\\")


def sync_library_folders(
    pfx: Path,
    steam_root: str | os.PathLike | None = None,
    dry_run: bool = False,
) -> str:
    """Write all host Steam libraries into the prefix's ``libraryfolders.vdf``.

    Proton only puts the primary Steam dir plus ``S:\\`` (that single game's
    library) in ``drive_c/Program Files (x86)/Steam/steamapps/libraryfolders.vdf``.
    Syncing every host library as stable ``Z:\\...`` paths lets WeMod see the
    full Steam library consistently across prefixes (and standalone WeMod).
    """
    try:
        root = find_steam_root(steam_root)
    except PrefixError:
        return "skipped (Steam root not found)"
    libs = [lib for lib in library_paths(root) if lib.is_dir()]
    if not libs:
        return "skipped (no Steam libraries)"

    # WeMod treats key "0" as the primary Steam dir and scans numeric keys
    # "1", "2", ... as child libraries (same layout Proton writes).
    # For whichever library Proton mapped to `dosdevices/s:`, keep `S:\` so
    # WeMod's expected exe path matches the running game's `S:\...` image path.
    s_target: Path | None = None
    s_link = pfx / "dosdevices/s:"
    if s_link.exists():
        try:
            s_target = s_link.resolve()
        except OSError:
            s_target = None

    def _win_lib(lib: Path) -> str:
        if s_target is not None:
            try:
                if lib.resolve() == s_target:
                    return "S:\\"
            except OSError:
                pass
        return _to_wine_z_path(lib)

    win_paths = [_win_lib(libs[0]), *(_win_lib(lib) for lib in libs)]
    if s_target is not None and "S:\\" not in win_paths:
        win_paths.append("S:\\")

    lines = ['"LibraryFolders"', "{"]
    for idx, win_path in enumerate(win_paths):
        lines.append(f'\t"{idx}"')
        lines.append("\t{")
        lines.append(f'\t\t"path"\t\t"{_vdf_escape(win_path)}"')
        lines.append("\t}")
    lines.append("}")
    content = "\n".join(lines) + "\n"

    target = pfx / "drive_c/Program Files (x86)/Steam/steamapps/libraryfolders.vdf"
    if dry_run:
        return f"would sync {len(libs)} libraries -> {target}"
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")
    except OSError as e:
        return f"skipped ({e})"
    return f"synced {len(libs)} libraries"
