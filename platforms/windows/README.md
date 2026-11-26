# Windows Port (`platforms/windows`) — Interface & Roadmap

This directory provides the C/CMake interface scaffolding for porting **LHDC4PC** to **Windows**.

## Shared Core Interfaces

The Windows port reuses all protocol and A2DP framing definitions from [`core/include/`](../../core/include/):

- `lhdc_a2dp_defs.h`: Savitech Vendor ID (`0x0000053A`), Codec IDs (`0x4C35` V5 / `0x4C33` V3/V4), A2DP capability structs, and the 2-byte media packet header (`lhdc_media_hdr_set()`).
- `lhdc_ipc.h`: Binary RPC wire protocol (`LHDC_CMD_PING`, `OPEN`, `ENCODE`, `SET_BITRATE`, `ADJUST_BITRATE`, `CLOSE`).
- `lhdc_codec_api.h`: Platform-neutral `lhdc_encoder_ops_t` and `lhdc_transport_ops_t` vtables.

## Critical WASAPI 24-bit PCM Contract

Both `liblhdcv5.so` and `liblhdc.so` expect **packed 3-byte little-endian `S24LE`** (6 bytes per stereo sample) when `bits_per_sample == 24`, NOT 4-byte padded `S24_32LE` or `float32`.

`include/lhdc_win_backend.h` and `src/lhdc_win_backend_stub.c` already provide tested helpers:
- `lhdc_win_pack_s24in32_to_s24le()`
- `lhdc_win_pack_float32_to_s24le()`

## Planned Implementation Paths

1. **Encoder Execution Backend** (via `lhdc_ipc.h`):
   - **WSL2 + `qemu-aarch64-static`**: Run `backends/android-bionic-qemu`'s `lhdc-codec-worker` inside WSL2, bridged over `AF_VSOCK` / TCP loopback / Named Pipe.
   - **Windows ARM64**: Direct Bionic loader or user-mode ARM64 shim.
2. **Bluetooth A2DP Integration**:
   - Hook `lhdc_encoder_ops_t` into a Windows Bluetooth A2DP Source filter driver / Alternative A2DP codec plugin / virtual audio endpoint + WinRT/BthPort L2CAP transport.
