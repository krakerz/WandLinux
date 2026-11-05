"""Obtain the WeMod build into the shared directory."""

from __future__ import annotations

import io
import json
import os
import re
import shutil
import struct
import zipfile
from pathlib import Path


class ExtractError(Exception):
    pass


def data_home() -> Path:
    xdg = os.environ.get("XDG_DATA_HOME")
    return (Path(xdg) if xdg else Path.home() / ".local/share") / "wandlinux"


def default_shared_dir() -> Path:
    return data_home() / "wemod-11.6"


def detect_flavor(d: Path) -> str:
    """``wand`` for 12.x builds (real app is Wand.exe), else ``wemod`` (11.x)."""
    return "wand" if (d / "Wand.exe").is_file() else "wemod"


def main_exe(d: Path) -> Path:
    """The executable to launch. In 12.x ``WeMod.exe`` is only a stub."""
    return d / ("Wand.exe" if detect_flavor(d) == "wand" else "WeMod.exe")


def is_populated(d: Path) -> bool:
    return main_exe(d).is_file() and (d / "resources/app.asar").is_file()


def validate_bin_dir(d: Path) -> None:
    exe = main_exe(d)
    for p in (exe, d / "resources/app.asar"):
        if not p.is_file():
            raise ExtractError(f"{d}: missing {p.relative_to(d)}")


def read_version(d: Path) -> str | None:
    """App version from ``package.json`` inside ``resources/app.asar`` (or None)."""
    try:
        with open(d / "resources/app.asar", "rb") as f:
            head = f.read(16)
            if len(head) < 16:
                return None
            _, header_size, _, json_len = struct.unpack("<IIII", head)
            header = json.loads(f.read(json_len))
            entry = header["files"]["package.json"]
            f.seek(8 + header_size + int(entry["offset"]))
            return json.loads(f.read(int(entry["size"]))).get("version")
    except (OSError, ValueError, KeyError, TypeError, struct.error):
        return None


def shared_dir_name(d: Path) -> str:
    """``wand-12.68.0`` / ``wemod-11.6.0``; legacy ``wemod-11.6`` if unknown."""
    ver = read_version(d)
    if not ver:
        return "wemod-11.6" if detect_flavor(d) == "wemod" else "wand-unknown"
    return f"{detect_flavor(d)}-{ver}"


def _version_key(name: str) -> tuple[int, ...]:
    return tuple(int(x) for x in re.findall(r"\d+", name))


def find_shared_dir() -> Path:
    """Highest-version populated ``wand-*``/``wemod-*`` build, else the legacy default."""
    home = data_home()
    cands = [
        p
        for p in home.glob("*-*")
        if p.is_dir() and p.name.split("-")[0] in ("wand", "wemod") and "userdata" not in p.name
        and is_populated(p)
    ]
    if not cands:
        return default_shared_dir()
    return max(cands, key=lambda p: (_version_key(p.name), p.name))


def from_dir(src: Path, dest: Path, force: bool = False, dry_run: bool = False) -> str:
    src, dest = src.expanduser(), dest.expanduser()
    validate_bin_dir(src)
    if src.resolve() == dest.resolve():
        raise ExtractError(f"source and destination are the same: {src}")
    if is_populated(dest) and not force:
        return f"already populated: {dest} (use --force to refresh)"
    if dry_run:
        return f"[dry-run] would copy {src} -> {dest}"
    dest.mkdir(parents=True, exist_ok=True)
    shutil.copytree(src, dest, dirs_exist_ok=True, symlinks=True)
    return f"copied {src} -> {dest}"


def find_embedded_zip(data: bytes) -> bytes:
    """Locate a ZIP appended/embedded in data via the EOCD record.

    Offsets in the central directory are relative to the zip start, which we
    recover as: eocd_pos - cd_size - cd_offset.
    """
    pos = data.rfind(b"PK\x05\x06")
    while pos != -1:
        if pos + 22 <= len(data):
            cd_size, cd_off = struct.unpack_from("<II", data, pos + 12)
            start = pos - cd_size - cd_off
            if start >= 0 and data[start : start + 2] == b"PK":
                end = pos + 22 + struct.unpack_from("<H", data, pos + 20)[0]
                return data[start:end]
        pos = data.rfind(b"PK\x05\x06", 0, pos)
    raise ExtractError("no embedded ZIP (EOCD) found in installer")


def from_installer(
    installer: Path, dest: Path, force: bool = False, dry_run: bool = False
) -> str:
    """Best effort: Squirrel installer -> embedded zip -> *-full.nupkg -> lib/net45/*."""
    installer, dest = installer.expanduser(), dest.expanduser()
    if not installer.is_file():
        raise ExtractError(f"installer not found: {installer}")
    if is_populated(dest) and not force:
        return f"already populated: {dest} (use --force to refresh)"
    if dry_run:
        return f"[dry-run] would extract {installer} -> {dest}"
    try:
        outer = zipfile.ZipFile(io.BytesIO(find_embedded_zip(installer.read_bytes())))
        nupkgs = [n for n in outer.namelist() if n.endswith("-full.nupkg")]
        if not nupkgs:
            raise ExtractError("no *-full.nupkg inside installer data")
        inner = zipfile.ZipFile(io.BytesIO(outer.read(nupkgs[0])))
    except zipfile.BadZipFile as e:
        raise ExtractError(f"bad zip in installer: {e}") from e
    prefix = "lib/net45/"
    dest.mkdir(parents=True, exist_ok=True)
    count = 0
    for info in inner.infolist():
        if not info.filename.startswith(prefix) or info.is_dir():
            continue
        target = (dest / info.filename[len(prefix) :]).resolve()
        if dest.resolve() not in target.parents:
            continue  # zip-slip guard
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(inner.read(info))
        count += 1
    if not count:
        raise ExtractError("nupkg has no lib/net45 files")
    validate_bin_dir(dest)
    return f"extracted {count} files to {dest}"


def from_installer_auto(installer: Path, force: bool = False, dry_run: bool = False) -> str:
    """Extract an installer into a ``<wemod|wand>-<version>`` dir named from its content."""
    installer = installer.expanduser()
    if dry_run:
        return from_installer(installer, data_home() / "<wemod|wand>-<version>", force, True)
    stage = data_home() / f".staging-{os.getpid()}"
    shutil.rmtree(stage, ignore_errors=True)
    try:
        from_installer(installer, stage, force=True)
        final = data_home() / shared_dir_name(stage)
        if is_populated(final) and not force:
            return f"already populated: {final} (use --force to refresh)"
        shutil.rmtree(final, ignore_errors=True)
        stage.rename(final)
        return f"extracted to {final}"
    finally:
        shutil.rmtree(stage, ignore_errors=True)
