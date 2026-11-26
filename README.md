English | [简体中文](README_CN.md)

# LHDC4PC

Bring **LHDC V5** and **LHDC V3/V4** high-resolution Bluetooth A2DP audio encoding from Android devices to PC.

LHDC4PC runs Android's native ARM64 Bionic LHDC encoder libraries inside an isolated `qemu-aarch64-static` worker daemon and bridges them via a low-latency binary IPC protocol to host Bluetooth audio stacks.

## Features

- **LHDC V5 (`0x4C35`) & LHDC V3/V4 (`0x4C33`)** A2DP Source encoding
- **Selectable Sample Rates**: `44.1 kHz`, `48 kHz`, `96 kHz`, `192 kHz` (V5) and `48 kHz`, `96 kHz` (V3/V4)
- **24-bit & 16-bit PCM Support**: Packed 3-byte `S24LE` (and `S16LE`) audio pipeline
- **Bitrate Control & ABR**: `auto` (ABR), `1000 kbps`, `900 kbps`, `500 kbps`, `400 kbps`
- **Low Latency IPC**: ~123 µs p50 round-trip per 480-sample 96 kHz / 24-bit frame
- **Cross-Platform Design**: Shared C core (`core/include/`), Linux PipeWire port (`platforms/linux-pipewire/`), and Windows port interface/scaffolding (`platforms/windows/`)

## Repository Structure

```text
LHDC4PC/
├── core/include/                  # Platform-neutral A2DP defs, IPC protocol, encoder & transport APIs
├── backends/android-bionic-qemu/  # ARM64 Bionic worker (crt_start.S + worker.c) & host C IPC client
├── platforms/
│   ├── linux-pipewire/            # PipeWire 1.6.11 BlueZ5 SPA plugin, patch, systemd unit & scripts
│   └── windows/                   # Windows CMake/C backend interface, WASAPI S24LE packers & roadmap
├── tools/                         # Android OTA payload.bin & EROFS extractors + sysroot assembler
└── docs/                          # ROM analysis & cross-platform architecture documentation
```

## Quick Start (Linux / PipeWire)

1. **Extract LHDC libraries & Bionic sysroot from your Android OTA ZIP**:
   ```bash
   ./tools/extract_rom_lhdc.sh /path/to/android_ota.zip
   ```
2. **Build & test the ARM64 worker + IPC bridge**:
   ```bash
   make -C backends/android-bionic-qemu test
   ```
3. **Build & install the PipeWire SPA overlay**:
   ```bash
   ./platforms/linux-pipewire/scripts/build-pipewire-spa.sh
   ./platforms/linux-pipewire/scripts/install-user.sh
   systemctl --user daemon-reload
   systemctl --user enable --now lhdc-codec-daemon.service
   systemctl --user restart pipewire.service wireplumber.service
   ```
4. **Check active codec & sample rate**:
   ```bash
   ./platforms/linux-pipewire/scripts/lhdc-status.sh
   ```

See [platforms/linux-pipewire/README.md](platforms/linux-pipewire/README.md) and [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) for details.

## Windows Port

The Windows port interface lives under [platforms/windows/](platforms/windows/), reusing `core/include/lhdc_codec_api.h`, `lhdc_ipc.h`, and `lhdc_a2dp_defs.h`, and includes WASAPI `S24_32LE` / `float32` -> packed `S24LE` conversion helpers. Contributions for Windows Named Pipe/WSL2 transport and Windows A2DP driver integration are welcome.

## Hardware Verification

Verified on Fedora 45 (`x86_64`, PipeWire `1.6.11`, BlueZ `5.88`, WirePlumber `0.5.19`) with **EDIFIER W830NB** (LHDC V5) playing clean 24-bit audio across selectable sample-rate profiles.

## Legal Disclaimer

This repository contains **no proprietary Android or Savitech binaries**. You must extract the encoder `.so` files and Bionic runtime from your own legally obtained device firmware using `tools/extract_rom_lhdc.sh`.

## License

[MIT](LICENSE)
