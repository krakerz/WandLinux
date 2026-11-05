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
        if str(lib) not in seen:
            seen.add(str(lib))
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
