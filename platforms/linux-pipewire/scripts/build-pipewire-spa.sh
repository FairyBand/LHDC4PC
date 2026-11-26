#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PW_PORT_DIR="$(cd "$SCRIPT_DIR/.." && pwd)"
REPO_ROOT="$(cd "$PW_PORT_DIR/../.." && pwd)"

PW_VER="${PW_VER:-1.6.11}"
WORK_DIR="$REPO_ROOT/work"
PW_SRC="$WORK_DIR/pipewire-$PW_VER"
PW_TAR="$WORK_DIR/pipewire-$PW_VER.tar.gz"
PATCH_FILE="$PW_PORT_DIR/patches/pipewire-1.6.11-lhdc.patch"

# 1. Build backend bridge static library
make -C "$REPO_ROOT/backends/android-bionic-qemu" worker client

# 2. Prepare PipeWire source tree if needed
mkdir -p "$WORK_DIR"
if [ ! -d "$PW_SRC" ]; then
    if [ ! -f "$PW_TAR" ]; then
        echo "ERROR: $PW_TAR not found. Download pipewire-$PW_VER.tar.gz into $WORK_DIR first." >&2
        exit 1
    fi
    tar -xzf "$PW_TAR" -C "$WORK_DIR"
fi

# 3. Apply LHDC patch if not yet applied
if ! grep -q "SPA_BLUETOOTH_AUDIO_CODEC_LHDC_V5" "$PW_SRC/spa/include/spa/param/bluetooth/audio.h"; then
    patch -d "$PW_SRC" -p1 < "$PATCH_FILE"
fi

# 4. Sync our codec source into PipeWire tree
cp -f "$PW_PORT_DIR/spa/a2dp-codec-lhdc.c" "$PW_SRC/spa/plugins/bluez5/a2dp-codec-lhdc.c"

# 5. Use ASCII symlink to avoid Meson/pkg-config UTF-8 issues on non-ASCII workspace paths
ln -sfn "$REPO_ROOT" /tmp/lhdc4pc_repo_link
if [ -d "$WORK_DIR/compat-sysroot" ]; then
    ln -sfn "$WORK_DIR/compat-sysroot" /tmp/lhdc4pc_compat
    export PKG_CONFIG_PATH="/tmp/lhdc4pc_compat/lib64/pkgconfig${PKG_CONFIG_PATH:+:$PKG_CONFIG_PATH}"
fi

if [ ! -d "$PW_SRC/build" ]; then
    meson setup "$PW_SRC/build" "$PW_SRC" \
        --prefix=/usr \
        -Dsession-managers=[] \
        -Dbluez5=enabled \
        -Dlhdc-root=/tmp/lhdc4pc_repo_link
else
    meson configure "$PW_SRC/build" \
        -Dsession-managers=[] \
        -Dbluez5=enabled \
        -Dlhdc-root=/tmp/lhdc4pc_repo_link
fi

ninja -C "$PW_SRC/build" \
    spa/plugins/bluez5/libspa-bluez5.so \
    spa/plugins/bluez5/libspa-codec-bluez5-lhdc.so

mkdir -p "$PW_PORT_DIR/build"
install -m 755 "$PW_SRC/build/spa/plugins/bluez5/libspa-bluez5.so" "$PW_PORT_DIR/build/libspa-bluez5.so"
install -m 755 "$PW_SRC/build/spa/plugins/bluez5/libspa-codec-bluez5-lhdc.so" "$PW_PORT_DIR/build/libspa-codec-bluez5-lhdc.so"

echo "Built PipeWire SPA plugins in $PW_PORT_DIR/build/"
