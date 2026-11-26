English | [简体中文](README_CN.md)

# LHDC4PC

Bring **LHDC V5** and **LHDC V3/V4** high-resolution Bluetooth A2DP audio encoding from Android devices to PC — running **natively in-process on x86_64 and ARM64** with zero QEMU, zero Bionic sysroot at runtime, and zero IPC daemon.

LHDC4PC includes a pure-Python static ARM64-to-C11 binary recompiler (`tools/aot_recompiler/`) that lifts proprietary Android ARM64 LHDC encoder libraries (`liblhdcv5.so`, `liblhdcv5BT_enc.so`, `liblhdc.so`, `liblhdcBT_enc.so`) into portable C11, compiled natively for **Linux x86_64**, **Linux AArch64**, **Windows x64**, and **Windows ARM64** — verified **100% bit-exact (2,200/2,200 frames)** against the ARM64 QEMU Bionic oracle.

## Features

- **Native AOT Backend (Default)**: In-process C11 execution (`19.5–29.7 µs` p50 at 44.1/48 kHz, **1.8x–2.3x faster** than QEMU, zero daemon/IPC overhead)
- **LHDC V5 (`0x4C35`) & LHDC V3/V4 (`0x4C33`)** A2DP Source encoding
- **Selectable Sample Rates**: `44.1 kHz`, `48 kHz`, `96 kHz`, `192 kHz` (V5) and `44.1 kHz`, `48 kHz`, `96 kHz` (V3/V4)
- **24-bit & 16-bit PCM Support**: Packed 3-byte `S24LE` (and `S16LE`) audio pipeline
- **Bitrate Control & ABR**: `auto` (ABR), `1000 kbps`, `900 kbps`, `500 kbps`, `400 kbps`
- **Cross-Distro & Multi-PipeWire Linux**: Version-agnostic PipeWire patcher (`1.0.x`–`1.6.x+`) with automatic multiarch `libdir` detection (Fedora, Debian/Ubuntu, Arch, openSUSE, both `x86_64` and `aarch64`)
- **Expanded ROM Firmware Extraction**: Extract directly from OTA ZIP (`payload.bin`), fastboot `super.img` (raw or Android sparse), standalone `system.img`/`vendor.img`/`system_ext.img`/`product.img`/`odm.img` (EROFS/ext4/SquashFS), or already-extracted directories
- **Windows x64 & Windows ARM64 Support**: CMake build with Native AOT codegen + WASAPI `S24_32LE` / `float32` -> packed `S24LE` helpers under `platforms/windows/`

## Bit-Exactness & Latency (Native AOT vs ARM64 QEMU Oracle)

Measured across 11 codec/sample-rate/bit-depth/bitrate configurations (200 frames per case = **2,200/2,200 frames 100% bit-exact**):

| Codec Profile | Frame Match | QEMU p50 | Native AOT p50 | Speedup |
| --- | --- | --- | --- | --- |
| `V5 44.1k/24b 1000k` | 200/200 BIT-EXACT | 64.9 µs | 29.7 µs | 2.2x |
| `V5 48k/16b 500k` | 200/200 BIT-EXACT | 54.3 µs | 23.7 µs | 2.3x |
| `V5 48k/24b 500k` | 200/200 BIT-EXACT | 49.4 µs | 21.3 µs | 2.3x |
| `V5 48k/24b 1000k` | 200/200 BIT-EXACT | 60.8 µs | 26.1 µs | 2.3x |
| `V5 48k/24b AUTO` | 200/200 BIT-EXACT | 45.6 µs | 19.5 µs | 2.3x |
| `V5 96k/24b 1000k` | 200/200 BIT-EXACT | 125.9 µs | 63.8 µs | 2.0x |
| `V5 192k/24b 1000k` | 200/200 BIT-EXACT | 206.6 µs | 113.1 µs | 1.8x |
| `V3 44.1k/24b 500k` | 200/200 BIT-EXACT | 83.3 µs | 42.9 µs | 1.9x |
| `V3 48k/16b 500k` | 200/200 BIT-EXACT | 82.7 µs | 40.5 µs | 2.0x |
| `V3 48k/24b 500k` | 200/200 BIT-EXACT | 88.7 µs | 45.7 µs | 1.9x |
| `V3 96k/24b 900k` | 200/200 BIT-EXACT | 89.6 µs | 42.9 µs | 2.1x |

## Repository Structure

```text
LHDC4PC/
├── core/include/                  # Platform-neutral A2DP defs, IPC protocol & encoder APIs
├── backends/
│   ├── native-aot/                # Route A: Native C11 AOT runtime, backend & bit-exact oracle test
│   └── android-bionic-qemu/       # Optional IPC worker (QEMU on x86_64, direct linker64 on aarch64)
├── platforms/
│   ├── linux-pipewire/            # Version-agnostic PipeWire (1.0–1.6+) BlueZ5 SPA plugin & scripts
│   └── windows/                   # Windows x64 & ARM64 CMake Native AOT backend & WASAPI packers
├── tools/
│   ├── aot_recompiler/            # Pure-Python ELF64 parser, AArch64 decoder & C11 emitter
│   ├── extract_rom_lhdc.py/.sh    # Unified OTA ZIP / super.img / partition image / dir extractor
│   ├── sparse_img.py              # Pure-Python Android sparse image reader
│   ├── lp_extract.py              # Pure-Python Android dynamic partition (super.img) extractor
│   ├── payload_extract.py         # Android OTA payload.bin extractor
│   └── erofs_tool.py              # Pure-Python EROFS image extractor
└── docs/                          # Architecture & porting documentation
```

## Quick Start (Linux / PipeWire)

1. **Extract LHDC `.so` libraries from your Android firmware** (OTA ZIP, `super.img`, `system.img`/`vendor.img`, or extracted directory):
   ```bash
   ./tools/extract_rom_lhdc.sh /path/to/android_ota_or_super.img
   ```
2. **Build the Native AOT encoder library** (and optionally run the 11-case bit-exactness oracle test if `qemu-aarch64-static` + Bionic sysroot are present):
   ```bash
   make -C backends/native-aot all
   # Optional oracle check against ARM64 QEMU:
   # make -C backends/native-aot test
   ```
3. **Build & install the PipeWire SPA overlay** (auto-detects your PipeWire version and distro multiarch SPA directory):
   ```bash
   ./platforms/linux-pipewire/scripts/build-pipewire-spa.sh --backend native
   ./platforms/linux-pipewire/scripts/install-user.sh
   systemctl --user daemon-reload
   systemctl --user restart pipewire.service wireplumber.service
   ```
   *(Optional legacy IPC mode: pass `--backend ipc` to `build-pipewire-spa.sh`, then `systemctl --user enable --now lhdc-codec-daemon.service`.)*
4. **Check active codec & sample rate**:
   ```bash
   ./platforms/linux-pipewire/scripts/lhdc-status.sh
   ```

See [platforms/linux-pipewire/README.md](platforms/linux-pipewire/README.md) and [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) for details.

## Windows (x64 & ARM64)

The Windows backend lives under [platforms/windows/](platforms/windows/) and builds the Native AOT encoder library directly via CMake (`-DLHDC_LIBS_DIR=<path_to_extracted_libs>`) for both **Windows x64** and **Windows ARM64**, sharing `core/include/lhdc_codec_api.h` and WASAPI `S24_32LE`/`float32` -> packed `S24LE` helpers. See [platforms/windows/README.md](platforms/windows/README.md).

## Hardware Verification

Verified on Fedora 45 (`x86_64`, PipeWire `1.6.11`, BlueZ `5.88`, WirePlumber `0.5.19`) with **EDIFIER W830NB** (LHDC V5) playing clean 24-bit audio across selectable sample-rate profiles.

## Legal Disclaimer

This repository contains **no proprietary Android or Savitech binaries**. You must extract the encoder `.so` files from your own legally obtained device firmware using `tools/extract_rom_lhdc.sh`.

## License

[MIT](LICENSE)
