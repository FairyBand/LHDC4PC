# Linux PipeWire Port (`platforms/linux-pipewire`)

This port integrates LHDC V5 and LHDC V3/V4 A2DP encoding into **PipeWire + BlueZ5 + WirePlumber** (supporting PipeWire `1.0.x` through `1.6.x+` across Fedora, Debian/Ubuntu, Arch, openSUSE, on both `x86_64` and `aarch64`) via a non-destructive user-level `SPA_PLUGIN_DIR` overlay.

## Unified Two-Tier Backend (`--backend auto`, Default)

- **Tier 1 (Zero Firmware Extraction)**: Built-in pure C99 open-source LHDC V5 encoder (`backends/opensource-lhdcv5/`). Exposes `lhdc_v5` (`48 kHz`), `lhdc_v5_96k`, `lhdc_v5_192k`, `lhdc_v5_44k` (16/24-bit packed `S24LE`, ≤1000 kbps, ABR). V3/V4 endpoints and OEM extension bits are automatically gated off.
- **Tier 2 (Optional Firmware Extraction)**: If `extracted/libs/liblhdcv5.so` (or `extracted/sysroot/system/lib64/liblhdcv5.so`) is present, `build-pipewire-spa.sh --backend auto` also builds `liblhdc_native.so` (Native AOT) and `install-user.sh` installs it to `~/.local/lib/lhdc4pc/liblhdc_native.so`. At runtime, `libspa-codec-bluez5-lhdc.so` loads it via `dlopen` and unlocks **LHDC V3/V4** (`lhdc_v3`, `lhdc_v3_96k`), **V5 32-bit PCM**, and **V5 AR / JAS / META** extensions.

## Supported Profiles

| Profile Name | Tier Required | Sample Rate | Bit Depth |
| --- | --- | --- | --- |
| `lhdc_v5` | Tier 1 (Open-Source) & Tier 2 | 48000 Hz | 24-bit (`S24LE`) / 16-bit (+32-bit on Tier 2) |
| `lhdc_v5_96k` | Tier 1 (Open-Source) & Tier 2 | 96000 Hz | 24-bit / 16-bit (+32-bit on Tier 2) |
| `lhdc_v5_192k` | Tier 1 (Open-Source) & Tier 2 | 192000 Hz | 24-bit / 16-bit (+32-bit on Tier 2) |
| `lhdc_v5_44k` | Tier 1 (Open-Source) & Tier 2 | 44100 Hz | 24-bit / 16-bit (+32-bit on Tier 2) |
| `lhdc_v3` | Tier 2 (OEM Native AOT / IPC) | 48000 Hz | 24-bit / 16-bit |
| `lhdc_v3_96k` | Tier 2 (OEM Native AOT / IPC) | 96000 Hz | 24-bit / 16-bit |

## Build & Install

```bash
# 1. Build unified PipeWire SPA plugins (auto-detects PW_VER, multiarch libdir, and optional extracted ROM libs)
./platforms/linux-pipewire/scripts/build-pipewire-spa.sh --backend auto

# 2. Install user-level SPA overlay & WirePlumber/PipeWire configs
./platforms/linux-pipewire/scripts/install-user.sh

# 3. Restart user audio services
systemctl --user daemon-reload
systemctl --user restart pipewire.service wireplumber.service
```

Available `--backend` modes:
- `auto` *(default)*: Unified C99 open-source + automatic Native AOT `dlopen` upgrade when `liblhdc_native.so` is present.
- `opensource`: Pure C99 open-source LHDC V5 only (zero ROM libs, no `liblhdc_native.so`).
- `native`: Static-linked Native AOT only.
- `ipc`: Legacy ARM64 Bionic worker daemon (`lhdc-codec-daemon.service`).

## GUI Manager (COUI 17 Style, GTK4 + Libadwaita)

Launch the touch- and mouse-friendly graphical manager (can be launched directly before installation to perform one-click build & install):
```bash
./platforms/linux-pipewire/scripts/lhdc-manager
```

Features:
- **Live Dashboard**: Connected headset, active codec/sample rate/bit depth, real-time bitrate (`kbps`), average encode latency (`µs`), and negotiated OEM extension chips (`AR`, `JAS`, `META`) via `$XDG_RUNTIME_DIR/lhdc4pc-telemetry.json`.
- **Profile & Bitrate Controls**: Touch-friendly chips for switching LHDC V5 (`44.1k`/`48k`/`96k`/`192k`), V3, and AAC/SBC (synchronized 1:1 with GNOME/KDE Bluetooth settings), plus runtime & persistent bitrate/ABR controls (`auto`, `1000`, `900`, `500`, `400 kbps`).
- **Backend & Firmware**: Switch between `auto` (two-tier) and forced `opensource` (C99), inspect the active capability matrix, and load Android firmware (OTA ZIP / `super.img` / `system.img` / extracted directory) with native file dialogs.
- **Install & Desktop Shortcut**: One-click PipeWire SPA build/install/uninstall, service restart, and `.desktop` launcher installation.

## Verify & Switch Sample Rate Profiles (CLI)

```bash
./platforms/linux-pipewire/scripts/lhdc-status.sh
```

Switch profiles in GNOME/KDE Bluetooth audio settings or with `pactl set-card-profile <card> a2dp-sink-lhdc_v5_96k`.

## Uninstall

```bash
./platforms/linux-pipewire/scripts/uninstall-user.sh
```
