# Linux PipeWire Port (`platforms/linux-pipewire`)

This port integrates LHDC V5 and LHDC V3/V4 A2DP encoding into **PipeWire + BlueZ5 + WirePlumber** via a non-destructive user-level `SPA_PLUGIN_DIR` overlay.

## Supported Profiles

| Profile Name | Description | Sample Rate | Bit Depth |
| --- | --- | --- | --- |
| `lhdc_v5` | LHDC V5 (48 kHz) | 48000 Hz | 24-bit (`S24LE` packed) / 16-bit |
| `lhdc_v5_96k` | LHDC V5 (96 kHz) | 96000 Hz | 24-bit / 16-bit |
| `lhdc_v5_192k` | LHDC V5 (192 kHz) | 192000 Hz | 24-bit / 16-bit |
| `lhdc_v5_44k` | LHDC V5 (44.1 kHz) | 44100 Hz | 24-bit / 16-bit |
| `lhdc_v3` | LHDC V3/V4 (48 kHz) | 48000 Hz | 24-bit / 16-bit |
| `lhdc_v3_96k` | LHDC V3/V4 (96 kHz) | 96000 Hz | 24-bit / 16-bit |

## Prerequisites (Fedora example)

- `qemu-user-static-aarch64` (`/usr/bin/qemu-aarch64-static`)
- `gcc`, `aarch64-linux-gnu-gcc`, `meson`, `ninja-build`, `make`
- PipeWire development dependencies (`pipewire-devel`, `bluez-libs-devel`, `glib2-devel`, `dbus-devel`)
- Extracted Android ARM64 Bionic sysroot + LHDC libraries under `extracted/sysroot/` (see `tools/extract_rom_lhdc.sh`)

## Build & Install

```bash
# 1. Build ARM64 worker, host bridge, and PipeWire SPA plugins
./platforms/linux-pipewire/scripts/build-pipewire-spa.sh

# 2. Install user-level SPA overlay, WirePlumber/PipeWire configs, and systemd unit
./platforms/linux-pipewire/scripts/install-user.sh

# 3. Start/restart user services
systemctl --user daemon-reload
systemctl --user enable --now lhdc-codec-daemon.service
systemctl --user restart pipewire.service wireplumber.service
```

## Verify & Switch Sample Rate Profiles

```bash
./platforms/linux-pipewire/scripts/lhdc-status.sh
```

You can switch between `lhdc_v5` (48 kHz), `lhdc_v5_96k` (96 kHz), `lhdc_v5_192k` (192 kHz), `lhdc_v5_44k` (44.1 kHz), `lhdc_v3`, and `lhdc_v3_96k` in GNOME/KDE Bluetooth audio settings or with `pactl set-card-profile <card> a2dp-sink-lhdc_v5_96k`.

## Uninstall

```bash
./platforms/linux-pipewire/scripts/uninstall-user.sh
```
