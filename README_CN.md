[English](README.md) | 简体中文

# LHDC4PC

将 **LHDC V5** 与 **LHDC V3/V4** 高解析蓝牙 A2DP 音频编码带到 PC 端——采用**统一双层能力架构**：**无需提取手机固件即可开箱编译运行**（内置基于 AOSP 17 开源实现的纯 C99 LHDC V5 编码器），当用户提取手机固件并编译 Native AOT 模块后，**运行时自动升级解锁完整 OEM 特性**。

## 双层能力架构

| 能力层级 | 激活方式 | 支持范围 |
| --- | --- | --- |
| **基础层：内置开源 C99（默认）** | 零固件提取、开箱编译（`backends/opensource-lhdcv5/`） | **LHDC V5（有损）**：`44.1 / 48 / 96 / 192 kHz`、`16-bit` 与紧缩 `24-bit S24LE`、最高 `1000 kbps`、ABR（`auto`） |
| **完整层：Native AOT 自动升级（可选）** | 提取手机固件并生成 `liblhdc_native.so`（运行时通过 `dlopen` 自动加载） | **完整已验证 OEM 特性**：在 V5 有损基础上额外解锁 **LHDC V3/V4**、**V5 32-bit PCM** 与 **V5 AR / JAS / META** 扩展 |

> **一加 16 固件实测说明**：本项目已完成 **OnePlus 16**（`OP16Color17.201.zip`）固件的完整对比验证。经反汇编与实测确认，一加 16 的 `liblhdcv5BT_enc.so` 在 `lhdcv5BT_init_encoder` 中硬编码关闭了无损开关（`is_lossless_enable=0`）且 `lhdcv5BT_set_lossless_raw_enable` 为空桩，因此能力掩码中不对外宣称 Lossless。

## 实测一致性、音质环回与延迟对比

### 1. 开源 C99 vs 一加 16 Native AOT 与解码环回测试

全部 7 组 LHDC V5 有损配置均与一加 16 Native AOT 实现 **100% 数据包级比特一致**，通过 `LHDC-V5-Decoder` 解码环回信噪比达 **64.4–67.3 dB**，C99 编码 p50 延迟低至 **7.2–46.7 µs**：

| 编码配置 | 与 OP16 包一致性 | 解码环回 SNR | 开源 C99 p50 | Native AOT p50 |
| --- | --- | --- | --- | --- |
| `V5 44.1k/24b 1000k` | 200/200 EXACT | 64.4 dB | 19.2 µs | 36.4 µs |
| `V5 48k/16b 500k` | 66/66 EXACT | 66.7 dB | 10.3 µs | 25.8 µs |
| `V5 48k/24b 500k` | 66/66 EXACT | 67.0 dB | 7.8 µs | 21.2 µs |
| `V5 48k/24b 1000k` | 200/200 EXACT | 67.0 dB | 9.7 µs | 26.1 µs |
| `V5 48k/24b AUTO` | 50/50 EXACT | 66.9 dB | 7.2 µs | 19.6 µs |
| `V5 96k/24b 1000k` | 200/200 EXACT | 67.3 dB | 25.9 µs | 63.3 µs |
| `V5 192k/24b 1000k` | 200/200 EXACT | 67.2 dB | 46.7 µs | 112.3 µs |

### 2. 一加 16 Native AOT 全特性验证（16 组用例 / 3,200 帧）

在原 11 组用例基础上新增 **V4**（`48k/24b 500k`，比 QEMU 快 6.9 倍）、**V5 AR**、**V5 JAS**、**V5 META**、**V5 32-bit PCM**，全部 **16 组（3,200/3,200 帧）与 ARM64 QEMU 原版库 100% 比特级一致**。

## 目录结构

```text
LHDC4PC/
├── core/                          # 跨平台 A2DP 定义、编码器抽象接口、能力位掩码与统一 dlopen 分发器
├── backends/
│   ├── opensource-lhdcv5/         # 基础层：纯 C99 开源 LHDC V5 编码器（零 malloc、零 ROM 依赖）
│   ├── native-aot/                # 完整层：ARM64-to-C11 静态 AOT 后端与 16 组比特级一致性测试
│   └── android-bionic-qemu/       # 可选 IPC 对比后端（x86_64 走 QEMU，aarch64 直跑 linker64）
├── platforms/
│   ├── linux-pipewire/            # 跨版本 PipeWire (1.0–1.6+) BlueZ5 SPA 插件与统一构建安装脚本
│   └── windows/                   # Windows CMake 后端与 WASAPI 打包工具（内核态 A2DP 驱动：TODO）
├── tools/
│   ├── aot_recompiler/            # 纯 Python ELF64 解析器、AArch64 解码器与 C11 发射器
│   └── extract_rom_lhdc.py/.sh    # 统一固件提取器（OTA ZIP / super.img / 分区镜像 / 目录）
└── docs/                          # 架构说明、ROM 分析报告与 Windows 内核驱动路线图
```

## 系统要求（仅限 Linux）

- **支持平台**：`1.0` 版本**仅支持 Linux**（`x86_64` 与 `aarch64`）；**Windows 签名内核态 A2DP 驱动尚在 TODO 阶段**。
- **音频栈**：PipeWire `1.0.x`–`1.6.x+`、BlueZ 5、WirePlumber、`systemd --user`。
- **构建工具链**：`gcc`、`make`、`meson`、`ninja`、`pkg-config`、`curl`（或 `wget`）、`python3 >= 3.10`，以及开发头文件（`pipewire`、`bluez`、`glib2`、`dbus`）。
- **COUI 17 图形管理程序（`lhdc-manager`）**：
  - `Python >= 3.10`（仅依赖标准库，无需任何 `pip` 第三方包）
  - `PyGObject`（`python3-gobject` / `python3-gi`）
  - `GTK4 >= 4.10` 与 `Libadwaita >= 1.5`
  - PipeWire / PulseAudio 命令行工具（`pactl`、`pw-cli`、`pw-dump`）
  - 覆盖主流发行版：**Fedora 40+**、**Ubuntu 24.04+**、**Debian 13+**、**Arch Linux**、**openSUSE Tumbleweed**。
- **可选（传统 IPC / 对比验证用）**：`aarch64-linux-gnu-gcc` 与 `qemu-user-static-aarch64`（`x86_64` 宿主机）。

快速安装依赖：
```bash
# Fedora
sudo dnf install gcc make meson ninja-build pkgconf-pkg-config curl python3 python3-gobject gtk4 libadwaita pipewire-devel bluez-libs-devel glib2-devel dbus-devel pulseaudio-utils

# Ubuntu / Debian (24.04+ / 13+)
sudo apt install gcc make meson ninja-build pkg-config curl python3 python3-gi gir1.2-gtk-4.0 gir1.2-adw-1 libpipewire-0.3-dev libbluetooth-dev libglib2.0-dev libdbus-1-dev pulseaudio-utils

# Arch Linux
sudo pacman -S gcc make meson ninja pkgconf curl python python-gobject gtk4 libadwaita pipewire bluez-libs glib2 dbus libpulse
```

## 快速开始（Linux / PipeWire）

### 方式 A：零固件纯开源开箱运行（支持直接通过 GUI 一键安装）
可以直接启动 **COUI 17 图形管理程序**，在**「安装与服务」**页一键完成构建、安装及固件加载：
```bash
./platforms/linux-pipewire/scripts/lhdc-manager
```
或使用命令行：
```bash
# 1. 编译统一模式 SPA 插件（未检测到提取库时自动使用内置 C99 LHDC V5）
./platforms/linux-pipewire/scripts/build-pipewire-spa.sh --backend auto
./platforms/linux-pipewire/scripts/install-user.sh
systemctl --user daemon-reload
systemctl --user restart pipewire.service wireplumber.service
```

### 方式 B：提取固件解锁完整 OEM 特性（已通过 OnePlus 16 固件测试）
```bash
# 1. 从官方固件提取 LHDC 编码库
./tools/extract_rom_lhdc.sh /path/to/OP16Color17.201.zip

# 2. 重新以 auto 模式构建（自动额外编译 liblhdc_native.so）
./platforms/linux-pipewire/scripts/build-pipewire-spa.sh --backend auto
./platforms/linux-pipewire/scripts/install-user.sh
systemctl --user restart pipewire.service wireplumber.service
```

查看当前状态或启动 **COUI 17 风格 GTK4 图形管理程序**（兼顾触屏与鼠标）：
```bash
# 命令行查看状态与实时遥测
./platforms/linux-pipewire/scripts/lhdc-status.sh

# 启动 COUI 17 图形管理程序
./platforms/linux-pipewire/scripts/lhdc-manager
```

GUI 管理程序支持一键构建/安装/卸载 PipeWire 插件、选择手机固件文件/目录并自动编译 Native AOT、切换 LHDC 实现方式、热控码率/ABR、切换采样率配置（与 GNOME/KDE 系统蓝牙下拉菜单完全同步）以及实时连接状态与编码延迟看板。

详细信息请参阅 [platforms/linux-pipewire/README.md](platforms/linux-pipewire/README.md) 与 [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md)。

## Windows 端（TODO：正式签名内核态 A2DP 驱动）

- **当前状态**：[platforms/windows/](platforms/windows/) 已提供 CMake Native AOT 静态库与 WASAPI `S24_32LE`/`float32` 转紧缩 `S24LE` 打包辅助函数。
- **TODO（未来规划，当前暂不实施）**：基于已有的正式签名渠道实现 **Windows KMDF 蓝牙 A2DP 内核驱动**（在 `BthPort.sys` 之上替换 `BthA2dp.sys` + ACX/WaveRT 原生音频端点 + 内核态纯 C99 LHDC V5 编码器），彻底避免 WinUSB 独占网卡与 VB-CABLE 虚拟声卡。详细规划见 [docs/02_opensource_and_win_kernel_driver_plan.md](docs/02_opensource_and_win_kernel_driver_plan.md)。

## 实机与固件验证

- **OEM 固件测试**：已通过 **OnePlus 16**（`OP16Color17.201.zip`）固件完整验证。
- **蓝牙耳机实机**：已在 Fedora（`x86_64`、PipeWire `1.6.11` / `1.6.12`、BlueZ `5.88`、WirePlumber `0.5.19`）搭配 **EDIFIER W830NB**（LHDC V5）完成实机验证，24-bit 音频播放清晰正常，支持多档采样率切换。

## 免责声明与协议

本仓库**不包含任何专有 Android 或 Savitech 二进制文件**。内置开源 C99 LHDC V5 编码器位于 `backends/opensource-lhdcv5/third_party/lhdcv5_enc/`，基于 AOSP 17 开源实现（通过 `WillyBilly06/LHDC-V5-Encoder` 移植），采用 Apache-2.0 协议。如需启用第二层 OEM 完整特性，请使用 `tools/extract_rom_lhdc.sh` 从自己合法获取的设备官方固件中提取 `.so` 文件。

## 开源协议

[MIT](LICENSE)
