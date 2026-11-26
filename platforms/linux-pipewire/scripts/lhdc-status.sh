#!/usr/bin/env bash
set -euo pipefail

echo "=== Systemd User Services ==="
for s in lhdc-codec-daemon pipewire wireplumber; do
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
