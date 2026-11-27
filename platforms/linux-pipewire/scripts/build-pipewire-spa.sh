#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PW_PORT_DIR="$(cd "$SCRIPT_DIR/.." && pwd)"
REPO_ROOT="$(cd "$PW_PORT_DIR/../.." && pwd)"

BACKEND="auto"
PW_VER="${PW_VER:-}"

while [ $# -gt 0 ]; do
    case "$1" in
        --backend)
            BACKEND="${2:?missing value for --backend}"
            shift 2
            ;;
        --pw-ver)
            PW_VER="${2:?missing value for --pw-ver}"
            shift 2
            ;;
        -h|--help)
            echo "Usage: $0 [--backend auto|opensource|native|ipc] [--pw-ver X.Y.Z]"
            exit 0
            ;;
        *)
            echo "Unknown argument: $1" >&2
            exit 1
            ;;
    esac
done

if [ "$BACKEND" != "auto" ] && [ "$BACKEND" != "opensource" ] && [ "$BACKEND" != "native" ] && [ "$BACKEND" != "ipc" ]; then
    echo "ERROR: --backend must be 'auto', 'opensource', 'native', or 'ipc'" >&2
    exit 1
fi

if [ -z "$PW_VER" ]; then
    if command -v pkg-config >/dev/null 2>&1 && pkg-config --exists libpipewire-0.3; then
        PW_VER="$(pkg-config --modversion libpipewire-0.3)"
    elif command -v pipewire >/dev/null 2>&1; then
        PW_VER="$(pipewire --version | awk '/Compiled with libpipewire/{print $NF; exit}')"
    fi
fi
PW_VER="${PW_VER:-1.6.11}"
echo "[build-pipewire-spa] Target PipeWire=$PW_VER, backend=$BACKEND, arch=$(uname -m)"

WORK_DIR="$REPO_ROOT/work"
PW_SRC="$WORK_DIR/pipewire-$PW_VER"
PW_TAR="$WORK_DIR/pipewire-$PW_VER.tar.gz"

# 1. Build selected encoder backend static/shared libraries
HAS_NATIVE_SO=0
if [ "$BACKEND" = "auto" ]; then
    make -C "$REPO_ROOT/backends/opensource-lhdcv5" all
    if [ -f "$REPO_ROOT/extracted/libs/liblhdcv5.so" ] || [ -f "$REPO_ROOT/extracted/sysroot/system/lib64/liblhdcv5.so" ]; then
        echo "[build-pipewire-spa] Extracted OEM libs found; building Native AOT upgrade module..."
        make -C "$REPO_ROOT/backends/native-aot" all
        HAS_NATIVE_SO=1
    else
        echo "[build-pipewire-spa] No extracted OEM libs found; using pure open-source C99 LHDC V5."
    fi
elif [ "$BACKEND" = "opensource" ]; then
    make -C "$REPO_ROOT/backends/opensource-lhdcv5" all
elif [ "$BACKEND" = "native" ]; then
    make -C "$REPO_ROOT/backends/native-aot" all
else
    make -C "$REPO_ROOT/backends/android-bionic-qemu" worker client
fi

# 2. Prepare PipeWire source tree (download tarball if not cached)
mkdir -p "$WORK_DIR"
if [ ! -d "$PW_SRC" ]; then
    if [ ! -f "$PW_TAR" ]; then
        URL="https://gitlab.freedesktop.org/pipewire/pipewire/-/archive/$PW_VER/pipewire-$PW_VER.tar.gz"
        echo "[build-pipewire-spa] Downloading $URL..."
        if command -v curl >/dev/null 2>&1; then
            curl -fL "$URL" -o "$PW_TAR"
        elif command -v wget >/dev/null 2>&1; then
            wget -O "$PW_TAR" "$URL"
        else
            echo "ERROR: curl/wget not found; place pipewire-$PW_VER.tar.gz in $WORK_DIR" >&2
            exit 1
        fi
    fi
    tar -xzf "$PW_TAR" -C "$WORK_DIR"
fi

# 3. Apply version-agnostic LHDC patch & sync codec source
python3 "$SCRIPT_DIR/patch-pipewire.py" "$PW_SRC"
cp -f "$PW_PORT_DIR/spa/a2dp-codec-lhdc.c" "$PW_SRC/spa/plugins/bluez5/a2dp-codec-lhdc.c"

# 4. Detect distro libdir and use ASCII symlink to avoid Meson UTF-8 issues
LIBDIR="lib"
if command -v pkg-config >/dev/null 2>&1 && pkg-config --exists libspa-0.2; then
    SPA_PC_DIR="$(pkg-config --variable=plugindir libspa-0.2)"
    if [[ "$SPA_PC_DIR" == */lib64/* ]]; then
        LIBDIR="lib64"
    elif [[ "$SPA_PC_DIR" =~ /(lib/[^/]+-linux-gnu)/ ]]; then
        LIBDIR="${BASH_REMATCH[1]}"
    fi
elif [ -d /usr/lib64/spa-0.2 ]; then
    LIBDIR="lib64"
fi

ln -sfn "$REPO_ROOT" /tmp/lhdc4pc_repo_link
if [ -d "$WORK_DIR/compat-sysroot" ]; then
    ln -sfn "$WORK_DIR/compat-sysroot" /tmp/lhdc4pc_compat
    export PKG_CONFIG_PATH="/tmp/lhdc4pc_compat/pkgconfig:/tmp/lhdc4pc_compat/lib64/pkgconfig${PKG_CONFIG_PATH:+:$PKG_CONFIG_PATH}"
fi

MESON_ARGS=(
    --prefix=/usr
    "--libdir=$LIBDIR"
    -Dsession-managers=[]
    -Dbluez5=enabled
    -Dlhdc-root=/tmp/lhdc4pc_repo_link
    "-Dlhdc-backend=$BACKEND"
)

if [ ! -f "$PW_SRC/build/build.ninja" ]; then
    rm -rf "$PW_SRC/build"
    meson setup "$PW_SRC/build" "$PW_SRC" "${MESON_ARGS[@]}"
else
    meson configure "$PW_SRC/build" "${MESON_ARGS[@]}"
fi

ninja -C "$PW_SRC/build" \
    spa/plugins/bluez5/libspa-bluez5.so \
    spa/plugins/bluez5/libspa-codec-bluez5-lhdc.so

mkdir -p "$PW_PORT_DIR/build"
install -m 755 "$PW_SRC/build/spa/plugins/bluez5/libspa-bluez5.so" "$PW_PORT_DIR/build/libspa-bluez5.so"
install -m 755 "$PW_SRC/build/spa/plugins/bluez5/libspa-codec-bluez5-lhdc.so" "$PW_PORT_DIR/build/libspa-codec-bluez5-lhdc.so"
if [ "$HAS_NATIVE_SO" = "1" ]; then
    install -m 755 "$REPO_ROOT/backends/native-aot/build/liblhdc_native.so" "$PW_PORT_DIR/build/liblhdc_native.so"
else
    rm -f "$PW_PORT_DIR/build/liblhdc_native.so"
fi
printf "%s\n" "$BACKEND" > "$PW_PORT_DIR/build/.backend"

echo "Built PipeWire SPA plugins ($BACKEND) in $PW_PORT_DIR/build/"
