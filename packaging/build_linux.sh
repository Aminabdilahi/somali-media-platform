#!/usr/bin/env bash
# Build the Linux executable bundle and the portable USB distribution.
# Run on Linux (PyInstaller does not cross-compile). For the widest
# compatibility, build on the OLDEST distribution you want to support: the
# bundle links against that system's glibc and runs on newer ones.
set -euo pipefail
cd "$(dirname "$0")/.."

PY=${PYTHON:-python3}
if [ ! -d .venv-build ]; then
    "$PY" -m venv .venv-build
fi
. .venv-build/bin/activate
python -m pip install --upgrade pip
python -m pip install -r requirements-dev.txt

python -m pytest -q
pyinstaller --noconfirm --clean --distpath dist --workpath build/pyinstaller packaging/snapcast.spec

ARGS=(--bundle "linux=dist/SnapCast")
if [ -n "${WINDOWS_BUNDLE:-}" ]; then
    ARGS+=(--bundle "windows=$WINDOWS_BUNDLE")
fi
python packaging/make_portable.py "${ARGS[@]}" --zip
echo
echo "Linux bundle:          dist/SnapCast/SnapCast"
echo "Portable distribution: dist/SnapCast-USB/  (copy its contents to the USB drive)"
