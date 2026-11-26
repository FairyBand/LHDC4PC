#!/usr/bin/env bash
set -euo pipefail

if [ $# -lt 1 ]; then
    echo "Usage: $0 <android_ota.zip> [output_dir]" >&2
    exit 1
fi

OTA_ZIP="$(realpath "$1")"
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$SCRIPT_DIR/.." && pwd)"
OUT_DIR="${2:-$REPO_ROOT/extracted}"

if [ ! -f "$OTA_ZIP" ]; then
    echo "ERROR: OTA archive not found: $OTA_ZIP" >&2
    exit 1
fi

IMG_DIR="$OUT_DIR/images"
SYS_DIR="$OUT_DIR/rom_system"
SYSROOT="$OUT_DIR/sysroot"
mkdir -p "$IMG_DIR" "$SYS_DIR" "$SYSROOT/apex/com.android.runtime/bin" \
         "$SYSROOT/apex/com.android.runtime/lib64/bionic" \
         "$SYSROOT/system/bin" "$SYSROOT/system/lib64"

echo "[1/3] Extracting system.img from $OTA_ZIP..."
python3 "$SCRIPT_DIR/payload_extract.py" "$OTA_ZIP" --partitions system --out "$IMG_DIR"

echo "[2/3] Unpacking EROFS system.img..."
python3 "$SCRIPT_DIR/erofs_tool.py" extract "$IMG_DIR/system.img" "$SYS_DIR"

echo "[3/3] Assembling ARM64 Bionic sysroot in $SYSROOT..."
find_first() {
    local name="$1"
    find "$SYS_DIR" -name "$name" -type f 2>/dev/null | head -n 1
}

copy_req() {
    local name="$1"
    local dst="$2"
    local src
    src="$(find_first "$name")"
    if [ -z "$src" ]; then
        echo "WARNING: $name not found in system.img (may live in system_ext/vendor/apex)" >&2
        return 0
    fi
    cp -f "$src" "$dst"
}

copy_req "linker64"          "$SYSROOT/apex/com.android.runtime/bin/linker64"
chmod +x "$SYSROOT/apex/com.android.runtime/bin/linker64" 2>/dev/null || true

for lib in libc.so libm.so libdl.so ld-android.so; do
    copy_req "$lib" "$SYSROOT/apex/com.android.runtime/lib64/bionic/$lib"
done

for lib in liblhdc.so liblhdcBT_enc.so liblhdcv5.so liblhdcv5BT_enc.so \
           liblog.so libstdc++.so libcutils.so libc++.so libbase.so; do
    copy_req "$lib" "$SYSROOT/system/lib64/$lib"
done

ln -sfn ../../apex/com.android.runtime/bin/linker64 "$SYSROOT/system/bin/linker64"
for lib in libc.so libm.so libdl.so ld-android.so; do
    ln -sfn "../../apex/com.android.runtime/lib64/bionic/$lib" "$SYSROOT/system/lib64/$lib"
done

echo "Done. Sysroot assembled at: $SYSROOT"
