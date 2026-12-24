#!/usr/bin/env bash
# Build local release packages (mirrors .github/workflows/ci-build.yml):
#   dist/wandlinux-v<ver>.tar.gz
#   dist/wandlinux-decky-v<ver>.zip
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
OUT="$ROOT/dist"
ONLY=""
RUN_TESTS=1

while [ $# -gt 0 ]; do
  case "$1" in
    --out) OUT="$2"; shift 2 ;;
    --only) ONLY="$2"; shift 2 ;;
    --no-test|--skip-tests) RUN_TESTS=0; shift ;;
    -h|--help)
      echo "Usage: $0 [--out DIR] [--only linux|decky] [--skip-tests]"
      exit 0 ;;
    *) echo "Unknown argument: $1" >&2; exit 2 ;;
  esac
done

VERSION="$(grep -m1 '^__version__' "$ROOT/wandlinux/__init__.py" | sed -E 's/__version__ = "(.*)"/\1/')"
[ -n "$VERSION" ] || { echo "error: could not resolve __version__" >&2; exit 1; }
mkdir -p "$OUT"
STAGE="$(mktemp -d)"
trap 'rm -rf "$STAGE"' EXIT

if [ "$RUN_TESTS" -eq 1 ]; then
  echo "==> Running unit tests"
  python3 -m unittest discover -s "$ROOT/wandlinux/tests" -q
  python3 -m unittest discover -s "$ROOT/decky-plugin/tests" -q
fi

if [ -z "$ONLY" ] || [ "$ONLY" = "linux" ]; then
  echo "==> Packaging wandlinux-v$VERSION.tar.gz"
  b="$STAGE/wandlinux-v$VERSION"
  mkdir -p "$b/wandlinux" "$b/bin"
  cp "$ROOT"/wandlinux/*.py "$b/wandlinux/"
  cp "$ROOT/bin/wandlinux" "$b/bin/wandlinux" && chmod 755 "$b/bin/wandlinux"
  cp "$ROOT/install.sh" "$b/install.sh" && chmod 755 "$b/install.sh"
  cp "$ROOT/INSTALL.txt" "$ROOT/README.md" "$ROOT/CHANGELOG.md" "$ROOT/LICENSE" "$ROOT/pyproject.toml" "$b/"
  tar -czf "$OUT/wandlinux-v$VERSION.tar.gz" -C "$STAGE" "wandlinux-v$VERSION"
  # Smoke-test install/uninstall into temp prefix
  "$b/install.sh" --prefix "$STAGE/pfx" >/dev/null
  "$STAGE/pfx/bin/wandlinux" --version
  "$b/install.sh" --prefix "$STAGE/pfx" --uninstall >/dev/null
fi

if [ -z "$ONLY" ] || [ "$ONLY" = "decky" ]; then
  echo "==> Building & packaging wandlinux-decky-v$VERSION.zip"
  (
    cd "$ROOT/decky-plugin"
    [ -d node_modules ] || pnpm install --no-frozen-lockfile
    pnpm run typecheck
    pnpm run build
  )
  d="$STAGE/decky/WandLinux"
  mkdir -p "$d"
  cp -r "$ROOT/decky-plugin/dist" "$ROOT/decky-plugin/plugin.json" \
    "$ROOT/decky-plugin/package.json" "$ROOT/decky-plugin/main.py" \
    "$ROOT/decky-plugin/updater.py" "$ROOT/CHANGELOG.md" \
    "$ROOT/decky-plugin/README.md" "$d/"
  z="$OUT/wandlinux-decky-v$VERSION.zip"
  rm -f "$z"
  if command -v zip >/dev/null 2>&1; then
    (cd "$STAGE/decky" && zip -qr "$z" WandLinux)
  else
    python3 -c 'import pathlib, sys, zipfile
root, out = pathlib.Path(sys.argv[1]), sys.argv[2]
with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as zf:
    for p in sorted(root.rglob("*")):
        if p.is_file(): zf.write(p, p.relative_to(root.parent))' "$d" "$z"
  fi
fi

echo "==> Done:"
ls -lh "$OUT"/wandlinux-*"v$VERSION".* 2>/dev/null || true
