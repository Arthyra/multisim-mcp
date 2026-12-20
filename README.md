# multisim-mcp

**简体中文** · [English](README.en.md)

**面向 NI Multisim 的非官方 MCP 服务器，支持原理图自动生成、智能布局布线、电路仿真与结果验证。**

通过自然语言控制本机 Multisim，从选取元件、绘制原理图到分析仿真结果，生成可直接打开、编辑和运行的原生 `.ms14` 工程。

本项目在上游项目的基础上，**大幅增强了原理图自动布局与布线能力**。内置的全局布局规划器和自适应布线算法根据网络连接、信号流向和引脚分布，联合优化器件排列与走线路径，减少导线交叉、重叠和冗余折弯，降低对 AI 模型空间规划能力的依赖。

[快速开始](QUICKSTART.md#简体中文) · [v1.0.0 更新](#v100-更新) · [布局与布线示例](QUICKSTART.md#原理图排版与布线)

## 核心特性

- **智能布局布线** — 自动规划整张图，也可锁定已有器件，只调整局部走线。
- **原生原理图编辑** — 从元件库检索和放置器件，调整方向、参数和引脚连接。
- **自动电路构建** — 提交元件清单和网络连接，一次完成摆位、布线与连接核对。
- **交互式仿真** — 控制数字开关，读取逻辑状态，核对真值表和时序电路的逐拍输出。
- **数值分析** — 支持直流工作点、瞬态分析、交流扫频、参数扫描和波形测量。
- **电路检查与诊断** — 核对引脚所属网络，定位线路重叠、元件遮挡和引脚进线问题。
- **工程保护与恢复** — 在临时副本上预览修改，使用阶段快照恢复工作。

## 安装与配置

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

- **大幅增强自动布局布线能力。** 新增全局布局规划器，结合信号流向和引脚顺序调整器件位置与方向，减少交叉和绕线。
- **全面优化复杂走线。** 合并同网分支、规划公共干线、调整反馈路径，为引脚留出外引空间，并支持多条关联线路联合重布。
- **新增自适应规划。** 按电路规模和复杂度分配搜索时间，自动比较候选方案，连续多轮没有改善时提前结束。
- **增强图面质量评估。** 支持锁定器件、预览局部调整，对比优化前后的交叉、折弯和间距。
- **新增一体化电路构建。** 从元件清单和网络连接生成原理图，自动分配开关快捷键，完成布局布线并核对连接。
- **增强数字电路验证。** 逐拍验证时可临时探测内部引脚，记录状态变化，定位首次不符合预期的节拍。
- **增强模拟电路测量。** 根据预估周期配置瞬态分析，通过引脚定位电压节点，从波形测量周期、频率和占空比。
- **完善工程恢复机制。** 新增阶段快照，支持从同一源文件恢复符合条件的布局方案，改进仿真异常处理与进程隔离。
- **简化 AI 助手操作。** 精简工具说明和默认返回内容，由规划器推荐方案并提示下一步操作。
- **扩充自动化测试。** 新增全局布局布线专项测试、规划性能基准测试和工作流回归测试。

## 兼容性与限制

- 实机支持 64 位 Windows 上的 32 位 NI Multisim `14.3.3.0`，其中 `multisim.exe` 的文件版本为 `14.3.1500.0`。安装器检查文件版本，Native 运行前校验关键模块的指纹。补丁和发行版的验证范围见[兼容性矩阵](QUICKSTART.md#multisim-143-compatibility)。
- 自动拨开关支持 `INTERACTIVE_DIGITAL_CONSTANT`，读灯支持红、绿、蓝、橙四种原生逻辑探针。时序电路可用 `native_verify_sequence` 逐拍比较。参见[实验工具与验证边界](QUICKSTART.md#实验工具与验证边界)。
- 布线规划会比较有限的候选方案。建议在工程副本上审阅结果，检查复杂反馈、电源和人工布线区域。
- COM 数值分析通过 Windows 自动化接口执行。保存用例的逻辑判定适用于输入保持固定的组合电路。Native 和 COM 各自在独立进程中运行，通过一个 stdio MCP 入口接入。

## 源码安装与文档

也可从源码在 PowerShell 中运行 `./install.ps1`，再将生成的 stdio 配置添加到 MCP 客户端。[QUICKSTART.md](QUICKSTART.md#简体中文)包含安装条件、诊断和验证步骤。[AGENTS.md](AGENTS.md)说明如何检查电路和保护原工程。

DeepSeek Harness 可通过仓库内的适配插件连接本机网关。安装和设置见 [Harness 适配插件](integrations/deepseek-harness/README.md)。

## 致谢

本项目参考并集成了两个开源项目。感谢 [Multisim Native MCP v0.5.2](https://github.com/y-wi/multisim-native-mcp/tree/v0.5.2) 提供原生工程编辑与仿真能力，感谢 [Multisim MCP v1.3.1](https://github.com/yxy050208/multisim-mcp/tree/v1.3.1) 提供基于 COM 的数值分析能力。

## 许可证

网关采用 [MIT 许可](LICENSE)。使用时需要自行安装并激活 Multisim。Frida、非公开接口和上游依赖见[第三方声明](THIRD_PARTY_NOTICES.md)。
