"""Share WeMod's login/userdata across prefixes via a symlink."""

from __future__ import annotations

import json
import math
import os
import shutil
import tempfile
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


def _bounds_invalid(bounds: object, screen: tuple[int, int] | None) -> str | None:
    """Return a short reason if saved window ``bounds`` should be cleared."""
    if not isinstance(bounds, dict):
        return "malformed"
    vals: dict[str, float] = {}
    for key in ("x", "y", "width", "height"):
        val = bounds.get(key)
        if isinstance(val, bool) or not isinstance(val, (int, float)) or not math.isfinite(val):
            return "malformed"
        vals[key] = float(val)
    x, y, width, height = vals["x"], vals["y"], vals["width"], vals["height"]
    if width < 200 or height < 200:
        return f"{int(width)}x{int(height)} too small"
    if x < 0 or y < 0:
        return f"offscreen ({int(x)},{int(y)})"
    if screen is not None:
        sw, sh = screen
        if sw > 0 and sh > 0:
            if width > sw or height > sh:
                return f"{int(width)}x{int(height)} > {sw}x{sh}"
            if x >= sw or y >= sh or x + width > sw or y + height > sh:
                return f"{int(width)}x{int(height)}+{int(x)}+{int(y)} outside {sw}x{sh}"
    elif x > 10000 or y > 10000 or width > 10000 or height > 10000:
        return "out of range"
    return None


def sanitize_window_bounds(
    userdata_dir: Path | None = None,
    *,
    app_dir: str = "WeMod",
    screen: tuple[int, int] | None = None,
    dry_run: bool = False,
) -> str | None:
    """Clear invalid or offscreen window bounds from ``App/init.json``."""
    path = (userdata_dir or shared_userdata_dir(app_dir)) / "App" / "init.json"
    if not path.is_file():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    if not isinstance(data, dict):
        return None
    windows = data.get("windows")
    if not isinstance(windows, dict):
        return None
    bad: list[tuple[str, dict, str]] = []
    for name, cfg in windows.items():
        if isinstance(cfg, dict) and "bounds" in cfg:
            reason = _bounds_invalid(cfg["bounds"], screen)
            if reason is not None:
                bad.append((name, cfg, reason))
    if not bad:
        return None
    summary = ", ".join(f"{name}: {reason}" for name, _cfg, reason in bad)
    if dry_run:
        return f"[dry-run] would clear window bounds in {path} ({summary})"
    for _name, cfg, _reason in bad:
        cfg.pop("bounds", None)
    tmp_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            dir=path.parent,
            prefix="init.",
            suffix=".tmp",
            delete=False,
        ) as f:
            tmp_path = Path(f.name)
            json.dump(data, f, indent=2)
            f.write("\n")
        os.replace(tmp_path, path)
    except OSError:
        if tmp_path is not None:
            try:
                tmp_path.unlink(missing_ok=True)
            except OSError:
                pass
        return None
    return f"cleared window bounds in {path} ({summary})"
