# multisim-mcp

**简体中文** · [English](README.en.md)

**让 AI 在 Multisim 里把元件摆好、把线走清楚。** 从元件清单和网络表生成可编辑的 `.ms14`，也可以打开已有工程，锁定满意的部分，只整理拥挤的区域。

[Multisim Native MCP](https://github.com/y-wi/multisim-native-mcp/tree/v0.5.2) 提供原生元件放置、引脚接线和仿真，[Multisim MCP](https://github.com/yxy050208/multisim-mcp/tree/v1.3.1) 提供 COM 数值分析。本项目在此基础上重点解决**整张原理图的自动布局与布线**。助手给出哪些引脚应该相连、哪些器件不能移动，规划器负责比较摆位、选择走线通道、安排分支接点，并在应用后核对连接。

以四路彩灯为例，74LS194 的 A～D 接同一信号。沿管脚端点直接竖连最省线，却容易遮住脚号，让人误以为中间两脚悬空。规划器可以把每个引脚向外引出两格，再用一条干线汇接，让四条支线都看得见。

[快速开始](QUICKSTART.md#简体中文) · [v1.0.0 更新](#v100-更新) · [布局与布线示例](QUICKSTART.md#原理图排版与布线)

这是在本机运行的非官方 NI Multisim 集成。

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

### 整图规划如何处理走线

| 图面问题 | 规划器的处理方式 |
| --- | --- |
| 四盏灯的位置与芯片输出顺序相反，导线交叉 | 布线前比较引脚顺序和器件位置，尝试调换灯的位置。已锁定的器件保持原位。 |
| 时钟、复位等信号从同一点拉出多条长线 | 为多路负载寻找共用通道，合并同网相邻分支，用 Multisim 原生接点标出分叉。 |
| 反馈线绕过整组器件再折返 | 同时考虑门电路朝向、反馈路径和分支位置，比较移动一组器件与只改走线的效果。 |
| 并接引脚挤在芯片边缘，脚号难辨 | 为引脚保留朝外的短引线。评分同时考虑引脚可读性、交叉、间距与折弯，允许清楚的方案稍长一些。 |
| 修好一根线，旁边又多出折弯或重叠 | 将相交、重叠或长距离紧贴的邻线一起纳入局部重布，再检查整张图。 |

### 从建图到复核

- **一次提交元件和连接。** 在空白托管工程中，`native_build_circuit` 可将多个与非门分配到同一片 74LS00N，为开关分配不同快捷键，完成摆位、布线和接线核对。常规批量建图首次保存时也会尝试优化布局。要保留手工摆位，可设 `auto_layout=false`。
- **自动控制规划时间。** `native_plan_sheet_layout` 根据电路复杂度分配搜索时间，连续多次没有改善就提前结束。默认返回推荐方案、调整前后的图面指标和下一步操作。用 `include_details=true` 查看候选路径。
- **先预览，再应用。** 用 `fixed_refs` 锁定器件，`preview_image=true` 标出拟调整的走线。应用方案后核对引脚所属网络，再用 `native_check_layout(review_image=true)` 查看原生图、碰撞和进线方向。只验证功能时可以跳过排版。
- **断线后继续。** 标记为 `reopen_same_source` 的未应用整图方案可以从同一源文件重新规划。只有源文件、图面和操作摘要都匹配才会应用。未保存的手工编辑无法通过方案恢复。详见[原理图排版与布线](QUICKSTART.md#原理图排版与布线)。

### 实验验证与故障定位

- **彩灯在哪一拍出错？** `native_verify_sequence` 支持临时探测内部引脚，报告首次不符的节拍、采样间隔和采样捕获的状态变化。可同时观察计数器、移位控制和灯态。探测结束后恢复原图，需刷新元件句柄。
- **555 的实际频率是多少？** `native_measure_oscillation` 根据预估周期安排瞬态分析，从仿真波形测量周期、频率和高电平占空比。可指定电压向量，或选择能由网表明确映射到节点的引脚。
- **仪器与恢复。** 支持放置 XLV 扬声器和 XSC 示波器。XLV 自绘面板仍需手动播放，放置成功只说明仪器已加入图纸。建图可保存阶段快照，数值分析异常退出后网关会尝试重开隔离副本。详见[实验操作](QUICKSTART.md#实验电路补充操作)。

## 原生编辑与仿真

- **编辑原理图。** 从 Multisim 主数据库查找并放置指定型号的器件，保存可编辑的 `.ms14`，用原生网表核对电气连接。
- **自动核对数字电路。** 运行 Multisim 的交互仿真（手动启动的快捷键是 F5），逐组拨动开关，在指定仿真时间后读取实际灯态并对照真值表，最后恢复开关原位。
- **测电压、看波形。** 优先用 Native 后端运行直流工作点、瞬态或交流分析并读取结果。需要 COM 专用能力、跨后端复核或明确要求用 COM 时，可以把当前工程保存后交给 COM，网关会核对两个后端操作的是同一份文件。

## 兼容性与限制

- 实机支持 64 位 Windows 上的 32 位 NI Multisim `14.3.3.0`，其中 `multisim.exe` 的文件版本为 `14.3.1500.0`。安装器检查文件版本，Native 运行前校验关键模块的指纹。补丁和发行版的验证范围见[兼容性矩阵](QUICKSTART.md#multisim-143-compatibility)。
- 自动拨开关支持 `INTERACTIVE_DIGITAL_CONSTANT`，读灯支持红、绿、蓝、橙四种原生逻辑探针。时序电路可用 `native_verify_sequence` 逐拍比较。参见[实验工具与验证边界](QUICKSTART.md#实验工具与验证边界)。
- 布线规划会比较有限的候选方案。建议在工程副本上审阅结果，检查复杂反馈、电源和人工布线区域。
- COM 数值分析通过 Windows 自动化接口执行。保存用例的逻辑判定适用于输入保持固定的组合电路。Native 和 COM 各自在独立进程中运行，通过一个 stdio MCP 入口接入。

## 源码安装与文档

也可从源码在 PowerShell 中运行 `./install.ps1`，再将生成的 stdio 配置添加到 MCP 客户端。[QUICKSTART.md](QUICKSTART.md#简体中文)包含安装条件、诊断和验证步骤。[AGENTS.md](AGENTS.md)说明如何检查电路和保护原工程。

DeepSeek Harness 可通过仓库内的适配插件连接本机网关。安装和设置见 [Harness 适配插件](integrations/deepseek-harness/README.md)。

## 许可证

网关采用 [MIT 许可](LICENSE)。使用时需要自行安装并激活 Multisim。Frida、非公开接口和上游依赖见[第三方声明](THIRD_PARTY_NOTICES.md)。
