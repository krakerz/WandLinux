"""Install helpers: bin symlink, pipx command, .desktop entry."""

from __future__ import annotations

import os
import shutil
import stat
from pathlib import Path
from typing import Mapping


class InstallError(Exception):
    pass


def source_bin() -> Path | None:
    """<pkg>/../bin/wandlinux if it is a file (the checkout's bin script)."""
    here = Path(__file__).resolve()
    cand = here.parent.parent / "bin" / "wandlinux"
    return cand if cand.is_file() else None


def link_bin(dest_dir: Path | None = None) -> str:
    """Symlink dest_dir/wandlinux -> source_bin(); default ~/.local/bin."""
    dest_dir = (dest_dir or Path.home() / ".local/bin").expanduser()
    src = source_bin()
    if src is None:
        raise InstallError("no bin/wandlinux in checkout; cannot link")
    dest_dir.mkdir(parents=True, exist_ok=True)
    link = dest_dir / "wandlinux"
    if link.is_symlink():
        if link.resolve() == src.resolve():
            return f"already linked: {link}"
    if link.exists() or link.is_symlink():
        raise InstallError(
            f"{link} exists and is not our link; remove it first"
        )
    try:
        link.symlink_to(src)
    except OSError as e:
        raise InstallError(f"cannot symlink {link} -> {src}: {e}") from e
    msg = f"linked {link} -> {src}"
    if not on_path(dest_dir):
        msg += f" (note: {dest_dir} is not on PATH)"
    return msg


def on_path(d: Path, env: Mapping[str, str] | None = None) -> bool:
    """True if directory d appears in PATH."""
    path = (env or os.environ).get("PATH", "")
    d = str(d)
    return any(p == d for p in path.split(os.pathsep) if p)


def pipx_command() -> str | None:
    """'pipx install <quoted repo>' if pyproject.toml sits beside the package."""
    here = Path(__file__).resolve()
    repo = here.parent.parent
    if not (repo / "pyproject.toml").is_file():
        return None
    return f'pipx install "{repo}"'


def desktop_entry(exec_cmd: str) -> str:
    """Text of a wandlinux.desktop file launching `exec_cmd gui`."""
    return (
        "[Desktop Entry]\n"
        "Type=Application\n"
        "Name=WandLinux\n"
        "Comment=Run WeMod in a Proton prefix\n"
        f"Exec={exec_cmd} gui\n"
        "Icon=applications-games\n"
        "Terminal=false\n"
        "Categories=Game;Utility;\n"
    )


def write_desktop_entry(
    dest_dir: Path | None = None, exec_cmd: str | None = None
) -> str:
    """Write wandlinux.desktop to $XDG_DATA_HOME/applications (or ~/.local/share/applications)."""
    if exec_cmd is None:
        exec_cmd = shutil.which("wandlinux")
    if exec_cmd is None:
        sb = source_bin()
        if sb is None:
            raise InstallError("no wandlinux on PATH and no bin/wandlinux to exec")
        exec_cmd = str(sb)
    xdg = os.environ.get("XDG_DATA_HOME")
    dest_dir = (dest_dir or (Path(xdg) if xdg else Path.home() / ".local/share")
                / "applications").expanduser()
    dest_dir.mkdir(parents=True, exist_ok=True)
    target = dest_dir / "wandlinux.desktop"
    target.write_text(desktop_entry(exec_cmd), encoding="utf-8")
    try:
        target.chmod(target.stat().st_mode | stat.S_IXUSR)
    except OSError:
        pass
    return f"wrote {target}"
