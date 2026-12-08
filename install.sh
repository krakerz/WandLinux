#!/usr/bin/env bash
# Install or uninstall WandLinux into a user prefix (default: ~/.local).
set -euo pipefail

usage() {
    cat <<'EOF'
Usage: install.sh [OPTIONS]

Install WandLinux (CLI + GUI) from a release archive or source checkout.

Options:
  --prefix DIR     Install prefix (default: ~/.local)
  --no-desktop     Do not install wandlinux.desktop
  --uninstall      Remove installed files from PREFIX
  -h, --help       Show this help
EOF
}

prefix="${PREFIX:-$HOME/.local}"
install_desktop=1
uninstall=0

while [ $# -gt 0 ]; do
    case "$1" in
        --prefix)
            [ $# -ge 2 ] || { echo "error: --prefix requires a directory" >&2; exit 2; }
            prefix="$2"
            shift 2
            ;;
        --prefix=*)
            prefix="${1#--prefix=}"
            shift
            ;;
        --no-desktop)
            install_desktop=0
            shift
            ;;
        --uninstall)
            uninstall=1
            shift
            ;;
        -h|--help)
            usage
            exit 0
            ;;
        *)
            echo "error: unknown option: $1" >&2
            usage >&2
            exit 2
            ;;
    esac
done

prefix="${prefix%/}"
[ -n "$prefix" ] || { echo "error: empty --prefix" >&2; exit 2; }

bin_dir="$prefix/bin"
app_dir="$prefix/lib/wandlinux"
default_prefix="${HOME%/}/.local"
if [ "$prefix" = "$default_prefix" ]; then
    desktop_dir="${XDG_DATA_HOME:-$HOME/.local/share}/applications"
else
    desktop_dir="$prefix/share/applications"
fi

if [ "$uninstall" -eq 1 ]; then
    rm -f "$bin_dir/wandlinux" "$desktop_dir/wandlinux.desktop"
    if [ "$prefix" = "$default_prefix" ]; then
        rm -f "$HOME/.wandlinux"
    fi
    rm -rf "$app_dir"
    echo "Removed WandLinux from $prefix"
    exit 0
fi

command -v python3 >/dev/null 2>&1 || {
    echo "error: python3 is required (3.11+)" >&2
    exit 1
}
python3 -c 'import sys; sys.exit(0 if sys.version_info >= (3, 11) else 1)' || {
    echo "error: Python 3.11 or newer is required (found $(python3 -V 2>&1))" >&2
    exit 1
}

src_dir="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
[ -d "$src_dir/wandlinux" ] && [ -f "$src_dir/bin/wandlinux" ] || {
    echo "error: run install.sh from the WandLinux directory" >&2
    exit 1
}

rm -rf "$app_dir"
mkdir -p "$app_dir/wandlinux" "$app_dir/bin" "$bin_dir"

for f in "$src_dir"/wandlinux/*.py; do
    cp -f "$f" "$app_dir/wandlinux/"
done
cp -f "$src_dir/bin/wandlinux" "$app_dir/bin/wandlinux"
chmod 755 "$app_dir/bin/wandlinux"

ln -sfn "$app_dir/bin/wandlinux" "$bin_dir/wandlinux"
echo "Installed wandlinux -> $bin_dir/wandlinux"

if [ "$prefix" = "$default_prefix" ]; then
    cat > "$HOME/.wandlinux" <<EOF
#!/bin/sh
case "\${1:-}" in
    ""|-h|--help|--version)
        exec "$bin_dir/wandlinux" "\$@"
        ;;
esac
exec "$bin_dir/wandlinux" steam -- "\$@"
EOF
    chmod 755 "$HOME/.wandlinux"
    echo "Installed Steam wrapper -> $HOME/.wandlinux (Launch Option: ~/.wandlinux %command%)"
fi

if [ "$install_desktop" -eq 1 ]; then
    mkdir -p "$desktop_dir"
    cat > "$desktop_dir/wandlinux.desktop" <<EOF
[Desktop Entry]
Type=Application
Name=WandLinux
Comment=Run WeMod in a Proton prefix
Exec=$bin_dir/wandlinux gui
Icon=applications-games
Terminal=false
Categories=Game;Utility;
EOF
    chmod 755 "$desktop_dir/wandlinux.desktop"
    echo "Installed desktop entry -> $desktop_dir/wandlinux.desktop"
fi

case ":$PATH:" in
    *":$bin_dir:"*) ;;
    *) echo "Note: $bin_dir is not on your PATH. Add it or run $bin_dir/wandlinux" ;;
esac
