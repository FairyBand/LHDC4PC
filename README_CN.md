[English](README.md) | 简体中文

# LHDC4PC

将 Android 手机端的 **LHDC V5** 与 **LHDC V3/V4** 高解析蓝牙 A2DP 音频编码带到 PC 端——通过静态二进制重编译直接在 **x86_64 与 ARM64 宿主机进程内原生运行**，无需 QEMU、运行时无需 Bionic Sysroot、无需后台 IPC 守护进程。

LHDC4PC 内置纯 Python 编写的 ARM64-to-C11 静态重编译器（`tools/aot_recompiler/`），可将手机 ROM 提取的 ARM64 LHDC 编码库（`liblhdcv5.so`、`liblhdcv5BT_enc.so`、`liblhdc.so`、`liblhdcBT_enc.so`）静态提升为可移植 C11 代码，直接原生编译运行于 **Linux x86_64**、**Linux AArch64**、**Windows x64** 与 **Windows ARM64**——并与 ARM64 QEMU Bionic 原版库实测对比实现 **11 组用例（2,200/2,200 帧）100% 比特级一致**。

## 核心特性

- **原生 AOT 后端（默认）**：宿主机进程内原生 C11 执行（44.1/48 kHz 下 p50 延迟 `19.5–29.7 µs`，比 QEMU 快 **1.8x–2.3x**，零守护进程与 IPC 开销）
- **支持 LHDC V5 (`0x4C35`) 与 LHDC V3/V4 (`0x4C33`)** A2DP Source 编码
- **可选采样率档位**：`44.1 kHz`、`48 kHz`、`96 kHz`、`192 kHz`（V5）及 `44.1 kHz`、`48 kHz`、`96 kHz`（V3/V4）
- **24-bit 与 16-bit PCM**：严格采用紧缩 3 字节 `S24LE`（及 `S16LE`）音频通路
- **码率调节与 ABR**：支持 `auto`（自适应）、`1000 kbps`、`900 kbps`、`500 kbps`、`400 kbps`
- **跨发行版 / 跨 PipeWire 版本 Linux 兼容**：版本无关的幂等补丁器（`1.0.x`–`1.6.x+`），自动识别系统 PipeWire 版本与多架构 SPA 目录（Fedora、Debian/Ubuntu、Arch、openSUSE，`x86_64` 与 `aarch64`）
- **多形态 ROM 提取工具**：支持官方 OTA 卡刷包（`payload.bin`）、线刷动态分区 `super.img`（RAW 与 Android Sparse）、独立分区镜像 `system.img`/`vendor.img`/`system_ext.img`/`product.img`/`odm.img`（EROFS/ext4/SquashFS）及已解包目录
- **Windows x64 与 Windows ARM64 支持**：`platforms/windows/` 提供基于 CMake 的 Native AOT 编译管线与 WASAPI `S24_32LE`/`float32` 转紧缩 `S24LE` 打包辅助函数

## 比特级一致性与延迟对比（Native AOT vs ARM64 QEMU）

全部 11 组编码/采样率/位深/码率配置（每组 200 帧，共 **2,200/2,200 帧 100% BIT-EXACT**）：

| 编码配置 | 帧一致性 | QEMU p50 | Native AOT p50 | 加速比 |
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

## 目录结构

```text
LHDC4PC/
├── core/include/                  # 跨平台 A2DP 定义、IPC 协议与编码器抽象接口
├── backends/
│   ├── native-aot/                # 路线 A：原生 C11 AOT 运行时、后端实现与比特级一致性测试
│   └── android-bionic-qemu/       # 可选 IPC 后端（x86_64 走 QEMU，aarch64 直跑 linker64）
├── platforms/
│   ├── linux-pipewire/            # 跨版本 PipeWire (1.0–1.6+) BlueZ5 SPA 插件、自动补丁器与脚本
│   └── windows/                   # Windows x64 / ARM64 CMake Native AOT 后端与 WASAPI 打包工具
├── tools/
│   ├── aot_recompiler/            # 纯 Python ELF64 解析器、AArch64 解码器与 C11 发射器
│   ├── extract_rom_lhdc.py/.sh    # 统一固件提取器（OTA ZIP / super.img / 分区镜像 / 目录）
│   ├── sparse_img.py              # 纯 Python Android Sparse 镜像解析器
│   ├── lp_extract.py              # 纯 Python Android 动态分区 (super.img) 解包器
│   ├── payload_extract.py         # Android OTA payload.bin 解包器
│   └── erofs_tool.py              # 纯 Python EROFS 镜像解包器
└── docs/                          # 架构说明与跨平台移植文档
```

## 快速开始（Linux / PipeWire）

1. **从官方固件提取 LHDC 编码库**（支持 OTA ZIP、`super.img`、`system.img`/`vendor.img` 或已解包目录）：
   ```bash
   ./tools/extract_rom_lhdc.sh /path/to/android_ota_or_super.img
   ```
2. **编译 Native AOT 编码库**（若系统已安装 `qemu-aarch64-static` 且提取了完整 sysroot，也可运行 11 组比特级一致性验证）：
   ```bash
   make -C backends/native-aot all
   # 可选：与 ARM64 QEMU 原版库进行 100% 比特级一致性对比测试
   # make -C backends/native-aot test
   ```
3. **编译并安装用户态 PipeWire SPA 覆盖层**（自动识别当前发行版 PipeWire 版本与多架构 SPA 目录）：
   ```bash
   ./platforms/linux-pipewire/scripts/build-pipewire-spa.sh --backend native
   ./platforms/linux-pipewire/scripts/install-user.sh
   systemctl --user daemon-reload
   systemctl --user restart pipewire.service wireplumber.service
   ```
   *（如需使用传统 IPC 守护进程后端，可传入 `--backend ipc` 并启用 `lhdc-codec-daemon.service`。）*
4. **查看当前蓝牙编码与采样率状态**：
   ```bash
   ./platforms/linux-pipewire/scripts/lhdc-status.sh
   ```

详细信息请参阅 [platforms/linux-pipewire/README.md](platforms/linux-pipewire/README.md) 与 [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md)。

## Windows（x64 与 ARM64）

Windows 后端位于 [platforms/windows/](platforms/windows/)，支持通过 CMake（`-DLHDC_LIBS_DIR=<提取的库目录>`）在 **Windows x64** 与 **Windows ARM64** 上直接编译 Native AOT 静态库与后端，并复用 `core/include/lhdc_codec_api.h` 及 WASAPI `S24_32LE`/`float32` 转紧缩 `S24LE` 工具函数。详情见 [platforms/windows/README.md](platforms/windows/README.md)。

## 实机验证

已在 Fedora 45（`x86_64`、PipeWire `1.6.11`、BlueZ `5.88`、WirePlumber `0.5.19`）搭配 **EDIFIER W830NB**（LHDC V5）完成实机验证，24-bit 音频播放清晰正常，支持多档采样率切换。

## 免责声明

本仓库**不包含任何专有 Android 或 Savitech 二进制文件**。使用者需使用 `tools/extract_rom_lhdc.sh` 从自己合法获取的设备官方固件中提取编码库。

## 开源协议

[MIT](LICENSE)
