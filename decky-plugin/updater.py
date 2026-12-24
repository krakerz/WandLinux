"""Decky plugin & WandLinux CLI self-updater (stdlib only).

Checks GitHub releases, verifies SHA-256 & archive structure, and swaps files atomically.
"""

from __future__ import annotations

import hashlib
import io
import json
import os
import re
import shutil
import ssl
import subprocess
import sys
import tarfile
import urllib.request
import zipfile
from collections.abc import Callable
from pathlib import Path, PurePosixPath

DEFAULT_API_URL = "https://api.github.com/repos/krakerz/WandLinux/releases/latest"
DOWNLOAD_PREFIX = "https://github.com/krakerz/WandLinux/releases/download/"
MAX_JSON = 1 * 1024 * 1024
MAX_ARCHIVE = 20 * 1024 * 1024

_REQUIRED_DECKY_FILES = ("main.py", "plugin.json", "package.json", "dist/index.js", "updater.py")
_REQUIRED_WANDLINUX_FILES = ("install.sh", "bin/wandlinux", "wandlinux/__init__.py")

_CA_BUNDLES = (
    "/etc/ssl/certs/ca-certificates.crt",
    "/etc/ssl/cert.pem",
    "/etc/pki/tls/certs/ca-bundle.crt",
    "/etc/ssl/ca-bundle.pem",
)

_CHANGELOG_HEADING_RE = re.compile(r"^## \[([^\]]+)\]")


class UpdateError(Exception):
    pass


def api_url() -> str:
    return os.environ.get("WANDLINUX_UPDATE_URL") or DEFAULT_API_URL


def allowed_download_url(url: str) -> bool:
    if os.environ.get("WANDLINUX_UPDATE_URL"):
        return url.startswith(("https://", "http://127.0.0.1", "http://localhost"))
    return url.startswith(DOWNLOAD_PREFIX)


def parse_version(raw: str) -> tuple[int, ...]:
    core = raw.strip().lstrip("vV").split("-", 1)[0].split("+", 1)[0]
    parts = core.split(".")
    if not parts or any(not p.isdigit() for p in parts):
        raise ValueError(f"Invalid version: {raw!r}")
    return tuple(int(p) for p in parts)


def _ssl_context() -> ssl.SSLContext:
    # Decky's bundled Python (PyInstaller) may point OpenSSL at a missing build-host CA path.
    ctx = ssl.create_default_context()
    if ctx.cert_store_stats().get("x509_ca", 0) > 0:
        return ctx
    for path in _CA_BUNDLES:
        if os.path.isfile(path):
            ctx.load_verify_locations(cafile=path)
            return ctx
    try:
        import certifi  # type: ignore[import-not-found]

        ctx.load_verify_locations(cafile=certifi.where())
    except ImportError:
        pass
    return ctx


def download(url: str, timeout: float = 60, max_bytes: int | None = None) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": "WandLinux-Decky"})
    ctx = _ssl_context() if url.startswith("https://") else None
    with urllib.request.urlopen(req, timeout=timeout, context=ctx) as resp:  # noqa: S310
        if max_bytes is not None:
            cl = resp.headers.get("Content-Length")
            if cl is not None and int(cl) > max_bytes:
                raise ValueError(f"Download exceeds {max_bytes} bytes")
            data = resp.read(max_bytes + 1)
            if len(data) > max_bytes:
                raise ValueError(f"Download exceeds {max_bytes} bytes")
            return data
        return resp.read()


def _is_newer(latest: str, current: str | None) -> bool:
    if not current:
        return False
    try:
        return parse_version(latest) > parse_version(current)
    except ValueError:
        return False


def check(decky_version: str | None, wandlinux_version: str | None) -> dict:
    raw = download(api_url(), timeout=15, max_bytes=MAX_JSON)
    release = json.loads(raw.decode("utf-8"))
    tag = str(release.get("tag_name") or "").strip()
    if not tag:
        raise UpdateError("Release response missing tag_name")
    latest = tag.lstrip("vV")
    release_url = release.get("html_url")
    notes = str(release.get("body") or "").strip() or None
    assets = release.get("assets") or []

    decky_asset_name = f"wandlinux-decky-v{latest}.zip"
    wand_asset_name = f"wandlinux-v{latest}.tar.gz"
    decky_asset = next((a for a in assets if a.get("name") == decky_asset_name), None)
    wand_asset = next((a for a in assets if a.get("name") == wand_asset_name), None)

    decky_available = False
    decky_dl: str | None = None
    decky_digest: str | None = None
    if _is_newer(latest, decky_version) and decky_asset and decky_asset.get("browser_download_url"):
        dl_url = str(decky_asset["browser_download_url"])
        if not allowed_download_url(dl_url):
            raise UpdateError(f"Refusing untrusted download URL: {dl_url}")
        decky_available = True
        decky_dl = dl_url
        decky_digest = decky_asset.get("digest")

    wand_needs_update = (not wandlinux_version) or _is_newer(latest, wandlinux_version)
    wand_available = False
    wand_dl: str | None = None
    wand_digest: str | None = None
    if wand_needs_update and wand_asset and wand_asset.get("browser_download_url"):
        dl_url = str(wand_asset["browser_download_url"])
        if not allowed_download_url(dl_url):
            raise UpdateError(f"Refusing untrusted download URL: {dl_url}")
        wand_available = True
        wand_dl = dl_url
        wand_digest = wand_asset.get("digest")

    return {
        "latest": latest,
        "decky_available": decky_available,
        "decky_download_url": decky_dl,
        "decky_digest": decky_digest,
        "wandlinux_available": wand_available,
        "wandlinux_download_url": wand_dl,
        "wandlinux_digest": wand_digest,
        "release_url": release_url,
        "release_notes": notes,
    }


def local_changelog(plugin_dir: Path) -> tuple[str | None, str | None]:
    try:
        text = (plugin_dir / "CHANGELOG.md").read_text(encoding="utf-8")
    except OSError:
        return (None, None)

    ver: str | None = None
    body_lines: list[str] = []
    for line in text.splitlines():
        m = _CHANGELOG_HEADING_RE.match(line)
        if m:
            if ver is not None:
                break
            candidate = m.group(1).strip()
            if candidate.lower() != "unreleased":
                ver = candidate
            continue
        if ver is not None:
            body_lines.append(line)

    body = "\n".join(body_lines).strip()
    if not ver or not body:
        return (None, None)
    return (ver, body)


def _verify_digest(data: bytes, digest: str | None) -> None:
    if not digest:
        return
    expected = digest.split(":", 1)[1] if digest.startswith("sha256:") else digest
    actual = hashlib.sha256(data).hexdigest()
    if actual.lower() != expected.lower():
        raise UpdateError("Download failed the SHA-256 check, nothing was installed")


def _validate_decky_zip(zf: zipfile.ZipFile) -> None:
    names: set[str] = set()
    for info in zf.infolist():
        fname = info.filename
        if fname.startswith("/") or os.path.isabs(fname):
            raise UpdateError(f"Unsafe absolute path in archive: {fname}")
        parts = PurePosixPath(fname).parts
        if ".." in parts:
            raise UpdateError(f"Unsafe path traversal in archive: {fname}")
        if (info.external_attr >> 16) & 0o170000 == 0o120000:
            raise UpdateError(f"Unsafe symlink in archive: {fname}")
        if not parts or parts[0] != "WandLinux":
            raise UpdateError(f"Unexpected root entry in archive: {fname}")
        rel = "/".join(parts[1:])
        if rel:
            names.add(rel)

    missing = [req for req in _REQUIRED_DECKY_FILES if req not in names]
    if missing:
        raise UpdateError(
            f"Archive is missing required WandLinux Decky plugin files: {', '.join(missing)}"
        )


_PERM_HINT = (
    "Permission denied updating the Decky plugin directory. "
    "Reinstall WandLinux once via Decky Store, Developer 'Install Plugin from URL', "
    "or sudo to enable in-app updates."
)


def install_decky(download_url: str, plugin_dir: Path, digest: str | None = None) -> None:
    if not allowed_download_url(download_url):
        raise UpdateError(f"Refusing untrusted download URL: {download_url}")

    try:
        data = download(download_url, timeout=60, max_bytes=MAX_ARCHIVE)
    except Exception as exc:
        raise UpdateError(f"Download failed: {exc}") from exc

    _verify_digest(data, digest)

    stage = plugin_dir.parent / ".WandLinux.update-stage"
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as zf:
            _validate_decky_zip(zf)
            shutil.rmtree(stage, ignore_errors=True)
            try:
                stage.mkdir(parents=True, exist_ok=True)
                zf.extractall(stage)
            except PermissionError as exc:
                shutil.rmtree(stage, ignore_errors=True)
                raise UpdateError(f"{_PERM_HINT} ({exc})") from exc
            except Exception as exc:
                shutil.rmtree(stage, ignore_errors=True)
                raise UpdateError(f"Extraction failed: {exc}") from exc
    except zipfile.BadZipFile as exc:
        raise UpdateError(f"Invalid zip archive: {exc}") from exc

    extracted = stage / "WandLinux"
    if not (extracted / "main.py").is_file() or not (extracted / "updater.py").is_file():
        shutil.rmtree(stage, ignore_errors=True)
        raise UpdateError("Extracted archive is incomplete")

    prev = plugin_dir.parent / ".WandLinux.prev"
    try:
        if prev.exists():
            shutil.rmtree(prev)
        os.rename(plugin_dir, prev)
        try:
            os.rename(extracted, plugin_dir)
        except Exception as exc:
            if prev.exists() and not plugin_dir.exists():
                os.rename(prev, plugin_dir)
            if isinstance(exc, PermissionError):
                raise UpdateError(f"{_PERM_HINT} ({exc})") from exc
            raise UpdateError(f"Could not swap plugin directory: {exc}") from exc
    except PermissionError as exc:
        raise UpdateError(f"{_PERM_HINT} ({exc})") from exc
    finally:
        shutil.rmtree(stage, ignore_errors=True)


def _validate_wandlinux_tar(tf: tarfile.TarFile, expected_root: str | None = None) -> str:
    roots: set[str] = set()
    names: set[str] = set()
    for member in tf.getmembers():
        mname = member.name
        if mname.startswith("/") or os.path.isabs(mname):
            raise UpdateError(f"Unsafe absolute path in archive: {mname}")
        if not (member.isdir() or member.isreg()):
            raise UpdateError(f"Unsafe member type in archive: {mname}")
        parts = PurePosixPath(mname).parts
        if ".." in parts:
            raise UpdateError(f"Unsafe path traversal in archive: {mname}")
        if not parts:
            continue
        root = parts[0]
        if expected_root is not None:
            if root != expected_root:
                raise UpdateError(f"Unexpected root entry in archive: {mname}")
        elif not root.startswith("wandlinux-v"):
            raise UpdateError(f"Unexpected root entry in archive: {mname}")
        roots.add(root)
        rel = "/".join(parts[1:])
        if rel:
            names.add(rel)

    if len(roots) != 1:
        raise UpdateError("Archive must contain a single wandlinux-v* root directory")

    missing = [req for req in _REQUIRED_WANDLINUX_FILES if req not in names]
    if missing:
        raise UpdateError(
            f"Archive is missing required WandLinux files: {', '.join(missing)}"
        )
    return next(iter(roots))


def install_wandlinux(
    download_url: str,
    user_home: Path,
    run_install: Callable[[Path], tuple[bool, str]],
    digest: str | None = None,
) -> None:
    if not allowed_download_url(download_url):
        raise UpdateError(f"Refusing untrusted download URL: {download_url}")

    try:
        data = download(download_url, timeout=60, max_bytes=MAX_ARCHIVE)
    except Exception as exc:
        raise UpdateError(f"Download failed: {exc}") from exc

    _verify_digest(data, digest)

    stage = user_home / ".local/state/wandlinux/update-stage"
    try:
        try:
            with tarfile.open(fileobj=io.BytesIO(data), mode="r:gz") as tf:
                root = _validate_wandlinux_tar(tf)
                shutil.rmtree(stage, ignore_errors=True)
                stage.mkdir(parents=True, exist_ok=True)
                stage.chmod(0o755)
                if sys.version_info >= (3, 12):
                    tf.extractall(stage, filter="data")
                else:
                    tf.extractall(stage)
        except (tarfile.TarError, OSError) as exc:
            if isinstance(exc, UpdateError):
                raise
            raise UpdateError(f"Invalid tar.gz archive: {exc}") from exc

        extracted = stage / root
        install_sh = extracted / "install.sh"
        wand_bin = extracted / "bin" / "wandlinux"
        if not install_sh.is_file() or not wand_bin.is_file():
            raise UpdateError("Extracted WandLinux archive is incomplete")
        install_sh.chmod(0o755)
        wand_bin.chmod(0o755)

        ok, err = run_install(install_sh)
        if not ok:
            raise UpdateError(f"WandLinux install failed: {err}")
    finally:
        shutil.rmtree(stage, ignore_errors=True)


def clean_up_previous(plugin_dir: Path, user_home: Path | None = None) -> None:
    for name in (".WandLinux.prev", ".WandLinux.update-stage"):
        target = plugin_dir.parent / name
        if target.exists():
            shutil.rmtree(target, ignore_errors=True)
    if user_home is not None:
        stage = user_home / ".local/state/wandlinux/update-stage"
        if stage.exists():
            shutil.rmtree(stage, ignore_errors=True)


def restart_decky() -> None:
    subprocess.Popen(
        ["sh", "-c", "sleep 0.5 && systemctl restart plugin_loader"],
        start_new_session=True,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
