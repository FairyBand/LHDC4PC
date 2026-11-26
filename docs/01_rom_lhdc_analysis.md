# ROM LHDC 音频编解码分析报告（一加 12 vs 一加 16）

## 1. 提取来源与对比

从官方 ColorOS OTA 包提取 `system.img` 并解包分析：

| 设备 / ROM | `liblhdc.so` | `liblhdcBT_enc.so` | `liblhdcv5.so` | `liblhdcv5BT_enc.so` |
| --- | --- | --- | --- | --- |
| **一加 12** (`ColorOS16.0.10.501Official.zip`) | 289,376 B (`528e9573...`) | 30,928 B (`27b53df5...`) | 158,168 B (`756da551...`) | 39,416 B (`d36edd9a...`) |
| **一加 16** (`OP16Color17.201.zip`) | 289,376 B (`528e9573...`) | 30,928 B (`fb5318b4...`) | 158,168 B (`756da551...`) | 39,416 B (`bb260fb4...`) |

- **结论**：两个 ROM 的核心编码器库 `liblhdc.so` 和 `liblhdcv5.so` **完全一致（SHA-256 相同）**；一加 16 的封装库 `liblhdcBT_enc.so` 和 `liblhdcv5BT_enc.so` 为较新构建（无 `__stack_chk_fail` 依赖），因此选用 **OP16** 库集。
- **无硬件/OEM 门控**：4 个 `.so` 均不依赖 `__system_property_get`、Binder、TrustZone/TEE 或硬件加密狗；`lhdcv5_enc_lic_mgr_chk` 仅检查内部句柄状态标志（`0x64`）。
- **无解码库**：ROM 仅包含编码器（A2DP Source 方向），不含解码器（PC 端作为 A2DP Source 向蓝牙耳机发射音频也仅需编码器）。

## 2. 运行时依赖与 Bionic Sysroot

Android 原生 `.so` 使用 ARM64 Bionic ABI（不能被 x86_64 glibc 直接 `dlopen`），完整传递依赖闭包已组装至 `extracted/sysroot/`：
- 动态链接器：`/system/bin/linker64` -> `/apex/com.android.runtime/bin/linker64`
- Bionic 核心：`/apex/com.android.runtime/lib64/bionic/{libc.so,libm.so,libdl.so}`
- 系统库（`/system/lib64/`）：`liblhdc.so`、`liblhdcBT_enc.so`、`liblhdcv5.so`、`liblhdcv5BT_enc.so`、`libcutils.so`、`liblog.so`、`libc++.so`、`libbase.so`、`libstdc++.so`

## 3. C API 接口（基于反汇编验证）

### 3.1 LHDC V5 (`liblhdcv5BT_enc.so`)

```c
// version 必须为 1
int lhdcv5BT_get_handle(int version, void **handle);
int lhdcv5BT_free_handle(void *handle);

// sample_rate: 44100, 48000, 96000, 192000
// bits_per_sample: 16, 24, 32
// bitrate_inx: 0..13 (9=AUTO -> 映射为 13)
//   g_bitrate_table = {64, 160, 192, 256, 320, 400, 500, 900, 1000, 1100, 1200, 1300, 1400, 99999, 1536000}
// mtu: A2DP MTU (如 672 / 1021)
// interval: 编码间隔（实测必须为 10 或 20 ms，传 1 会返回 -10）
// 注意：24-bit PCM 输入必须为紧缩 3 字节小端 S24LE（每立体声帧 6 字节），不可使用 4 字节对齐的 S24_32LE
int lhdcv5BT_init_encoder(void *handle, uint32_t sample_rate, uint32_t bits_per_sample,
                          uint32_t bitrate_inx, uint32_t mtu, uint32_t interval);

// 返回每声道每帧采样数 (如 48kHz@5ms = 240, 96kHz@5ms = 480)
int lhdcv5BT_get_block_Size(void *handle, int *samples_per_frame);

// 编码一帧或多帧 PCM
int lhdcv5BT_encode(void *handle, const void *in_pcm, uint32_t in_bytes,
                    void *out_buf, uint32_t out_buf_len,
                    uint32_t *written, uint32_t *out_frames);

int lhdcv5BT_set_bitrate(void *handle, uint32_t bitrate_inx);
int lhdcv5BT_get_bitrate(void *handle, uint32_t *bitrate_kbps);
int lhdcv5BT_set_max_bitrate(void *handle, uint32_t bitrate_inx);
int lhdcv5BT_set_min_bitrate(void *handle, uint32_t bitrate_inx);
int lhdcv5BT_adjust_bitrate(void *handle, int queue_len);
int lhdcv5BT_set_ext_func_state(void *handle, uint32_t field, int enabled);
```

### 3.2 LHDC V3 / V4 (`liblhdcBT_enc.so`)

```c
// version: 1=LHDC V3, 2=LHDC V3/V4, 3=LLAC, 4=LHDC V4
void *lhdcBT_get_handle(int version);
int lhdcBT_free_handle(void *handle);

// sample_rate: 44100, 48000, 96000; bits_per_sample: 16, 24
// bitrate_inx: 0..9; dual_channel_mode: 0/1; need_padding: 0; mtu: 1..4096; interval: 1..20
int lhdcBT_init_encoder(void *handle, int sample_rate, int bits_per_sample,
                        int bitrate_inx, int dual_channel_mode, int need_padding,
                        int mtu, int interval);

int lhdcBT_get_block_Size(void *handle);
int lhdcBT_encodeV3(void *handle, const void *in_pcm, void *out_buf,
                    uint32_t *written, uint32_t *out_frames);
int lhdcBT_set_bitrate(void *handle, int bitrate_inx);
int lhdcBT_get_bitrate(void *handle);
int lhdcBT_set_max_bitrate(void *handle, int bitrate_inx);
int lhdcBT_adjust_bitrate(void *handle, int queue_len);
```

## 4. A2DP 能力描述符与媒体帧封装（基于 `libbluetooth_jni.so`）

- **Vendor ID**：`0x0000053A`（Savitech，小端字节序 `3a 05 00 00`）
- **LHDC V5 Codec ID**：`0x4C35`（小端 `35 4c`），Capabilities 长度 `LOSC = 0x0d`（共 14 字节含长度字节）：
  - Byte 9: 采样率掩码（`0x01`=192k, `0x04`=96k, `0x10`=48k, `0x20`=44.1k）
  - Byte 10: 位深（bits 0..2: `0x01`=32bit, `0x02`=24bit, `0x04`=16bit）+ 最大码率（bits 4..5 `0x30`: `0x00`=1000, `0x10`=400, `0x20`=500, `0x30`=900 kbps）+ 最小码率（bits 6..7 `0xC0`: `0x00`=64, `0x40`=160, `0x80`=256, `0xC0`=400 kbps）
  - Byte 11: 版本（bits 0..3，`0x01`=v5.0）+ 帧时长（bits 4,6,7 `0xD0`: `0x10`=5ms）
  - Byte 12: 扩展特性（AR bit0, JAS bit1, Meta bit2, LosslessRaw bit5, LL bit6, Lossless bit7）
  - Byte 13: 新特性标志（bit 0）
  - **RTP 后 2 字节 LHDC V5 头**：`hdr[0] = frames_per_packet`（或 `(seq_no << 8) | ...`），`hdr[1] = seq_no`
- **LHDC V3/V4 Codec ID**：`0x4C33`（小端 `33 4c`），Capabilities 长度 `LOSC = 0x0b`（共 12 字节）：
  - Byte 9: 采样率（bits 0..3: `0x08`=44.1k, `0x04`=48k, `0x02`=88.2k, `0x01`=96k）+ 位深（bits 4..5: `0x20`=16b, `0x10`=24b）+ JAS(bit6)/AR(bit7)
  - Byte 10: 版本（bits 0..3）+ 最大码率（bits 4..5）+ LL(bit6) + Split(bit7)
  - Byte 11: 最小码率 / V4 / LLAC 标志
  - **RTP 后 2 字节 LHDC V3 头**：`uint16_le = (seq_no << 8) | (frames_count << 2)`
