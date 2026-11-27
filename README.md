English | [简体中文](README_CN.md)

# LHDC4PC

Bring **LHDC V5** and **LHDC V3/V4** high-resolution Bluetooth A2DP audio encoding to PC — with a **unified two-tier architecture** that works **out of the box with zero firmware extraction** via a pure C99 open-source LHDC V5 encoder, and **automatically upgrades to full OEM features** when Android firmware libraries are extracted and compiled via Native AOT.

## Two-Tier Capability Architecture

| Tier | How It Activates | Supported Features |
| --- | --- | --- |
| **Tier 1: Built-in Open-Source C99 (Default)** | Zero setup, zero ROM extraction (`backends/opensource-lhdcv5/`) | **LHDC V5 (Lossy)**: `44.1 / 48 / 96 / 192 kHz`, `16-bit` & packed `24-bit S24LE`, up to `1000 kbps`, ABR (`auto`) |
| **Tier 2: Native AOT Upgrade (Optional)** | Extract Android firmware & build `liblhdc_native.so` (auto-loaded at runtime via `dlopen`) | **Full Verified OEM Set**: unlocks **LHDC V3/V4**, **V5 32-bit PCM**, and **V5 AR / JAS / META** extensions alongside V5 Lossy |

> **OnePlus 16 Firmware Note**: Full OEM verification was performed against **OnePlus 16** (`OP16Color17.201.zip`) firmware. Disassembly and oracle testing confirmed that OnePlus 16's `liblhdcv5BT_enc.so` hardcodes `is_lossless_enable=0` in `lhdcv5BT_init_encoder` and stubs `lhdcv5BT_set_lossless_raw_enable`, so Lossless is intentionally not advertised in the capability bitmask.

## Verification & Latency Benchmarks

### 1. Open-Source C99 vs OnePlus 16 Native AOT & Decoder Loopback

All 7 LHDC V5 lossy profiles match OnePlus 16 Native AOT **100% packet-for-packet**, decode cleanly through `LHDC-V5-Decoder` at **64.4–67.3 dB SNR**, and encode in **7.2–46.7 µs** (p50):

| Codec Profile | Packet Match vs OP16 | Loopback SNR | Open-Source C99 p50 | Native AOT p50 |
| --- | --- | --- | --- | --- |
| `V5 44.1k/24b 1000k` | 200/200 EXACT | 64.4 dB | 19.2 µs | 36.4 µs |
| `V5 48k/16b 500k` | 66/66 EXACT | 66.7 dB | 10.3 µs | 25.8 µs |
| `V5 48k/24b 500k` | 66/66 EXACT | 67.0 dB | 7.8 µs | 21.2 µs |
| `V5 48k/24b 1000k` | 200/200 EXACT | 67.0 dB | 9.7 µs | 26.1 µs |
| `V5 48k/24b AUTO` | 50/50 EXACT | 66.9 dB | 7.2 µs | 19.6 µs |
| `V5 96k/24b 1000k` | 200/200 EXACT | 67.3 dB | 25.9 µs | 63.3 µs |
| `V5 192k/24b 1000k` | 200/200 EXACT | 67.2 dB | 46.7 µs | 112.3 µs |

### 2. OnePlus 16 Native AOT Full-Feature Oracle (16 Cases / 3,200 Frames)

Verified **100% bit-exact (3,200/3,200 frames)** against the ARM64 QEMU Bionic oracle across all 11 base cases plus **V4** (`48k/24b 500k`, 6.9x faster), **V5 AR**, **V5 JAS**, **V5 META**, and **V5 32-bit PCM**.

## Repository Structure

```text
LHDC4PC/
├── core/                          # Platform-neutral A2DP defs, codec API, capability bitmask & unified dlopen dispatcher
├── backends/
│   ├── opensource-lhdcv5/         # Tier 1: Pure C99 AOSP-derived LHDC V5 encoder (zero malloc, zero ROM needed)
│   ├── native-aot/                # Tier 2: ARM64-to-C11 static AOT backend & 16-case bit-exact oracle test
│   └── android-bionic-qemu/       # Optional IPC oracle worker (QEMU on x86_64, direct linker64 on aarch64)
├── platforms/
│   ├── linux-pipewire/            # Version-agnostic PipeWire (1.0–1.6+) BlueZ5 SPA plugin & unified scripts
│   └── windows/                   # Windows CMake backend & WASAPI packers (Kernel A2DP Driver: TODO)
├── tools/
│   ├── aot_recompiler/            # Pure-Python ELF64 parser, AArch64 decoder & C11 emitter
│   └── extract_rom_lhdc.py/.sh    # Unified OTA ZIP / super.img / partition image / dir extractor
└── docs/                          # Architecture, ROM analysis & Windows kernel driver roadmap
```

## System Requirements (Linux Only)

- **Supported Platforms**: **Linux** (`x86_64` and `aarch64`) only for Release `1.0` (**Windows signed kernel-mode A2DP driver is currently TODO**).
- **Audio Stack**: PipeWire `1.0.x`–`1.6.x+`, BlueZ 5, WirePlumber, `systemd --user`.
- **Build Toolchain**: `gcc`, `make`, `meson`, `ninja`, `pkg-config`, `curl` (or `wget`), `python3 >= 3.10`, and development headers (`pipewire`, `bluez`, `glib2`, `dbus`).
- **COUI 17 GUI Manager (`lhdc-manager`)**:
  - `Python >= 3.10` (standard library only, zero `pip` packages)
  - `PyGObject` (`python3-gobject` / `python3-gi`)
  - `GTK4 >= 4.10` and `Libadwaita >= 1.5`
  - PipeWire / PulseAudio CLI tools (`pactl`, `pw-cli`, `pw-dump`)
  - Verified on / compatible with: **Fedora 40+**, **Ubuntu 24.04+**, **Debian 13+**, **Arch Linux**, **openSUSE Tumbleweed**.
- **Optional Legacy IPC / Oracle Verification**: `aarch64-linux-gnu-gcc` and `qemu-user-static-aarch64` (on `x86_64`).

Quick dependency install:
```bash
# Fedora
sudo dnf install gcc make meson ninja-build pkgconf-pkg-config curl python3 python3-gobject gtk4 libadwaita pipewire-devel bluez-libs-devel glib2-devel dbus-devel pulseaudio-utils

# Ubuntu / Debian (24.04+ / 13+)
sudo apt install gcc make meson ninja-build pkg-config curl python3 python3-gi gir1.2-gtk-4.0 gir1.2-adw-1 libpipewire-0.3-dev libbluetooth-dev libglib2.0-dev libdbus-1-dev pulseaudio-utils

# Arch Linux
sudo pacman -S gcc make meson ninja pkgconf curl python python-gobject gtk4 libadwaita pipewire bluez-libs glib2 dbus libpulse
```

## Quick Start (Linux / PipeWire)

### Option A: Zero-Firmware Open-Source Build (GUI or CLI)
You can launch the **COUI 17 GUI Manager** directly and complete one-click installation, firmware loading, and service setup inside the **Install & Services** tab:
```bash
./platforms/linux-pipewire/scripts/lhdc-manager
```
Or via CLI:
```bash
# 1. Build unified SPA plugin (uses built-in C99 LHDC V5 if no ROM libs are present)
./platforms/linux-pipewire/scripts/build-pipewire-spa.sh --backend auto
./platforms/linux-pipewire/scripts/install-user.sh
systemctl --user daemon-reload
systemctl --user restart pipewire.service wireplumber.service
```

### Option B: Unlock Full OEM Features (Optional, Tested with OnePlus 16 Firmware)
```bash
# 1. Extract LHDC .so libraries from your Android firmware
./tools/extract_rom_lhdc.sh /path/to/OP16Color17.201.zip

# 2. Rebuild in auto mode (automatically compiles liblhdc_native.so alongside C99)
./platforms/linux-pipewire/scripts/build-pipewire-spa.sh --backend auto
./platforms/linux-pipewire/scripts/install-user.sh
systemctl --user restart pipewire.service wireplumber.service
```

Check active tier, codec, and sample rate (CLI or GUI):
```bash
# CLI status & live telemetry
./platforms/linux-pipewire/scripts/lhdc-status.sh

# Launch COUI 17 GTK4 GUI Manager (touch + mouse friendly)
./platforms/linux-pipewire/scripts/lhdc-manager
```

The GUI Manager handles one-click PipeWire plugin install/uninstall, vendor firmware extraction & AOT compilation, backend tier switching (`auto` / `opensource`), live bitrate & ABR control, sample-rate profile switching (synced with GNOME/KDE Bluetooth settings), and real-time telemetry.

See [platforms/linux-pipewire/README.md](platforms/linux-pipewire/README.md) and [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) for details.

## Windows (TODO: Signed Kernel-Mode A2DP Driver)

- **Current Status**: [platforms/windows/](platforms/windows/) provides the CMake Native AOT static library and WASAPI `S24_32LE`/`float32` -> packed `S24LE` packing helpers.
- **TODO (Planned for Future)**: Implement a **signed Windows KMDF Bluetooth A2DP Profile Driver** (replacing `BthA2dp.sys` over `BthPort.sys` + ACX/WaveRT audio endpoint + in-kernel C99 LHDC V5 encoder), avoiding WinUSB adapter takeover and VB-CABLE workarounds. See [docs/02_opensource_and_win_kernel_driver_plan.md](docs/02_opensource_and_win_kernel_driver_plan.md).

## Hardware Verification

- **OEM Firmware**: Verified with **OnePlus 16** (`OP16Color17.201.zip`) firmware.
- **Bluetooth Headset**: Verified on Fedora (`x86_64`, PipeWire `1.6.11` / `1.6.12`, BlueZ `5.88`, WirePlumber `0.5.19`) with **EDIFIER W830NB** (LHDC V5) playing clean 24-bit audio across selectable sample-rate profiles.

## Legal Disclaimer & Attribution

This repository contains **no proprietary Android or Savitech binaries**. The built-in open-source C99 LHDC V5 encoder under `backends/opensource-lhdcv5/third_party/lhdcv5_enc/` is Apache-2.0 licensed (derived from AOSP via `WillyBilly06/LHDC-V5-Encoder`). To unlock Tier 2 OEM features, extract `.so` files from your own legally obtained device firmware using `tools/extract_rom_lhdc.sh`.

## License

[MIT](LICENSE)
