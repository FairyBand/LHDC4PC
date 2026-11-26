# Linux PipeWire Port (`platforms/linux-pipewire`)

This port integrates LHDC V5 and LHDC V3/V4 A2DP encoding into **PipeWire + BlueZ5 + WirePlumber** (supporting PipeWire `1.0.x` through `1.6.x+` across Fedora, Debian/Ubuntu, Arch, openSUSE, on both `x86_64` and `aarch64`) via a non-destructive user-level `SPA_PLUGIN_DIR` overlay.

## Supported Profiles

| Profile Name | Description | Sample Rate | Bit Depth |
| --- | --- | --- | --- |
| `lhdc_v5` | LHDC V5 (48 kHz) | 48000 Hz | 24-bit (`S24LE` packed) / 16-bit |
| `lhdc_v5_96k` | LHDC V5 (96 kHz) | 96000 Hz | 24-bit / 16-bit |
| `lhdc_v5_192k` | LHDC V5 (192 kHz) | 192000 Hz | 24-bit / 16-bit |
| `lhdc_v5_44k` | LHDC V5 (44.1 kHz) | 44100 Hz | 24-bit / 16-bit |
| `lhdc_v3` | LHDC V3/V4 (48 kHz) | 48000 Hz | 24-bit / 16-bit |
| `lhdc_v3_96k` | LHDC V3/V4 (96 kHz) | 96000 Hz | 24-bit / 16-bit |

## Prerequisites

- **Default Native AOT backend (`--backend native`)**:
  - `gcc`, `meson`, `ninja-build`, `make`, `python3`
  - PipeWire & BlueZ5 development headers (`pipewire-devel` / `libpipewire-0.3-dev`, `bluez-libs-devel` / `libbluetooth-dev`, `glib2-devel` / `libglib2.0-dev`, `dbus-devel` / `libdbus-1-dev`)
  - Extracted LHDC `.so` libraries under `extracted/libs/` or `extracted/sysroot/system/lib64/` (see `tools/extract_rom_lhdc.sh`)
- **Optional Legacy IPC backend (`--backend ipc`)**:
  - Additionally requires `aarch64-linux-gnu-gcc`, `qemu-user-static-aarch64` (on `x86_64`), and full Bionic sysroot under `extracted/sysroot/`.

## Build & Install

```bash
# 1. Build Native AOT library and PipeWire SPA plugins (auto-detects PW_VER & multiarch libdir)
./platforms/linux-pipewire/scripts/build-pipewire-spa.sh --backend native

# 2. Install user-level SPA overlay & WirePlumber/PipeWire configs
./platforms/linux-pipewire/scripts/install-user.sh

# 3. Restart user audio services (no daemon needed in native mode)
systemctl --user daemon-reload
systemctl --user restart pipewire.service wireplumber.service
```

You can also override the target PipeWire version explicitly with `--pw-ver X.Y.Z`, or switch to the legacy IPC daemon with `--backend ipc`.

## Verify & Switch Sample Rate Profiles

```bash
./platforms/linux-pipewire/scripts/lhdc-status.sh
```

Switch between `lhdc_v5` (48 kHz), `lhdc_v5_96k` (96 kHz), `lhdc_v5_192k` (192 kHz), `lhdc_v5_44k` (44.1 kHz), `lhdc_v3`, and `lhdc_v3_96k` in GNOME/KDE Bluetooth audio settings or with `pactl set-card-profile <card> a2dp-sink-lhdc_v5_96k`.

## Uninstall

```bash
./platforms/linux-pipewire/scripts/uninstall-user.sh
```
