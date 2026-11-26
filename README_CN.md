[English](README.md) | 简体中文

# LHDC4PC

将 Android 手机端的 **LHDC V5** 与 **LHDC V3/V4** 高解析蓝牙 A2DP 音频编码带到 PC 端。

LHDC4PC 通过在隔离的 `qemu-aarch64-static` 守护进程中运行 Android 原生 ARM64 Bionic LHDC 编码库，并通过低延迟二进制 IPC 协议桥接到桌面端蓝牙音频栈。

## 特性

- **支持 LHDC V5 (`0x4C35`) 与 LHDC V3/V4 (`0x4C33`)** A2DP Source 编码
- **可选采样率档位**：`44.1 kHz`、`48 kHz`、`96 kHz`、`192 kHz`（V5）及 `48 kHz`、`96 kHz`（V3/V4）
- **24-bit 与 16-bit PCM**：严格采用紧缩 3 字节 `S24LE`（及 `S16LE`）音频通路
- **码率调节与 ABR**：支持 `auto`（自适应）、`1000 kbps`、`900 kbps`、`500 kbps`、`400 kbps`
- **低延迟 IPC**：96 kHz / 24-bit（480 采样帧）端到端编码延迟中位数 p50 ≈ 123 µs
- **跨平台分层架构**：共享 C 核心层（`core/include/`）、Linux PipeWire 移植（`platforms/linux-pipewire/`）及 Windows 移植接口脚手架（`platforms/windows/`）

## 目录结构

```text
LHDC4PC/
├── core/include/                  # 跨平台 A2DP 定义、IPC 协议、编码器与传输抽象接口
├── backends/android-bionic-qemu/  # ARM64 Bionic Worker (crt_start.S + worker.c) 与宿主机 IPC 客户端
├── platforms/
│   ├── linux-pipewire/            # PipeWire 1.6.11 BlueZ5 SPA 插件、补丁、systemd 服务与安装脚本
│   └── windows/                   # Windows CMake/C 后端接口、WASAPI S24LE 打包工具与移植路线
├── tools/                         # Android OTA payload.bin / EROFS 解包与 Bionic Sysroot 构建工具
└── docs/                          # ROM 分析报告与跨平台架构文档
```

## 快速开始（Linux / PipeWire）

1. **从你的 Android 官方 OTA 包提取 LHDC 编码库与 Bionic Sysroot**：
   ```bash
   ./tools/extract_rom_lhdc.sh /path/to/android_ota.zip
   ```
2. **编译并测试 ARM64 Worker 与 IPC 桥接层**：
   ```bash
   make -C backends/android-bionic-qemu test
   ```
3. **编译并安装用户态 PipeWire SPA 覆盖层**：
   ```bash
   ./platforms/linux-pipewire/scripts/build-pipewire-spa.sh
   ./platforms/linux-pipewire/scripts/install-user.sh
   systemctl --user daemon-reload
   systemctl --user enable --now lhdc-codec-daemon.service
   systemctl --user restart pipewire.service wireplumber.service
   ```
4. **查看当前蓝牙编码与采样率状态**：
   ```bash
   ./platforms/linux-pipewire/scripts/lhdc-status.sh
   ```

详细信息请参阅 [platforms/linux-pipewire/README.md](platforms/linux-pipewire/README.md) 与 [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md)。

## Windows 移植接口

Windows 移植接口位于 [platforms/windows/](platforms/windows/)，复用 `core/include/lhdc_codec_api.h`、`lhdc_ipc.h` 与 `lhdc_a2dp_defs.h`，并已提供 WASAPI `S24_32LE` / `float32` 转紧缩 `S24LE` 的工具函数。欢迎贡献 Windows Named Pipe / WSL2 传输层与 Windows A2DP 驱动集成。

## 实机验证

已在 Fedora 45（`x86_64`、PipeWire `1.6.11`、BlueZ `5.88`、WirePlumber `0.5.19`）搭配 **EDIFIER W830NB**（LHDC V5）完成实机验证，24-bit 音频播放清晰正常，支持多档采样率切换。

## 免责声明

本仓库**不包含任何专有 Android 或 Savitech 二进制文件**。使用者需使用 `tools/extract_rom_lhdc.sh` 从自己合法获取的设备官方固件中提取编码库与 Bionic 运行时。

## 开源协议

[MIT](LICENSE)
