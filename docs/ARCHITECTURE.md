# LHDC4PC Architecture & Porting Guide

## 1. Overview

LHDC4PC enables proprietary Android ARM64 LHDC encoders (`liblhdcv5BT_enc.so`, `liblhdcv5.so`, `liblhdcBT_enc.so`, `liblhdc.so`) to run natively inside PC Bluetooth audio stacks on **x86_64** and **ARM64** hosts without root, kernel modules, or runtime emulation.

```text
+-----------------------------------------------------------------------+
|  OS Bluetooth Audio Stack                                             |
|  - Linux:   PipeWire (1.0–1.6+) BlueZ5 SPA (platforms/linux-pipewire) |
|  - Windows: WASAPI / A2DP Driver Adapter   (platforms/windows)        |
+-----------------------------------+-----------------------------------+
                                    |
                          core/include/lhdc_codec_api.h
                          core/include/lhdc_a2dp_defs.h
                                    |
         +--------------------------+--------------------------+
         | (Default: In-Process)                               | (Optional Legacy IPC)
         v                                                     v
+---------------------------------------+   +---------------------------------------+
| Route A: Native AOT Backend           |   | ARM64 Bionic Worker Daemon            |
| (backends/native-aot)                 |   | (backends/android-bionic-qemu)        |
| - tools/aot_recompiler lifts ARM64    |   | - x86_64: qemu-aarch64-static         |
|   .so -> portable C11 (zero JIT/QEMU) |   | - aarch64: direct Android linker64    |
| - Host libc/libm shims (AAPCS64)      |   | - Binary RPC over AF_UNIX stream      |
| - 100% bit-exact (2200/2200 frames)   |   |   socket (core/include/lhdc_ipc.h)    |
+---------------------------------------+   +---------------------------------------+
```

## 2. Route A: Native AOT Static Binary Recompiler (`tools/aot_recompiler/`)

The pure-Python recompiler lifts the ARM64 ELF64 shared libraries into portable C11:
1. **`elf64.py`**: Parses `PT_LOAD` segments, `.dynsym`, `.rela.dyn`/`.rela.plt` (skipping `APS2` packed relocs), `.plt` stubs, and `.eh_frame` FDE function boundaries (covering 100% of `.text`).
2. **`aarch64_decode.py`**: Decodes A64 scalar, FP, and AdvSIMD (NEON) 32-bit instructions into structured IR.
3. **`arm64_to_c.py`**: Emits self-contained C11 (`lhdcv5_aot.c`, `lhdcv3_aot.c`) operating on `lhdc_cpu_t` register state and static module memory images with relocation fixups (`*_aot_init()`).
4. **`backends/native-aot/include/lhdc_aot_rt.h`**: Provides unaligned-safe memory accessors, ARMv8 condition/flag helpers, saturating FP-to-integer conversions, and AAPCS64 host `libc`/`libm` shims (`malloc`, `calloc`, `free`, `memcpy`, `memset`, `sin`, `cos`, `sincos`, etc.).

This compiles cleanly on Linux (`gcc`/`clang`, `x86_64` & `aarch64`) and Windows (`MSVC`/`clang-cl`, `x64` & `ARM64`), respects PipeWire's `MemoryDenyWriteExecute=yes` sandbox, and cuts p50 encode latency by **1.8x–2.3x** compared to QEMU.

## 3. Optional IPC Backend (`core/include/lhdc_ipc.h`)

For debugging or oracle comparison, `backends/android-bionic-qemu` provides an isolated worker (`lhdc-codec-worker`) using `qemu-aarch64-static` on `x86_64` or direct Android `linker64` execution on `aarch64`. Every RPC message starts with a 32-byte little-endian `lhdc_ipc_hdr_t` (`magic = 0x4C484443` `"LHDC"`) followed by `payload_len` bytes:
- `LHDC_CMD_PING` (1), `LHDC_CMD_OPEN` (2), `LHDC_CMD_GET_BLOCK_SIZE` (3), `LHDC_CMD_ENCODE` (4), `LHDC_CMD_SET_BITRATE` (5), `LHDC_CMD_ADJUST_BITRATE` (6), `LHDC_CMD_CLOSE` (7).

## 4. Critical Encoding Contracts

1. **24-bit PCM Format**: Both `liblhdcv5.so` and `liblhdc.so` require **packed 3-byte little-endian `S24LE`** (6 bytes per stereo frame). Passing 4-byte `S24_32LE` causes severe distortion.
2. **Encoder Interval**: `lhdcv5BT_init_encoder` / `lhdcBT_init_encoder` require `interval` = `10` or `20` ms (`1` fails with `-10`).
3. **2-Byte Media Header**: Immediately after the 12-byte RTP header, both LHDC V5 and LHDC V3/V4 prepend `lhdc_media_hdr_t`:
   - `frame_count_and_flags = frames << 2`
   - `seq_no = packet_seq++`

## 5. Porting to New Platforms

1. Generate `lhdcv5_aot.c` and `lhdcv3_aot.c` from extracted `.so` libraries with `tools/aot_recompiler/arm64_to_c.py`, and compile `backends/native-aot/src/lhdc_native_backend.c`.
2. Call `lhdc_native_aot_get_encoder_ops()` via `core/include/lhdc_codec_api.h`.
3. Pack OS-native 24-bit/float32 PCM into packed 3-byte `S24LE` (helpers provided in `platforms/windows/include/lhdc_win_backend.h`) and reuse `core/include/lhdc_a2dp_defs.h` for A2DP Vendor IE negotiation (`0x0000053A` / `0x4C35` & `0x4C33`) and RTP media framing.
