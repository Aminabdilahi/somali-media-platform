#!/bin/sh
# SnapCast USB Manager - Linux launcher.
# Works from any mount point. FAT/exFAT drives are often mounted without exec
# permission ("noexec"), so this script is meant to be run as: sh SnapCast.sh
HERE=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
BIN="$HERE/Core/linux/SnapCast"
if [ -f "$BIN" ]; then
    if [ -x "$BIN" ]; then
        exec "$BIN" "$@"
    fi
    echo "The drive is mounted with 'noexec', so programs on it cannot be started directly." >&2
    echo "Either remount it with exec permission, or copy SnapCast to this computer, e.g.:" >&2
    echo "  cp -r \"$HERE/Core/linux\" ~/.local/share/snapcast-runtime && SNAPCAST_HOME=\"$HERE\" ~/.local/share/snapcast-runtime/SnapCast" >&2
    echo "Falling back to the source version if Python 3 and PySide6 are available..." >&2
fi
if command -v python3 >/dev/null 2>&1 && python3 -c "import PySide6" >/dev/null 2>&1; then
    exec python3 "$HERE/SnapCast.py" "$@"
fi
echo "SnapCast needs either Core/linux/SnapCast (bundled build) or python3 with PySide6:" >&2
echo "  python3 -m pip install --user PySide6-Essentials" >&2
echo "  (or install your distribution's PySide6 package, where one exists, e.g. python3-pyside6 on Fedora)" >&2
exit 1
