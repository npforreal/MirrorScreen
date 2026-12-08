#!/bin/zsh
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "$0")/.." && pwd)"
PYTHON="${PYTHON:-$ROOT_DIR/.venv/bin/python}"

if [[ ! -x "$PYTHON" ]]; then
    print -u2 "Python environment not found: $PYTHON"
    print -u2 "Create it and install the project dependencies first."
    exit 1
fi

if ! "$PYTHON" -m PyInstaller --version >/dev/null 2>&1; then
    print -u2 "PyInstaller is not installed in $PYTHON"
    print -u2 "Install it with: $PYTHON -m pip install pyinstaller"
    exit 1
fi

rm -rf "$ROOT_DIR/build" "$ROOT_DIR/dist"

# Build the macOS icon set from the one PNG asset used by the app itself.
ICON_PNG="$ROOT_DIR/src/mirror_screen/assets/icon.png"
ICONSET="$ROOT_DIR/build/mirror-screen.iconset"
ICON_ICNS="$ROOT_DIR/build/mirror-screen.icns"
mkdir -p "$ICONSET"
for size in 16 32 128 256 512; do
    sips -z "$size" "$size" "$ICON_PNG" \
        --out "$ICONSET/icon_${size}x${size}.png" >/dev/null
    sips -z "$((size * 2))" "$((size * 2))" "$ICON_PNG" \
        --out "$ICONSET/icon_${size}x${size}@2x.png" >/dev/null
done
iconutil -c icns "$ICONSET" -o "$ICON_ICNS"

"$PYTHON" -m PyInstaller \
    --noconfirm \
    --clean \
    --windowed \
    --name "Mirror Screen" \
    --icon "$ICON_ICNS" \
    --osx-bundle-identifier com.ntnpiuh.mirrorscreen \
    --paths "$ROOT_DIR/src" \
    --add-data "$ICON_PNG:mirror_screen/assets" \
    --distpath "$ROOT_DIR/dist" \
    --workpath "$ROOT_DIR/build" \
    --specpath "$ROOT_DIR/build" \
    "$ROOT_DIR/packaging/macos_entry.py"

# macOS asks before an app may reach the local network (device search, Wi-Fi).
APP_PATH="$ROOT_DIR/dist/Mirror Screen.app"
plutil -replace NSLocalNetworkUsageDescription \
    -string "Mirror Screen looks for your Android phone on the local network." \
    "$APP_PATH/Contents/Info.plist"
# Editing Info.plist invalidates PyInstaller's ad-hoc signature.
codesign --force --deep --sign - "$APP_PATH"

ARCH="$(uname -m)"
ZIP_PATH="$ROOT_DIR/dist/Mirror-Screen-macos-$ARCH.zip"
CHECKSUM_PATH="$ROOT_DIR/dist/SHA256SUMS.txt"
rm -f "$ZIP_PATH"
ditto -c -k --sequesterRsrc --keepParent \
    "$ROOT_DIR/dist/Mirror Screen.app" "$ZIP_PATH"
shasum -a 256 "$ZIP_PATH" > "$CHECKSUM_PATH"

print "Created: $ROOT_DIR/dist/Mirror Screen.app"
print "Created: $ZIP_PATH"
print "Created: $CHECKSUM_PATH"