#!/usr/bin/env bash
set -euo pipefail

SPA_LHDC="$HOME/.local/lib/lhdc4pc/spa-0.2/bluez5/libspa-codec-bluez5-lhdc.so"
NATIVE_SO="$HOME/.local/lib/lhdc4pc/liblhdc_native.so"
BACKEND_MODE="unknown"
if [ -f "$HOME/.config/systemd/user/lhdc-codec-daemon.service" ]; then
    BACKEND_MODE="ipc-daemon"
elif [ -f "$SPA_LHDC" ]; then
    if [ -f "$NATIVE_SO" ]; then
        BACKEND_MODE="unified -> native-aot (full OEM features)"
    else
        BACKEND_MODE="unified -> opensource-c99 (V5 lossy only)"
    fi
fi

echo "=== LHDC4PC Backend & Services ==="
printf "  %-20s %s\n" "backend" "$BACKEND_MODE"
for s in pipewire wireplumber lhdc-codec-daemon; do
    printf "  %-20s %s\n" "$s" "$(systemctl --user is-active "$s" 2>/dev/null || echo inactive)"
done

echo ""
echo "=== Active Bluetooth Audio Sink (PipeWire) ==="
pw-dump 2>/dev/null | python3 -c "
import json, sys
objs = json.load(sys.stdin)
for o in objs:
    info = o.get('info', {})
    props = info.get('props', {})
    if props.get('device.api') == 'bluez5' and o.get('type') == 'PipeWire:Interface:Node' and 'output' in str(props.get('node.name', '')):
        print('  Node:   ', props.get('node.name'))
        print('  State:  ', info.get('state'))
        print('  Codec:  ', props.get('api.bluez5.codec'))
        print('  Profile:', props.get('api.bluez5.profile'))
        fmt = info.get('params', {}).get('Format', []) or info.get('params', {}).get('EnumFormat', [])
        if fmt:
            f0 = fmt[0]
            print(f'  Audio:   {f0.get(\"rate\")} Hz, {f0.get(\"format\")}, {f0.get(\"channels\")} ch')
"

TELEM_FILE="${XDG_RUNTIME_DIR:-/tmp}/lhdc4pc-telemetry.json"
if [ -f "$TELEM_FILE" ]; then
    echo ""
    echo "=== Live Codec Telemetry ==="
    python3 -c "
import json, sys
try:
    d = json.load(open('$TELEM_FILE'))
except Exception:
    sys.exit(0)
print(f'  Active:  {d.get(\"active\")} | Backend: {d.get(\"backend\")}')
print(f'  Stream:  {d.get(\"codec\")} ({d.get(\"profile\")}) @ {d.get(\"sample_rate\")} Hz / {d.get(\"bits_per_sample\")}-bit')
print(f'  Bitrate: {d.get(\"bitrate_kbps\")} kbps (ABR={d.get(\"abr_enabled\")}) | Avg Encode: {d.get(\"avg_encode_us\")} us')
feats = [k.upper() for k, v in (d.get('features') or {}).items() if v]
print(f'  Feats:   {\", \".join(feats) if feats else \"none\"}')
"
fi

echo ""
echo "=== Available Codec Profiles on Bluetooth Card ==="
pw-dump 2>/dev/null | python3 -c "
import json, sys
objs = json.load(sys.stdin)
for o in objs:
    info = o.get('info', {})
    props = info.get('props', {})
    if props.get('device.api') == 'bluez5' and o.get('type') == 'PipeWire:Interface:Device':
        print('  Device:', props.get('device.description'), '(' + str(props.get('api.bluez5.address')) + ')')
        for ep in info.get('params', {}).get('EnumProfile', []):
            if ep.get('available') == 'yes':
                print(f'    [{ep.get(\"index\")}] {ep.get(\"name\")}: {ep.get(\"description\")}')
"
