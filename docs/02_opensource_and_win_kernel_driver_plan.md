# LHDC4PC 开源编解码与 Windows 内核驱动路线规划

本文档记录 `LHDC4PC` 在保留现有 Android ARM64 二进制提取 + Native AOT 路线的基础上，新增**纯开源 LHDC V5 分支（阶段一主攻 Linux）**以及**Windows 正式签名内核驱动路线（阶段二推进）**的架构设计与实施计划。

---

## 1. 统一双层能力架构（已合并实施）

经进一步评估，将原有的“纯开源”与“Native AOT 专有扩展”两条路线合并为**统一双层能力架构**：
- **基础层（默认开箱可用）**：内置 `backends/opensource-lhdcv5/`（纯 C99 开源 LHDC V5，Apache-2.0，零 ROM 提取），能力掩码严格限定为 `LHDC_CAP_V5_LOSSY | LHDC_CAP_ABR`。
- **完整层（可选固件提取自动升级）**：通过 `core/src/lhdc_unified_backend.c` 在运行时 `dlopen` 检测 `liblhdc_native.so`。若存在，自动切换至 Native AOT 后端并按其 `capabilities` 掩码解锁 **LHDC V3/V4**、**V5 32-bit PCM** 与 **V5 AR / JAS / META**。
- **OnePlus 16 实测结论**：`liblhdcv5BT_enc.so` 的 `lhdcv5BT_set_ext_func_state` 实际为 5 参数 ABI（`field 0=AR, 2=JAS, 3=META`），而 `lhdcv5BT_init_encoder` 内部硬编码 `is_lossless_enable=0` 且 `lhdcv5BT_set_lossless_raw_enable` 为空桩，因此能力掩码中不开启 Lossless。16 组完整特性用例（3,200 帧）已通过 ARM64 QEMU 100% 比特级一致验证，且 7 组 V5 有损配置 C99 与 OnePlus 16 Native AOT 达到 **100% 数据包级一致**。

---

## 2. 开源编码器 vs 手机厂商 Savitech 认证 OEM 二进制功能对比

基于当前仓库 `extracted/op16/`（一加 16 ColorOS 17.0.1.201 `liblhdcv5BT_enc.so`、`liblhdcv5.so`、`liblhdcBT_enc.so`、`liblhdc.so`）的导出符号与字符串实证，对比 AOSP 17 开源版本如下：

| 功能特性 | AOSP 17 开源版（Rust / C99 移植） | 手机厂商 OEM 二进制（`extracted/op16` 实测符号） |
| --- | --- | --- |
| **LHDC V5 有损编码**（44.1 / 48 / 96 / 192 kHz, 16/24-bit 紧缩 `S24LE`, 立体声, 5 ms 帧, 最高 1000 kbps） | 完整支持 | 完整支持 |
| **LHDC V5 无损模式**（Lossless / Lossless Raw, 1100–1536 kbps） | **不含**（核心明确为 lossy，拒绝 > 1000 kbps 码率档位） | 完整内置：`lhdc_enc_lossless_*`、`lhdcv5BT_set_lossless_raw_enable`、`g_bitrate_table_lless24_{44k,48k,96k,192k}`、`g_bitrate_table` 含 `1100–1400 / 1536 kbps` |
| **AR 空间音频 / 头部追踪陀螺仪**（`LHDCV5_FEAT_AR`） | **未包含** | 完整内置：`lhdcv5_util_ar_set_cfg`、`lhdcv5_util_ar_get_cfg`、`lhdcv5_util_ar_set_gyro_pos` |
| **JAS / META 扩展元数据与自定义 exAPI** | **未包含**完整扩展处理 | 完整内置：`lhdcv5BT_set_ext_func_state`、`lhdcv5BT_{set,get}_user_exconfig`、`lhdcv5BT_set_user_exdata`、`lhdcv5BT_get_user_exApiver` |
| **VBR 精细调节与 OEM ABR 调优** | 仅基础 `lhdcv5BT_enc.c` ABR 逻辑（C99 移植版需从 AOSP `lhdcv5BT_enc.c` 补齐） | 完整内置：`lhdcv5_util_vbr_process`、`lhdcv5_util_set_vbr_{up,dn}_{th,intv}`、`lhdcv5BT_set_abr_{default,max}_bitrate_inx` |
| **LHDC V3 / V4 / LLAC**（`0x4C33`） | **完全未开源** | 完整支持（`liblhdc.so` + `liblhdcBT_enc.so`，含 `llac_enc_*`、`lhdcv4_*`） |
| **内核态适配与分发合规** | **极佳**（Apache-2.0，纯 C99 移植版零 `malloc`、零 OS 依赖，可直接编入 ring 0） | 闭源专有二进制，无法直接源码级编译进内核驱动 |

**结论**：开源编码器在 **LHDC V5 标准高解析有损蓝牙音频（最高 24-bit/192 kHz、1000 kbps）** 上已足够胜任日常主力使用，但在无损、空间音频陀螺仪、扩展元数据、OEM 级 VBR 调优以及 V3/V4/LLAC 兼容上，确实不如手机厂商系统自带的 Savitech 认证二进制全面。

---

## 3. 阶段一（当前主攻）：Linux 开源 LHDC V5 后端与 PipeWire 集成

### 3.1 上游源码选型与基准对比

- **候选 A（推荐主选）：纯 C99 零依赖核心**
  - 来源：`WillyBilly06/LHDC-V5-Encoder`（12 个纯 C99 源文件，Apache-2.0，零 OS 依赖、零 `malloc`）+ 从 AOSP Apache-2.0 `lhdcv5BT_enc.c` 移植上层 ABR 状态机。
  - 优势：无需 `rustc`/`cargo` 工具链，Meson / CMake 编译门槛极低，且核心代码可**直接复用**到阶段二的 Windows 内核驱动（ring 0）。
- **候选 B（权威基线参照）：AOSP 17 原版 Rust 核心**
  - 来源：AOSP `platform/packages/modules/Bluetooth` → `system/audio/codecs/lhdcv5`（参考 `DBeidachazi/liblhdcv5` 的 `lhdcv5BT.h` C ABI 封装）。
  - 优势：上游权威实现本身，适合做基准对照与上游同步跟踪。

**基准验证闭环**（利用当前仓库已有的 `extracted/op16` Native AOT 与社区净室解码器 `WillyBilly06/LHDC-V5-Decoder`）：
1. **C99 vs AOSP Rust 比特级校验**：验证 44.1 / 48 / 96 / 192 kHz、16/24-bit 及动态码率切换下的输出 100% bit-exact。
2. **开源 V5 vs OEM `.so` 对比测试**：运行编解码环回测试对比 SNR/波形还原度，并实测 p50/p99 编码延迟。
3. **PipeWire + 真机耳机实测**：在 Linux 实机上验证 44.1 / 48 / 96 / 192 kHz、`S24LE` 紧缩格式与 ABR 切换稳定性。

### 3.2 架构集成（复用现有成熟 PipeWire SPA 框架）

- 新增目录 `backends/opensource-lhdcv5/`，实现 `lhdc_encoder_ops_t`（`core/include/lhdc_codec_api.h`）。
- 在 `platforms/linux-pipewire/spa/a2dp-codec-lhdc.c` 与 `platforms/linux-pipewire/scripts/build-pipewire-spa.sh` 中增加 `--backend opensource` 模式：
  - 纯开源构建时优雅禁用 V3/V4 Profile（或支持开源 V5 + 可选外部 V3 混合构建）。
- 保留现有非侵入式用户态 `SPA_PLUGIN_DIR` 覆盖层与 PipeWire `1.0–1.6+` 跨发行版幂等补丁器优势；同步跟进上游 PipeWire `bluez5-codec-lhdc` 选项进展，评估后续兼容或上游化。

### 3.3 体验增强（借鉴 `lldvm/LHDC-Switch`）

- 细化固定码率档位：`400 / 500 / 700 / 800 / 900 / 1000 kbps` + 带上限控制的 ABR 自动模式。
- 在 `lhdc-status.sh` 与 SPA 属性中增加实时链路遥测：实际协商采样率/位深、目标码率与当前发送码率、队列长度、ABR 升降档计数。

---

## 4. 阶段二（后续推进）：Windows 正式签名内核驱动路线（替代 `BthA2dp.sys`）

### 4.1 为何放弃 WinUSB + BTstack 路线

现有开源 Windows 方案（`SeiyaFunaokaJP/BlueCaster`、`lldvm/LHDC-Switch`）均因缺少内核驱动签名证书而采取 **WinUSB 接管蓝牙控制器 + 用户态 BTstack** 的折中路线，存在三大硬伤：
1. 独占整块蓝牙网卡，导致同一控制器上的蓝牙鼠标、键盘、手柄等外设全部断开；
2. 依赖 BTstack 存在非商业/个人用途的许可与分发限制；
3. 部分方案需额外安装第三方虚拟声卡（如 VB-CABLE）绕行音频捕获。

鉴于已具备可被正常启动（非测试模式）Windows 直接加载的驱动签名渠道，阶段二直接采用**正规 Windows 内核驱动路线**（对标 *Alternative A2DP Driver* 架构）。

### 4.2 目标内核架构

```text
Windows Audio Engine (WASAPI 共享 / 独占)
    │
    ▼
[核心层 2] ACX / PortCls WaveRT 音频端点 (原生暴露 16/24-bit, 44.1–192 kHz)
    │
    ▼
[核心层 3] 内核态开源 LHDC V5 编码引擎 (纯 C99 零 malloc) + RTP/媒体头打包
    │                                          ▲
    ▼                                          │ DeviceIoControl (遥测/码率/ABR控制)
[核心层 1] KMDF A2DP Profile Driver ───────────┴── 用户态托盘/CLI 控制端 (可选)
    │      (IRP_MJ_INTERNAL_DEVICE_CONTROL + IOCTL_INTERNAL_BTH_SUBMIT_BRB / BRB_L2CA_*)
    ▼
微软收件箱 BthPort.sys (蓝牙鼠标/键盘/手柄/HFP 等外设保持 100% 正常共存)
```

1. **核心层 1：KMDF 蓝牙 A2DP Profile Driver（位于 `BthPort.sys` 之上）**
   - 通过定制 `.inf` 仅匹配并绑定蓝牙音频设备的 A2DP Sink 服务（替换微软收件箱 `BthA2dp.sys`），不影响 `BthPort.sys` 管理的其他蓝牙外设。
   - 通过 `IRP_MJ_INTERNAL_DEVICE_CONTROL` + `IOCTL_INTERNAL_BTH_SUBMIT_BRB` 提交 `BRB_L2CA_*`（打开/配置/收发信令与媒体 L2CAP 通道）及 SDP 查询。
   - 实现标准 AVDTP 状态机（`Discover` → `GetAllCapabilities` → `SetConfiguration` → `Open` → `Start` → `Suspend` → `Close`）与 Savitech Vendor IE（`0x0000053A` / `0x4C35`）能力协商，并保留 SBC / AAC 共存与回退能力。
2. **核心层 2：Windows 音频子系统接口（ACX / PortCls WaveRT）**
   - 优先评估现代 KMDF **ACX (Audio Class Extension)**（若需兼顾较旧 Win10 版本则评估 PortCls `IMiniportWaveRT`），直接向 Windows Audio Engine 注册原生高解析播放端点。
   - 原生暴露 `16-bit / 24-bit`、`44.1 / 48 / 96 / 192 kHz` 格式，支持 WASAPI 共享与独占模式，**零虚拟声卡依赖**。
   - 同步接入 AVRCP 绝对音量控制与设备连接/休眠生命周期管理。
3. **核心层 3：内核态编码引擎与实时安全规范**
   - 直接复用阶段一验证通过的 **纯 C99 零 `malloc` 开源 LHDC V5 核心** + `core/include/lhdc_a2dp_defs.h` + `platforms/windows/include/lhdc_win_backend.h`（WASAPI `S24_32LE`/`float32` 转紧缩 3 字节 `S24LE`）。
   - **内核安全规范**：
     - 编码器实例内存在设备打开时通过 `ExAllocatePool2` 一次性分配，实时音频编码路径**零动态分配**；
     - 编码计算放在专用 `PASSIVE_LEVEL` 内核工作线程中执行，若涉及浮点/SIMD 运算必须使用 `KeSaveExtendedProcessorState` / `KeRestoreExtendedProcessorState` 严格保护扩展处理器状态，杜绝 `DISPATCH_LEVEL` 崩溃与 FPU 状态污染；
     - 预留 `DeviceIoControl` 控制接口供用户态托盘程序读取实时链路遥测、切换码率/ABR 上限；若未来需要 OEM 专有 V3/V4/无损扩展，可进一步评估可选用户态编码伴侣通道而不污染 ring 0。

### 4.3 Windows 工程验证与签名交付清单

- 建立 WDK + KMDF + ACX/PortCls 构建管线（支持 `x64` 与 `ARM64`）。
- 开启 **Driver Verifier**（Special Pool、IRQL Checking、Pool Tracking、Force Pending I/O）配合双机 **WinDbg** 验证无 BSOD、无内存/句柄泄漏。
- 通过 **HVCI（内核隔离 / 内存完整性）** 兼容性检查（无 RWX 内存页、严格符合 Code Integrity 规范）。
- 产出完整驱动包（`.sys` + `.inf` + `.cat`），经签名渠道签署后，在正常启动的 Windows（非测试模式）下完成安装、高解析播放、休眠唤醒、断开重连及卸载回滚测试。

---

## 5. 待确认事项与风险清单

1. **阶段一编码器首选确认**：推荐以**纯 C99 零依赖核心（候选 A）**为主选（兼顾阶段二 Windows 内核复用），同时用 AOSP 原版 Rust（候选 B）与 `extracted/op16` Native AOT 做比特/延迟基线对比。
2. **阶段二启动前需确认的 Windows 环境边界**：
   - 驱动签名渠道的具体机制（例如 EV + Microsoft Attestation / WHQL / 特定受信任证书链）以及目标系统是否默认开启 **HVCI（内存完整性）**；
   - 最低支持的 Windows 版本要求（仅 Win11 24H2+ 可优先采用 ACX；若需兼顾 Win10 22H2 则优先评估 PortCls WaveRT）。
