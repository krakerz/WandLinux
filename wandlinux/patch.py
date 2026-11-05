"""Patch the wine-mono mscorlib.dll stub so WeMod's .NET check passes."""

from __future__ import annotations

import shutil
import struct
from dataclasses import dataclass
from pathlib import Path

SIGNATURE = struct.pack("<I", 0xFEEF04BD)
MIN_VERSION = (4, 7, 2556, 0)
TARGET_VERSION = (4, 8, 4084, 0)
BACKUP_SUFFIX = ".wandlinux-bak"
LEGACY_BACKUP_SUFFIXES = (".penguin-bak",)
RELATIVE_TARGETS = (
    "drive_c/windows/Microsoft.NET/Framework64/v4.0.30319/mscorlib.dll",
    "drive_c/windows/Microsoft.NET/Framework/v4.0.30319/mscorlib.dll",
)


class PatchError(Exception):
    pass


@dataclass
class Result:
    path: Path
    status: str  # patched | already-ok | missing | error | restored | no-backup
    message: str = ""


def parse_version(text: str) -> tuple[int, int, int, int]:
    """Parse "4.8.4084.0" (1 to 4 numeric parts) into a 4-tuple."""
    parts = text.strip().split(".")
    if not 1 <= len(parts) <= 4 or not all(p.isdigit() for p in parts):
        raise ValueError(f"bad version: {text!r}")
    nums = [int(p) for p in parts] + [0] * (4 - len(parts))
    return (nums[0], nums[1], nums[2], nums[3])


def version_ok(v: tuple[int, int, int, int]) -> bool:
    major, minor, build = v[0], v[1], v[2]
    return (
        major > 4
        or (major == 4 and minor > 7)
        or (major == 4 and minor == 7 and build >= 2556)
    )


def _plausible_version(buf: bytes, off: int) -> bool:
    """Cheap sanity check for a fallback signature hit.

    A real mscorlib version has a small major number; all-zero or 0xFFFFFFFF
    version fields mean we likely found the signature bytes in unrelated data.
    """
    if len(buf) < off + 24:
        return False
    ms, ls = struct.unpack_from("<II", buf, off + 8)
    major = ms >> 16
    return 0 < major < 100 and (ms, ls) != (0xFFFFFFFF, 0xFFFFFFFF)


def find_signature(buf: bytes) -> int:
    """Offset of the VS_FIXEDFILEINFO signature; raises PatchError if absent."""
    first = -1
    pos = buf.find(SIGNATURE)
    while pos != -1:
        if first == -1:
            first = pos
        # dwStrucVersion is 0x00010000 in a genuine VS_FIXEDFILEINFO
        if len(buf) >= pos + 24 and buf[pos + 4 : pos + 8] == b"\x00\x00\x01\x00":
            return pos
        pos = buf.find(SIGNATURE, pos + 1)
    if first != -1 and _plausible_version(buf, first):
        return first
    raise PatchError("VS_FIXEDFILEINFO signature not found")


def read_version(buf: bytes) -> tuple[int, int, int, int]:
    off = find_signature(buf)
    ms, ls = struct.unpack_from("<II", buf, off + 8)
    return (ms >> 16, ms & 0xFFFF, ls >> 16, ls & 0xFFFF)


def patch_buffer(buf: bytes) -> tuple[bytes, bool]:
    """Return (new_buffer, changed). Size is always preserved."""
    off = find_signature(buf)
    ms, ls = struct.unpack_from("<II", buf, off + 8)
    if version_ok((ms >> 16, ms & 0xFFFF, ls >> 16, ls & 0xFFFF)):
        return buf, False
    maj, mnr, bld, rev = TARGET_VERSION
    ms = (maj << 16) | mnr
    ls = (bld << 16) | rev
    out = bytearray(buf)
    out[off + 8 : off + 24] = struct.pack("<IIII", ms, ls, ms, ls)
    return bytes(out), True


def fmt_version(v: tuple[int, int, int, int]) -> str:
    return ".".join(map(str, v))


def target_files(prefix: Path) -> list[Path]:
    return [prefix / rel for rel in RELATIVE_TARGETS]


def patch_file(path: Path, dry_run: bool = False) -> Result:
    if not path.is_file():
        return Result(path, "missing", "mscorlib.dll not present")
    try:
        data = path.read_bytes()
        cur = read_version(data)
        new, changed = patch_buffer(data)
    except (PatchError, OSError) as e:
        return Result(path, "error", str(e))
    if not changed:
        return Result(path, "already-ok", f"version {fmt_version(cur)}")
    msg = f"{fmt_version(cur)} -> {fmt_version(TARGET_VERSION)}"
    if dry_run:
        return Result(path, "patched", f"[dry-run] would patch {msg}")
    try:
        bak = path.with_name(path.name + BACKUP_SUFFIX)
        if not bak.exists():
            shutil.copy2(path, bak)
        path.write_bytes(new)
    except OSError as e:
        return Result(path, "error", str(e))
    return Result(path, "patched", msg)


def _find_backup(path: Path) -> Path | None:
    for suffix in (BACKUP_SUFFIX, *LEGACY_BACKUP_SUFFIXES):
        bak = path.with_name(path.name + suffix)
        if bak.is_file():
            return bak
    return None


def unpatch_file(path: Path, dry_run: bool = False) -> Result:
    bak = _find_backup(path)
    if bak is None:
        return Result(path, "no-backup", "no backup found")
    if dry_run:
        return Result(path, "restored", "[dry-run] would restore from backup")
    try:
        shutil.copy2(bak, path)
    except OSError as e:
        return Result(path, "error", str(e))
    return Result(path, "restored", f"restored from {bak.name}")


def patch_prefix(prefix: Path, dry_run: bool = False) -> list[Result]:
    return [patch_file(p, dry_run) for p in target_files(prefix)]


def unpatch_prefix(prefix: Path, dry_run: bool = False) -> list[Result]:
    return [unpatch_file(p, dry_run) for p in target_files(prefix)]
