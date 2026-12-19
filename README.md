# multisim-mcp

**简体中文** · [English](README.en.md)

让 AI 助手在本机 NI Multisim 中从元件和网络表生成可编辑的 `.ms14` 原理图，优化布线，用 F5 逐拍检查数字电路，并从瞬态波形测量振荡信号。本项目为非官方集成。

[打开快速开始](QUICKSTART.md#简体中文)

## 安装

在已安装并激活 Multisim 14.3 Patch 3、64 位 Python 3.11+、32 位 CPython 3.12 和 Node.js 20+ 的 Windows 上运行：

```powershell
npm install --global https://github.com/Arthyra/multisim-mcp/releases/download/v1.0.0/multisim-mcp-1.0.0.tgz
multisim-mcp.cmd install
multisim-mcp.cmd --doctor
```

在 MCP 客户端添加以下 stdio 配置（Windows）：

```json
{"mcpServers":{"multisim":{"command":"cmd.exe","args":["/d","/c","multisim-mcp.cmd"]}}}
```

网关默认安装到 `%LOCALAPPDATA%\multisim-mcp`。升级时先安装新版发布附件，再运行 `multisim-mcp.cmd update`，重连客户端。也可使用安装器生成的 `multisim.client.toml`。自定义解释器或 Multisim 目录可通过 `-Python64`、`-Python32`、`-MultisimPath` 指定。DeepSeek Harness 用户可另外安装 [dsh-multisim-mcp](https://www.npmjs.com/package/dsh-multisim-mcp)，将 `installDir` 设置为网关目录。

## v1.0.0 更新

- 整图布局按电路复杂度分配搜索时间，自动处理公共干线、反馈走线和引脚出线间距。应用前可预览，应用后核对端子分组。

- 空白托管工程用 `native_build_circuit` 一次提交元件和网络。支持 74LS00N 自动合封、开关键分配、全图布线与接线核对。常规批量建图首次保存时也会尝试自动布局，可设 `auto_layout=false` 保留摆位。
- `native_verify_sequence` 支持临时探测内部引脚。可查看首个错误节拍、采样间隔和各引脚在采样点之间的状态变化。完成后恢复原图，旧句柄需要刷新。
- `native_measure_oscillation` 按周期估值运行瞬态分析，从实际波形测量周期、频率和高电平占空比。可按引脚定位有明确网表映射的电压节点。
- 支持放置 XLV 和 XSC。增加阶段快照与数值分析失败恢复。仪器放置、数值波形与实际播放分别验证。

### v0.9.0 更新

- 新建图纸和打开工作副本时，默认显示符号管脚名称和印迹管脚名称。用 `show_pins=false` 沿用原设置。Multisim 全局偏好保持不变。
- 同一片 74LS00N 可放置 A 至 D 四个单元。布线前可检查物理脚号，布线后可预览就近接地。
- 用 F5 逐拍比较直接启动和复位启动。对模拟电路，可扫描多组 RLC 参数并从瞬态波形测量周期、频率和占空比。
- 首次布图会比较引脚顺序、导线交叉和画布边界。数值分析异常退出时，网关会尝试恢复自己独占的隔离副本。

升级后请重新连接 MCP 客户端。自绘扬声器面板仍需手动播放。详见[实验操作](QUICKSTART.md#实验电路补充操作)。

## 原理图布线

- **按电路复杂度自动规划。** `native_plan_sheet_layout` 自动分配搜索时间，连续多次没有改善时提前结束该轮搜索。默认返回推荐方案和图面指标变化。交付前可用 `native_check_layout(review_image=true)` 一次查看原生图和布局问题。
- **先按引脚摆位，再规划走线。** 整图规划可按网络推断器件分组，也支持手动分组和锁定位置。工具比较不同摆位和走线通道，尽量减少折弯、交叉和过密的平行线。
- **同一网络共用主干。** 新接线可以在同一次编辑中生成导线和原生分叉接点。已有电路可局部重排，并把交叉、重叠或长距离贴得过近的邻线一起纳入比较。
- **应用前可预览，应用后核对。** 在同一工作副本内比较候选方案，应用后核对引脚所属网络并检查碰撞。需要看差异时，可以导出同尺度的前后图。操作见[原理图排版与布线](QUICKSTART.md#原理图排版与布线)。

## 原生编辑与仿真

- **编辑原理图。** 从 Multisim 主数据库查找并放置指定型号的器件，保存可编辑的 `.ms14`，用原生网表核对电气连接。
- **自动核对数字电路。** 运行 Multisim 的交互仿真（手动启动的快捷键是 F5），逐组拨动开关，在指定仿真时间后读取实际灯态并对照真值表，最后恢复开关原位。
- **测电压、看波形。** 优先用 Native 后端运行直流工作点、瞬态或交流分析并读取结果。需要 COM 专用能力、跨后端复核或明确要求用 COM 时，可以把当前工程保存后交给 COM，网关会核对两个后端操作的是同一份文件。

## 兼容性与限制

- 实机支持 64 位 Windows 上的 32 位 NI Multisim `14.3.3.0`，其中 `multisim.exe` 的文件版本为 `14.3.1500.0`。安装器检查文件版本，Native 运行前校验关键模块的指纹。补丁和发行版的验证范围见[兼容性矩阵](QUICKSTART.md#multisim-143-compatibility)。
- 自动拨开关支持 `INTERACTIVE_DIGITAL_CONSTANT`，读灯支持红、绿、蓝、橙四种原生逻辑探针。时序电路可用 `native_verify_sequence` 逐拍比较。参见[实验工具与验证边界](QUICKSTART.md#实验工具与验证边界)。
- 布线规划会比较有限的候选方案。建议在工程副本上审阅结果，检查复杂反馈、电源和人工布线区域。
- COM 数值分析通过 Windows 自动化接口执行。保存用例的逻辑判定适用于输入保持固定的组合电路。Native 和 COM 各自在独立进程中运行，通过一个 stdio MCP 入口接入。

## 文档与上游

也可从源码在 PowerShell 中运行 `./install.ps1`，再将生成的 stdio 配置添加到 MCP 客户端。[QUICKSTART.md](QUICKSTART.md#简体中文)包含安装条件、诊断和验证步骤。[AGENTS.md](AGENTS.md)说明如何检查电路和保护原工程。

DeepSeek Harness 可通过仓库内的适配插件连接本机网关。安装和设置见 [Harness 适配插件](integrations/deepseek-harness/README.md)。

[Multisim Native MCP v0.5.2](https://github.com/y-wi/multisim-native-mcp/tree/v0.5.2) 提供原生编辑、检查和仿真。[Multisim MCP v1.3.1](https://github.com/yxy050208/multisim-mcp/tree/v1.3.1) 提供 COM 数值分析。本项目在两者之上增加整图排版与布线、交互仿真的逐行真值表判定，以及同一文件的工程交接。

## 许可证

网关采用 [MIT 许可](LICENSE)。使用时需要自行安装并激活 Multisim。Frida、非公开接口和上游依赖见[第三方声明](THIRD_PARTY_NOTICES.md)。
