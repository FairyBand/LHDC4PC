#!/usr/bin/env bash
set -euo pipefail

rm -rf "$HOME/.local/lib/lhdc4pc" "$HOME/.local/lib64/spa-0.2"
rm -f "$HOME/.config/systemd/user/lhdc-codec-daemon.service"
rm -f "$HOME/.config/systemd/user/pipewire.service.d/lhdc-spa.conf"
rm -f "$HOME/.config/systemd/user/wireplumber.service.d/lhdc-spa.conf"
rm -f "$HOME/.config/wireplumber/wireplumber.conf.d/51-bluez-lhdc.conf"
rm -f "$HOME/.config/pipewire/pipewire.conf.d/51-lhdc-rates.conf"

rmdir "$HOME/.config/systemd/user/pipewire.service.d" 2>/dev/null || true
rmdir "$HOME/.config/systemd/user/wireplumber.service.d" 2>/dev/null || true

echo "Removed LHDC user-level overlay. Restarting PipeWire/WirePlumber..."
systemctl --user daemon-reload || true
systemctl --user disable --now lhdc-codec-daemon.service 2>/dev/null || true
systemctl --user restart pipewire.service wireplumber.service || true
