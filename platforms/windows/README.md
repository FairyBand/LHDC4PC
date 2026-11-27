# Windows Port (`platforms/windows`) — Native AOT & WASAPI Interface

This directory provides the C/CMake backend for **LHDC4PC** on **Windows x64** and **Windows ARM64**.

> **TODO (Planned for Future — Not Implemented Yet)**:
> Full standalone Windows Bluetooth playback requires a **signed Windows KMDF Bluetooth A2DP Profile Driver** (replacing inbox `BthA2dp.sys` above `BthPort.sys` + ACX/WaveRT audio endpoint + in-kernel pure C99 LHDC V5 encoder) so high-res LHDC works natively without WinUSB adapter takeover or VB-CABLE. Kernel driver work is deferred while Linux is the active focus; see [docs/02_opensource_and_win_kernel_driver_plan.md](../../docs/02_opensource_and_win_kernel_driver_plan.md) for the planned architecture.

## 1. Native AOT In-Process Encoding (x64 & ARM64)

Using the static binary recompiler (`tools/aot_recompiler/arm64_to_c.py`), CMake automatically lifts the extracted Android ARM64 LHDC libraries into portable C11 and compiles them directly into `lhdc_win_backend` — **zero WSL2, zero QEMU, zero IPC daemon**.

### Build (Windows x64 or Windows ARM64)

1. Extract the 4 LHDC `.so` libraries (`liblhdcv5.so`, `liblhdcv5BT_enc.so`, `liblhdc.so`, `liblhdcBT_enc.so`) from your Android firmware into `extracted/libs/`:
   ```powershell
   python tools\extract_rom_lhdc.py path\to\ota.zip --out extracted
   # or from a fastboot super.img / system.img / vendor.img:
   python tools\extract_rom_lhdc.py path\to\super.img --out extracted
   ```
2. Configure and build with CMake (MSVC / Clang-CL / MinGW):
   ```powershell
   # Windows x64:
   cmake -B build-win64 -S platforms\windows -DLHDC_LIBS_DIR=extracted\libs -A x64
   cmake --build build-win64 --config Release

   # Windows ARM64:
   cmake -B build-win-arm64 -S platforms\windows -DLHDC_LIBS_DIR=extracted\libs -A ARM64
   cmake --build build-win-arm64 --config Release
   ```

When `LHDC_LIBS_DIR` is provided, `lhdc_win_get_encoder_ops()` returns the in-process Native AOT `lhdc_encoder_ops_t` vtable (`core/include/lhdc_codec_api.h`). Without `LHDC_LIBS_DIR`, it compiles the IPC transport stub.

## 2. Critical WASAPI 24-bit PCM Contract

Both `liblhdcv5.so` and `liblhdc.so` expect **packed 3-byte little-endian `S24LE`** (6 bytes per stereo frame) when `pcm_format == LHDC_PCM_S24LE_PACKED`, NOT 4-byte padded `S24_32LE` or IEEE `float32`.

`include/lhdc_win_backend.h` provides ready-to-use helpers:
- `lhdc_win_pack_s24in32_to_s24le()`
- `lhdc_win_pack_float32_to_s24le()`

## 3. Shared A2DP & Media Framing

Reuse `core/include/lhdc_a2dp_defs.h` for Savitech Vendor ID (`0x0000053A`), Codec IDs (`0x4C35` V5 / `0x4C33` V3/V4), A2DP capability negotiation, and `lhdc_media_hdr_set()` (2-byte header after RTP) when wiring `lhdc_win_get_encoder_ops()` into the future Windows KMDF A2DP driver.
