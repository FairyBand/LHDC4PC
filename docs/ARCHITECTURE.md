# LHDC4PC Architecture & Porting Guide

## 1. Overview

LHDC4PC enables proprietary Android ARM64 Bionic LHDC encoders (`liblhdcv5BT_enc.so`, `liblhdcv5.so`, `liblhdcBT_enc.so`, `liblhdc.so`) to run cleanly inside PC Bluetooth audio stacks without requiring root, kernel modules, or loading Bionic binaries directly into a glibc/Win32 process.

```text
+-----------------------------------------------------------------------+
|  OS Bluetooth Audio Stack                                             |
|  - Linux:   PipeWire + BlueZ5 SPA Plugin (platforms/linux-pipewire)   |
|  - Windows: WASAPI / A2DP Driver Adapter  (platforms/windows)         |
+-----------------------------------+-----------------------------------+
                                    |
                          core/include/lhdc_codec_api.h
                          core/include/lhdc_a2dp_defs.h
                                    |
                          core/include/lhdc_ipc.h
                     (Binary RPC over Stream Socket / Pipe)
                                    |
+-----------------------------------v-----------------------------------+
|  Isolated ARM64 Bionic Worker Process (backends/android-bionic-qemu)  |
|  - Host:   qemu-aarch64-static -L extracted/sysroot                   |
|  - Guest:  lhdc-codec-worker -> Android linker64 + Bionic libc        |
|  - Codecs: liblhdcv5BT_enc.so + liblhdcv5.so / liblhdcBT_enc.so       |
+-----------------------------------------------------------------------+
```

## 2. Why Process Isolation (IPC Bridge)?

On Linux, PipeWire runs with `MemoryDenyWriteExecute=yes` and uses `x86_64` glibc, whereas Android's LHDC libraries target `aarch64` Bionic ABI. Running `lhdc-codec-worker` as a separate user-level daemon under `qemu-aarch64-static`:
- Keeps PipeWire's sandbox intact.
- Eliminates glibc/Bionic symbol and TLS conflicts.
- Achieves low encode latency (measured **p50 = 123 µs** per 480-sample 96 kHz / 24-bit frame over Unix domain socket IPC).

## 3. Binary IPC Protocol (`core/include/lhdc_ipc.h`)

Every RPC message starts with a 32-byte little-endian `lhdc_ipc_hdr_t` (`magic = 0x4C484443` `"LHDC"`) followed by `payload_len` bytes:

- `LHDC_CMD_PING` (1): version check (`LHDC_IPC_VERSION = 1`).
- `LHDC_CMD_OPEN` (2): payload `lhdc_open_req_t`; returns `lhdc_open_resp_t` (`samples_per_frame`, `bytes_per_frame`, `bitrate_kbps`).
- `LHDC_CMD_GET_BLOCK_SIZE` (3): returns `arg0 = samples_per_frame`, `arg1 = bytes_per_frame`.
- `LHDC_CMD_ENCODE` (4): payload is raw PCM (`bytes_per_frame` bytes); returns encoded LHDC frames with `arg0 = written`, `arg1 = out_frames`, `arg2 = bitrate_bps`.
- `LHDC_CMD_SET_BITRATE` (5): `arg0 = bitrate_inx` (`0..13`, `9 = AUTO`).
- `LHDC_CMD_ADJUST_BITRATE` (6): `arg0 = queue_len` (for ABR).
- `LHDC_CMD_CLOSE` (7): frees active encoder handle.

## 4. Critical Encoding Contracts

1. **24-bit PCM Format**: Both `liblhdcv5.so` and `liblhdc.so` require **packed 3-byte little-endian `S24LE`** (6 bytes per stereo frame). Passing 4-byte `S24_32LE` causes severe distortion.
2. **Encoder Interval**: `lhdcv5BT_init_encoder` / `lhdcBT_init_encoder` require `interval` = `10` or `20` ms (`1` fails with `-10`).
3. **2-Byte Media Header**: Immediately after the 12-byte RTP header, both LHDC V5 and LHDC V3/V4 prepend `lhdc_media_hdr_t`:
   - `frame_count_and_flags = frames << 2`
   - `seq_no = packet_seq++`

## 5. Porting to New Platforms (Windows / macOS)

1. Implement `lhdc_transport_ops_t` (Named Pipe / `AF_UNIX` / TCP loopback / `AF_VSOCK` on Windows) and `lhdc_encoder_ops_t` using `core/include/lhdc_ipc.h`.
2. Pack OS-native 24-bit/float32 PCM into packed 3-byte `S24LE` (helpers provided in `platforms/windows/include/lhdc_win_backend.h`).
3. Reuse `core/include/lhdc_a2dp_defs.h` for A2DP Vendor IE negotiation (`0x0000053A` / `0x4C35` & `0x4C33`) and RTP media framing.
