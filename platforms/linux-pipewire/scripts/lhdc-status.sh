#!/usr/bin/env bash
set -euo pipefail

SPA_LHDC="$HOME/.local/lib/lhdc4pc/spa-0.2/bluez5/libspa-codec-bluez5-lhdc.so"
BACKEND_MODE="unknown"
if [ -f "$HOME/.config/systemd/user/lhdc-codec-daemon.service" ]; then
    BACKEND_MODE="ipc-daemon"
elif [ -f "$SPA_LHDC" ]; then
    BACKEND_MODE="native-aot (in-process)"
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
