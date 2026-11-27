#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PW_PORT_DIR="$(cd "$SCRIPT_DIR/.." && pwd)"
REPO_ROOT="$(cd "$PW_PORT_DIR/../.." && pwd)"

BACKEND="native"
if [ -f "$PW_PORT_DIR/build/.backend" ]; then
    BACKEND="$(tr -d '[:space:]' < "$PW_PORT_DIR/build/.backend")"
fi

# Detect system SPA plugin directory across distros & architectures
SYS_SPA=""
if command -v pkg-config >/dev/null 2>&1 && pkg-config --exists libspa-0.2; then
    SYS_SPA="$(pkg-config --variable=plugindir libspa-0.2)"
fi
if [ -z "$SYS_SPA" ] || [ ! -d "$SYS_SPA" ]; then
    for cand in \
        /usr/lib64/spa-0.2 \
        /usr/lib/x86_64-linux-gnu/spa-0.2 \
        /usr/lib/aarch64-linux-gnu/spa-0.2 \
        /usr/lib/spa-0.2; do
        if [ -d "$cand" ]; then
            SYS_SPA="$cand"
            break
        fi
    done
fi
if [ -z "$SYS_SPA" ] || [ ! -d "$SYS_SPA" ]; then
    echo "ERROR: Could not locate system spa-0.2 plugin directory." >&2
    exit 1
fi

SPA_DST="$HOME/.local/lib/lhdc4pc/spa-0.2"
UNIT_DIR="$HOME/.config/systemd/user"
PW_CONF_DIR="$HOME/.config/pipewire/pipewire.conf.d"
WP_CONF_DIR="$HOME/.config/wireplumber/wireplumber.conf.d"

for req in \
    "$PW_PORT_DIR/build/libspa-bluez5.so" \
    "$PW_PORT_DIR/build/libspa-codec-bluez5-lhdc.so"; do
    if [ ! -e "$req" ]; then
        echo "ERROR: Missing required artifact: $req" >&2
        exit 1
    fi
done

mkdir -p "$SPA_DST/bluez5" "$UNIT_DIR/pipewire.service.d" "$UNIT_DIR/wireplumber.service.d" "$PW_CONF_DIR" "$WP_CONF_DIR"

# 1. Symlink all stock SPA directories except bluez5
for entry in "$SYS_SPA"/*; do
    base="$(basename "$entry")"
    if [ "$base" = "bluez5" ]; then
        continue
    fi
    ln -sfn "$entry" "$SPA_DST/$base"
done

# 2. Populate bluez5/ with stock codecs + our libspa-bluez5.so and libspa-codec-bluez5-lhdc.so
for entry in "$SYS_SPA/bluez5"/*; do
    base="$(basename "$entry")"
    if [ "$base" = "libspa-bluez5.so" ]; then
        continue
    fi
    ln -sfn "$entry" "$SPA_DST/bluez5/$base"
done

install -m 755 "$PW_PORT_DIR/build/libspa-bluez5.so" "$SPA_DST/bluez5/libspa-bluez5.so"
install -m 755 "$PW_PORT_DIR/build/libspa-codec-bluez5-lhdc.so" "$SPA_DST/bluez5/libspa-codec-bluez5-lhdc.so"
if [ "$BACKEND" = "auto" ] && [ -f "$PW_PORT_DIR/build/liblhdc_native.so" ]; then
    install -m 755 "$PW_PORT_DIR/build/liblhdc_native.so" "$HOME/.local/lib/lhdc4pc/liblhdc_native.so"
elif [ "$BACKEND" = "opensource" ]; then
    rm -f "$HOME/.local/lib/lhdc4pc/liblhdc_native.so"
fi

# Remove legacy ~/.local/lib64/spa-0.2 overlay if present
if [ -d "$HOME/.local/lib64/spa-0.2" ]; then
    rm -rf "$HOME/.local/lib64/spa-0.2"
fi

# 3. Configure systemd user services
if [ "$BACKEND" = "ipc" ]; then
    HOST_ARCH="$(uname -m)"
    LHDC_SYSROOT="$REPO_ROOT/extracted/sysroot"
    LHDC_WORKER_BIN="$REPO_ROOT/backends/android-bionic-qemu/build/lhdc-codec-worker"
    for req in "$LHDC_WORKER_BIN" "$LHDC_SYSROOT/system/bin/linker64"; do
        if [ ! -e "$req" ]; then
            echo "ERROR: IPC mode requires $req" >&2
            exit 1
        fi
    done
    if [ "$HOST_ARCH" = "aarch64" ]; then
        RUNNER_CMD="LD_LIBRARY_PATH=$LHDC_SYSROOT/system/lib64 $LHDC_SYSROOT/system/bin/linker64 $LHDC_WORKER_BIN"
        sed -e "s|ExecStart=.*|ExecStart=/usr/bin/env $RUNNER_CMD|" \
            "$PW_PORT_DIR/systemd/lhdc-codec-daemon.service.in" > "$UNIT_DIR/lhdc-codec-daemon.service"
    else
        QEMU_AARCH64="${QEMU_AARCH64:-/usr/bin/qemu-aarch64-static}"
        sed -e "s|@QEMU_AARCH64@|$QEMU_AARCH64|g" \
            -e "s|@LHDC_SYSROOT@|$LHDC_SYSROOT|g" \
            -e "s|@LHDC_WORKER_BIN@|$LHDC_WORKER_BIN|g" \
            "$PW_PORT_DIR/systemd/lhdc-codec-daemon.service.in" > "$UNIT_DIR/lhdc-codec-daemon.service"
    fi
else
    # Native AOT runs in-process: no daemon needed
    rm -f "$UNIT_DIR/lhdc-codec-daemon.service"
fi

cat > "$UNIT_DIR/pipewire.service.d/lhdc-spa.conf" << 'EOF'
[Service]
Environment=SPA_PLUGIN_DIR=%h/.local/lib/lhdc4pc/spa-0.2
EOF

cat > "$UNIT_DIR/wireplumber.service.d/lhdc-spa.conf" << 'EOF'
[Service]
Environment=SPA_PLUGIN_DIR=%h/.local/lib/lhdc4pc/spa-0.2
EOF

# 4. WirePlumber config enabling lhdc_v5/v3 + rate profiles alongside stock codecs
cat > "$WP_CONF_DIR/51-bluez-lhdc.conf" << 'EOF'
monitor.bluez.properties = {
  bluez5.codecs = [ sbc sbc_xq aac ldac aptx aptx_hd lhdc_v5 lhdc_v5_96k lhdc_v5_192k lhdc_v5_44k lhdc_v3 lhdc_v3_96k lc3 ]
}
EOF

# 5. PipeWire clock rates so 44.1k / 48k / 96k / 192k work without resampling
cat > "$PW_CONF_DIR/51-lhdc-rates.conf" << 'EOF'
context.properties = {
  default.clock.allowed-rates = [ 44100 48000 88200 96000 192000 ]
}
EOF

echo "Installed LHDC user-level PipeWire/WirePlumber overlay (backend=$BACKEND, sys_spa=$SYS_SPA)."
echo "Run:"
echo "  systemctl --user daemon-reload"
if [ "$BACKEND" = "ipc" ]; then
    echo "  systemctl --user enable --now lhdc-codec-daemon.service"
else
    echo "  systemctl --user disable --now lhdc-codec-daemon.service 2>/dev/null || true"
fi
echo "  systemctl --user restart pipewire.service wireplumber.service"
