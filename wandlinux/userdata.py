"""Share WeMod's login/userdata across prefixes via a symlink."""

from __future__ import annotations

import shutil
from pathlib import Path

from .extract import data_home


def shared_userdata_dir(app_dir: str = "WeMod") -> Path:
    """Shared login store; 12.x (``Wand``) keeps its own, separate from 11.x."""
    return data_home() / f"{app_dir.lower()}-userdata"


def roaming_dirs(pfx: Path) -> list[Path]:
    users = pfx / "drive_c/users"
    found = []
    default = users / "steamuser/AppData/Roaming"
    if default.is_dir():
        return [default]
    if users.is_dir():
        for u in sorted(users.iterdir()):
            r = u / "AppData/Roaming"
            if r.is_dir() and u.name not in ("Public",):
                found.append(r)
    if not found:
        found.append(default)
    return found


def link_userdata(
    pfx: Path,
    shared: Path | None = None,
    dry_run: bool = False,
    app_dir: str = "WeMod",
) -> str:
    shared = shared or shared_userdata_dir(app_dir)
    roaming = roaming_dirs(pfx)[0]
    link = roaming / app_dir
    if link.is_symlink():
        if link.resolve() == shared.resolve():
            return f"already linked: {link}"
        if dry_run:
            return f"[dry-run] would repoint {link} -> {shared}"
        link.unlink()
    elif link.exists():
        if dry_run:
            return f"[dry-run] would move {link} into {shared} and symlink"
        if shared.exists() and any(shared.iterdir()):
            bak = link.with_name(f"{app_dir}.wandlinux-bak")
            if bak.exists():
                shutil.rmtree(bak)
            link.rename(bak)
        else:
            shared.parent.mkdir(parents=True, exist_ok=True)
            shutil.move(str(link), str(shared))
    elif dry_run:
        return f"[dry-run] would symlink {link} -> {shared}"
    shared.mkdir(parents=True, exist_ok=True)
    link.parent.mkdir(parents=True, exist_ok=True)
    link.symlink_to(shared, target_is_directory=True)
    return f"linked {link} -> {shared}"
