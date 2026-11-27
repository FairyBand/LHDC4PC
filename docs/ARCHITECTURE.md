# LHDC4PC Architecture & Porting Guide

## 1. Overview

LHDC4PC uses a **unified two-tier architecture** on **x86_64** and **ARM64** hosts without root, kernel modules, or runtime emulation:

1. **Tier 1 (Default / Out of the Box)**: `backends/opensource-lhdcv5` embeds a pure C99 open-source LHDC V5 encoder (Apache-2.0, derived from AOSP 17 via `WillyBilly06/LHDC-V5-Encoder`) with zero firmware extraction required (`LHDC_CAP_V5_LOSSY | LHDC_CAP_ABR`).
2. **Tier 2 (Automatic Runtime Upgrade)**: `core/src/lhdc_unified_backend.c` checks for `liblhdc_native.so` (`backends/native-aot`) via `dlopen` at startup. When Android OEM firmware libraries are extracted and compiled, it automatically upgrades the active `lhdc_encoder_ops_t` vtable to unlock **LHDC V3/V4**, **V5 32-bit PCM**, and **V5 AR / JAS / META** extensions (verified 16/16 cases / 3,200 frames 100% bit-exact on OnePlus 16 firmware).

```text
+-----------------------------------------------------------------------+
|  OS Bluetooth Audio Stack                                             |
|  - Linux:   PipeWire (1.0–1.6+) BlueZ5 SPA (platforms/linux-pipewire) |
|  - Windows: WASAPI / CMake Backend (Kernel A2DP Driver: TODO)         |
+-----------------------------------+-----------------------------------+
                                    |
                          core/include/lhdc_codec_api.h
                          core/include/lhdc_unified_backend.h
                                    |
         +--------------------------+--------------------------+
         | (Tier 1: Built-in)       | (Tier 2: dlopen Upgrade) | (Optional Legacy IPC)
         v                          v                          v
+-------------------------+ +-------------------------+ +-------------------------+
| Open-Source C99 V5      | | Native AOT Backend      | | ARM64 Bionic Worker     |
| (backends/opensource-   | | (backends/native-aot)   | | (backends/android-      |
|  lhdcv5)                | | - ARM64 .so -> C11      | |  bionic-qemu)           |
| - 44.1-192k V5 Lossy    | | - V3/V4 + V5 S32/AR/    | | - x86_64: qemu-aarch64  |
| - 100% pkt-exact w/OP16 | |   JAS/META (16/16 exact)| | - AF_UNIX binary RPC    |
+-------------------------+ +-------------------------+ +-------------------------+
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
