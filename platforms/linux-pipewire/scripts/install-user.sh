#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PW_PORT_DIR="$(cd "$SCRIPT_DIR/.." && pwd)"
REPO_ROOT="$(cd "$PW_PORT_DIR/../.." && pwd)"

SPA_DST="$HOME/.local/lib64/spa-0.2"
SYS_SPA="/usr/lib64/spa-0.2"
UNIT_DIR="$HOME/.config/systemd/user"
PW_CONF_DIR="$HOME/.config/pipewire/pipewire.conf.d"
WP_CONF_DIR="$HOME/.config/wireplumber/wireplumber.conf.d"

QEMU_AARCH64="${QEMU_AARCH64:-/usr/bin/qemu-aarch64-static}"
LHDC_SYSROOT="$REPO_ROOT/extracted/sysroot"
LHDC_WORKER_BIN="$REPO_ROOT/backends/android-bionic-qemu/build/lhdc-codec-worker"

for req in \
    "$PW_PORT_DIR/build/libspa-bluez5.so" \
    "$PW_PORT_DIR/build/libspa-codec-bluez5-lhdc.so" \
    "$LHDC_WORKER_BIN" \
    "$LHDC_SYSROOT/system/bin/linker64"; do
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

# 3. Render & install systemd user unit for ARM64 Bionic LHDC codec worker + SPA_PLUGIN_DIR drop-ins
sed -e "s|@QEMU_AARCH64@|$QEMU_AARCH64|g" \
    -e "s|@LHDC_SYSROOT@|$LHDC_SYSROOT|g" \
    -e "s|@LHDC_WORKER_BIN@|$LHDC_WORKER_BIN|g" \
    "$PW_PORT_DIR/systemd/lhdc-codec-daemon.service.in" > "$UNIT_DIR/lhdc-codec-daemon.service"

cat > "$UNIT_DIR/pipewire.service.d/lhdc-spa.conf" << 'EOF'
[Service]
Environment=SPA_PLUGIN_DIR=%h/.local/lib64/spa-0.2
EOF

cat > "$UNIT_DIR/wireplumber.service.d/lhdc-spa.conf" << 'EOF'
[Service]
Environment=SPA_PLUGIN_DIR=%h/.local/lib64/spa-0.2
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

echo "Installed LHDC user-level PipeWire/WirePlumber overlay."
echo "Run:"
echo "  systemctl --user daemon-reload"
echo "  systemctl --user enable --now lhdc-codec-daemon.service"
echo "  systemctl --user restart pipewire.service wireplumber.service"
