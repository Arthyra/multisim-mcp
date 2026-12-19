# 快速开始 · Quick start

[简体中文](#简体中文) · [English](#english) · [共用命令与参数示例 / Shared examples](#shared-examples)

## 简体中文

### 安装要求

- 64 位 Windows 上已安装并激活 32 位 NI Multisim。实机支持产品版本 `14.3.3.0`（Patch 3），可执行文件版本 `14.3.1500.0`，并且需要通过模块指纹校验。其他构建见[兼容性矩阵](#multisim-143-compatibility)。
- 网关需要 64 位 Python 3.11 或以上，实测使用 3.13。两个后端需要 32 位 CPython 3.12。[Python 下载](https://www.python.org/downloads/windows/)
- 安装时联网下载 [Native 0.5.2](https://github.com/y-wi/multisim-native-mcp/releases/tag/v0.5.2)、[COM 1.3.1](https://pypi.org/project/multisim-mcp/1.3.1/)和锁定的依赖。

### 安装并连接

推荐通过 npm 安装（需要 Node.js 20+）：运行 `npx -y multisim-mcp install` 和 `npx -y multisim-mcp --doctor`，然后使用 [README 中的 MCP 配置](README.md#安装)。默认安装位置为 `%LOCALAPPDATA%\multisim-mcp`，可通过环境变量 `MULTISIM_MCP_INSTALL_DIR` 指定或复用其他目录。更新运行 `npx -y multisim-mcp@latest update`，自定义解释器和 Multisim 路径可沿用下述安装器选项。

在仓库目录打开 PowerShell，执行[安装命令](#install-and-diagnose)。安装器默认使用 `python`，也会尝试从 `py` 找到 64 位 Python 3.13。它用 `py -3.12-32` 查找 32 位解释器。可用 `-Python64` 和 `-Python32` 指定相应的 `python.exe`，用 `-MultisimPath` 指定含有 `multisim.exe` 的目录。

默认在 `.install` 下建立三个隔离环境。把生成的 `multisim.client.toml` 配置段复制到 MCP 客户端。其他 stdio 客户端也可使用其中的命令和参数。可用 `-InstallDir` 改安装位置。重跑会复用位数和版本符合要求的环境，更新锁定依赖与网关，保留已存在的 `multisim.local.toml`。

### 安装诊断

执行[诊断命令](#install-and-diagnose)，获得可分享的 JSON 报告。Native 的 `basic_ok` 表示基础运行环境通过检查，`f5_logic_compatible` 表示 F5 开关和指示器扩展通过检查，COM 的 `runtime.ok` 表示工作进程和注册状态通过检查。顶层 `ok` 表示完整安装通过，包括 COM 同步采样接口。失败项有相应的原因或检查字段。诊断无需打开工程，也不会实际运行仿真。

客户端里的 `gateway_status` 用 `available` 表示后端会话仍连接，用 `reachable` 表示在 0.5 秒内收到 MCP ping 回复。后端忙时可能仍连接但未及时应答。当前会话保留启动时发现的工具列表，断线后调用该后端的工具会返回 `backend_unavailable`。修复后重启网关即可重新发现工具。

### 第一个电路

1. 用 `native_create_circuit` 创建空白工程。编辑现有工程时，先用 `native_open_copy` 创建源文件的工作副本。两种工具省略 `output_path` 时都在系统临时目录创建工程。要把这份副本交给 COM，请关闭后通过 `native_open_circuit` 重新打开副本。
2. 用 `native_search_library` 按型号搜索元件。以 `74LS153N` 为例，可选 `TTL / 74LS` 条目。将库条目的型号、组和系列传给 `native_place_component`，再按实际引脚名接线。
3. 用 `native_get_circuit_state` 核对引脚和隐藏供电，用 `native_check_netlist` 检查电气连接。用 `native_check_layout` 检查图面，再保存工程。需要交付图面时，用 `native_export_image` 导出。
4. 数字逻辑先做[交互仿真](#验证-f5-数字逻辑)。数值分析先停止交互仿真，再用 `native_run_analysis` 跑工作点或瞬态，或用 `native_run_ac_sweep` 做交流扫频。将返回的 `raw_path` 交给 `native_read_waveform` 读取采样点。

### 工作副本与交付

每项任务只建一个临时工作副本。摆位和走线方案在内存中比较，确需导出的检查图放在同一临时目录。每种要求交付的电路只保留一个主工程文件，后续修订沿用该文件名。交付目录只放成品和用户需要的报告、图片或测试结果。用 `native_save_copy` 把成品保存到指定位置。直接编辑模式另存成品后，网关会移除原先由它创建的临时文件。如果成品保存后仍在编辑副本模式，以 `save_changes: false` 和 `discard_copy_path` 关闭，网关会清理它自己创建的工作文件。客户端明确指定的路径由客户端管理。回复中列出成品的准确路径。

### 原理图排版与布线

整图规划会尝试合并公共干线上的相邻分支、调整反馈线的分支位置，并为并接引脚保留外引空间。若预览返回 `plan_scope=reopen_same_source`，断线后可在空会话向 `native_apply_layout_plan` 同时传回原 `plan_id` 和 `recover_source_path`。工具会重开原件的临时副本，重新规划，只有源文件、图面和操作摘要一致时才应用。若返回 `preview_changed`，需重新查看方案。恢复范围限于未应用的默认整图方案，不包含断线前未保存的手工修改。结束时按新返回的 `temporary_working_copy` 清理副本。

已有图先用 `native_export_image` 查看整图，省略 `output_path` 即可。需要先看效果时传 `preview_image=true`，红色标出变化的走线，方框代表示意器件，电源干线专项编辑需应用后看原生图。优先调用 `native_plan_sheet_layout({})`，按复杂度自动分配时间，在同一次预览中按需完成引脚外引、全局布局和局部重布。只有个别绕行需要修正时再单独选线。只验证功能时可以跳过排版。

| 返回的 `next_action` | 下一步 |
| --- | --- |
| `review_plan` | 对照 `geometry` 中的原值和预计值，确认移动范围和接线。选用时在同一副本上把 `plan_id` 传给 `native_apply_layout_plan`。预览的 `after_apply` 说明应用后的预计步骤。 |
| `global_layout` | 预算不足以完成外引后的全局规划，或局部选线超出范围。按 `next_tool` 和 `next_arguments` 再预览全图，保留原来的锁定范围。 |
| `review_image` | 停止自动搜索。用 `native_check_layout(review_image=true)` 看原生图。已有图片时直接复核，注意引脚、反馈和接点。 |
| `inspect_issues` | 定位已有冲突或 `delivery.blockers`，优先处理遮挡和异网重叠。引脚进线方向异常时，`pin_approach_hints` 列出前五处导线、引脚及朝外方向。 |
| `revise_wiring` | 没有可安全应用的接线方案。查看 `rejections` 或 `tradeoffs`，修正接线、分组或可用空间。 |
| `plan_wiring` / `verify_nets` | 前者只应用了摆位，接线需另行规划。后者需对照预期核对引脚网络和隐藏电源。 |

规划只做预览。优先在同一个 MCP 会话、同一副本上应用 `plan_id`。若会话断开且返回了 `plan_scope=reopen_same_source`，可用 `native_open_copy` 重新打开完全相同的源文件，再提交原 `plan_id`。工具重新规划，来源、图面及操作均匹配才会应用。若返回 `applied=false` 和 `recovery=preview_changed`，请审阅新预览。其他计划只在原会话有效。未保存的编辑不会随计划恢复。

默认 `status` 为 `planned`、`unchanged` 或 `no_safe_plan`。相邻同网引脚可先用 `expand_pin_banks` 外引两个网格，再用原生接点汇接。评分同时考虑交叉、间距、折弯和引脚可读性。新增网络会增加预计线长。几何检查不能代替电气验证。探针及电源类符号的引脚已伸出至少一格时，可在端点垂直接入；芯片引脚仍需朝外引出，反向穿入元件的走线始终需要检查。

用 `fixed_refs` 锁定器件，`blocks` 指定分组，`canvas` 扩大画布，`supply_load_pins` 指定已有同网主线上的负载。用 `include_details=true` 查看候选和路径。`budget_ms` 为 25～30000 毫秒的软限制，`search` 只记录规划时间。达到预算无需重复相同搜索。旧调用中的 `fast`、`balanced`、`quality` 统一使用自适应算法和精简返回。局部修线会检查整图，避免为修正进线方向引入多余折弯。

刚放完元件时，可以用 `planned_nets` 先预览摆位和进线通道，例如 `{"addr0":[["K1","OUT"],["U1","A"]]}`。每个网络先写驱动引脚，再写负载引脚。工具比较引脚对齐、相邻开关错列与共用进线区域，返回预计的 `planned_routes`。设置 `wire_planned_nets: true` 后，应用 `plan_id` 会一起完成摆位和原生接线，并在分叉处创建接点。默认只应用摆位和已有导线的调整。候选方案在内存中比较，复用一个工作副本，确认后再保存成品。要丢弃并关闭临时副本，调用 `native_close_copy` 并传入 `save_changes: false` 和副本的绝对路径 `discard_copy_path`，再清理或复用该路径。计划中每个引脚只能属于一个网络，并且在当前图面上是空闲的。

用 `blocks` 将需要协调摆位的器件列入候选。推荐方案须通过元件、标注及异网重叠检查，并避免增加长距离贴线。如果找不到合格方案，`tradeoffs` 会列出最接近的候选及需要处理的问题。可据此改变分组、锁定位置或扩大画布再试。

如果是两根线反复交叉（`repeated_wire_crossing`），用返回的 `wire_ids` 调用 `native_plan_local_routing`，设置 `include_neighbors: true` 可将竞争通道的邻线纳入比较。如果是多线在同一区域扎堆交叉（`crowded_crossing_region`），将该区域至多 16 根线的 `wire_ids` 传入 `native_plan_local_placement`。工具会从线端推断可移动的器件和接点，并和只改线的方案比较。用 `fixed_refs` 锁定要保留位置的器件。

<details>
<summary>局部摆位、接线与图面检查工具</summary>

摆件时先对齐常用连线的端子，再走直线或短折线。用 `native_simplify_branches` 预览可合并的共用主线，用 `native_simplify_wiring` 预览可减少的拐弯。两者均可用 `apply: true` 应用。`placement_refs` 可让后者估算选定元件的端子对齐收益。用 `native_upright_labels` 修正已有的镜像标签。

对绕行较远的线，指定 `wire_ids` 和 `include_obstacle_routes: true` 可在整理时比较上游避障候选。也可用 `native_plan_wire_route` 单独预览。遇到因摆位造成的绕线，先按引脚位置调整相关元件，再按新端子位置重走受影响的线。`native_check_layout` 的 `label_move_hints` 提供邻近空位建议，用 `native_move_component_label` 应用选中的建议。

走线整理依次比较异网重叠、点状交会、拐弯和线长。用 `native_plan_component_group` 预览选定元件的等距行列。应用元件移动并整理受影响的线后，再调用一次预览统一的位号和参数标注位置。

`native_check_layout` 会报告贴着符号外框、穿过其他引脚引线或间隙不足的导线，类型为 `wire_symbol_clearance`。`native_simplify_wiring` 优先避让这些区域，允许正常向外接出的引脚引线。

如果反馈、供电或时钟线互相占用通道，可用 `native_plan_local_routing` 一起比较。传入 `wire_ids` 或 `component_refs` 选择 1 到 16 根线。工具保留接点和引脚，比较局部走线方案，`apply: true` 应用排名第一的方案并核对端子归属。

如果固定引脚后仍有绕线，用 `native_plan_local_placement` 同时比较摆位和走线。传入 `movable_refs`，可加 `movable_junction_ids` 指定允许移动的接点。结果中的 `fixed` 是固定摆位时的最佳走线，`candidates` 给出可移动方案的局部和整页指标。

用 `native_preview_ordered_wiring` 批量规划相向引脚，例如 `pairs: [[['K1','2'],['U1','1D']],[['K2','2'],['U1','2D']]]`。`reserved_columns` 为其他用途预留转弯列，`supply_load_pins` 可同时把负载挂到已有供电主线。两种预览都返回 `plan_id`，用 `native_apply_layout_plan` 一次应用。在同一原理图上应用，工具会核对端子归属和图面，检查失败时撤销。可传入绝对 `image_prefix` 与可选 `region` 导出同尺度前后图。

同一供电支路的接点和导线都需要重新摆放时，用 `native_plan_parallel_trunk`。传入 `load_pins`，例如 `{"R1": "1", "R2": "1"}`。工具从原生连接识别同网、单入口的分支。设置 `reuse_existing: true` 可搜索已存在的同网主线，把负载直接挂到主线上。用 `apply: true` 应用，工具会核对原生端子归属。

用 `native_compare_placements` 比较相互连接元件的几套摆位。`candidates` 可以传入 `{"靠近": {"U4": [0, -81]}, "分开": {"U4": [18, 0]}}`，也可以把当前接点 ID 和偏移量加入方案。工具只读，会比较引脚进线方向、元件间距和走线，并报告无法重走的导线。选定方案后，在 `native_edit_batch` 中用 `move_component_preserving_wiring` 和 `move_junction` 移动，再按实际端点位置应用 `route_wire`。

如果两排相对的引脚之间有多路并行分支，可以只传 `component_refs`，让 MCP 自动提出摆位。选择两级芯片、支路元件及希望随动的串联元件。`detected_lanes` 列出分支，`module_delta` 报告交会和拐弯等指标的变化，`label_moves` 提供建议标注位置。应用后可用相同的 `region` 和 `dpi` 导出前后图。

</details>

### 验证 F5 数字逻辑

用 `native_verify_f5_cases` 逐组核对实际灯态，见 [F5 参数示例](#f5-input)。所有行应使用同一组开关与指示灯名称。工具在每次拨动后等待指定的仿真时间，再读取一次灯态。这个时间条件不判断输出是否稳定。超时会停止后续用例，灯态不确定会单独标为 `indeterminate`。

支持 Multisim 自带的 `INTERACTIVE_DIGITAL_CONSTANT` 与红、绿、蓝、橙四种 `PROBE_DIG` 探针。工具在结束时恢复开关，只停止它自己启动的仿真。原本暂停的仿真需先手动恢复或停止。单独操作时可用 `native_control_interactive`、`native_set_logic_input` 与 `native_read_logic_indicators`。这些工具直接调用 Multisim 的交互事件，无需操作桌面鼠标或键盘。

<details>
<summary>手动安装、工程交接与回归测试</summary>

#### 手动安装

为三个 Python 环境分别安装 [requirements](requirements/) 中对应的锁定文件，再安装网关包，见[手动安装命令](#manual-install)。复制 [multisim.example.toml](multisim.example.toml) 为 `multisim.local.toml`，填写解释器绝对路径。自定义 Multisim 目录填写 `[native.env]` 中的 `MULTISIM_NATIVE_INSTALL`，客户端使用 `multisim-unified-mcp --config` 指向这份配置。

#### 将工程交给 COM

需要 COM 专有能力、跨后端复核或明确指定 COM 时，把当前正在编辑、允许覆盖保存的 `.ms14` 绝对路径传给 `handoff_to_com`。网关核对文件，依次停止交互仿真、保存、释放 Native、连接 COM 并打开同一文件。成功结果包含 `saved_path` 和 `opened_path`。失败时查看 `stage`、各步骤的确认字段和 `recovery`。取消或超时后，当前步骤可能已经执行，请核实文件和当前会话再重试。继续原生编辑前断开 COM。

用 `com_enum_outputs` 查询电压信号，再按需用 `com_run_transient` 等工具。可选 XML 编解码见 [COM 上游安装说明](https://github.com/yxy050208/multisim-mcp/blob/v1.3.1/mcp_server/README.md#install)。

#### 批量验证已保存的逻辑用例

用 `com_verify_logic_cases` 验证已经设好恒定输入的 `.ms14`，见 [COM 参数示例](#com-input)。一个用例的所有输出来自同一次瞬态仿真，使用同一采样时刻的末点。默认 TTL 阈值为 ≤0.8 V 低电平、≥2.0 V 高电平，中间电压不通过。按传播时间设置 `duration_s`。此工具用于组合逻辑，不能代替时序验证。自定义 COM 启动命令若缺少同步多通道接口，仍可验证单输出。

#### 连接现有原理图窗口

有多个编辑器时用 `native_attach` 指定进程 ID 和工程索引。用 `native_list_projects` 查看项目。编辑器发现会跳过 `/SimServer` 进程。

#### 回归测试

[CI](.github/workflows/ci.yml) 运行无需 Multisim 的单元和 MCP 协议测试。实机回归需要授权的 Multisim 和自己的工程夹具，脚本只操作临时副本。关闭其他 Multisim 原理图窗口后，参照[测试命令与夹具](#tests)运行。

</details>

## English

### Requirements

- 64-bit Windows with an activated 32-bit NI Multisim installation. The tested product version is `14.3.3.0` (Patch 3), with executable file version `14.3.1500.0` and matching module fingerprints. See the [compatibility matrix](#multisim-143-compatibility) for other builds.
- 64-bit Python 3.11 or later for the gateway (tested on 3.13) and 32-bit CPython 3.12 for both backends. [Python downloads](https://www.python.org/downloads/windows/)
- Internet access to install the pinned [Native 0.5.2](https://github.com/y-wi/multisim-native-mcp/releases/tag/v0.5.2), [COM 1.3.1](https://pypi.org/project/multisim-mcp/1.3.1/), and runtime dependencies.

### Install and connect

To install through npm (Node.js 20+ required), run `npx -y multisim-mcp install` and `npx -y multisim-mcp --doctor`, then use the [MCP configuration in the README](README.en.md#installation). The default installation directory is `%LOCALAPPDATA%\multisim-mcp`; set `MULTISIM_MCP_INSTALL_DIR` to choose or reuse another directory. Upgrade with `npx -y multisim-mcp@latest update`. The installer options below also apply to custom interpreters and Multisim paths.

Open PowerShell in the repository and run the [install command](#install-and-diagnose). The installer tries `python` and can fall back to the launcher for 64-bit Python 3.13. It uses `py -3.12-32` to find 32-bit Python. Supply explicit executables using `-Python64` and `-Python32`. Use `-MultisimPath` for a custom directory containing `multisim.exe`.

The installer creates three isolated environments under `.install` by default. Copy the generated `multisim.client.toml` fragment into your MCP client or use its command and arguments in another stdio client. Use `-InstallDir` to change the location. Rerunning reuses environments with a valid Python architecture and version, updates pinned dependencies and the gateway, and preserves existing `multisim.local.toml`.

### Installation diagnosis

Run the [diagnostic command](#install-and-diagnose) for a shareable JSON report. Native's `basic_ok` reports base runtime compatibility and `f5_logic_compatible` covers the F5 switch and indicator extension. COM's `runtime.ok` covers worker compatibility and registration. Top-level `ok` covers the full installation, including synchronized COM sampling. Check the corresponding reason or check field on failure. Diagnostics do not open a circuit or run a simulation.

In `gateway_status`, `available` means the backend session is still connected. `reachable` means it answered an MCP ping within 0.5 seconds. A busy backend can remain connected and miss that deadline. The session keeps the tool list discovered at startup. Calls to a disconnected backend return `backend_unavailable`. Restart the gateway after fixing the backend to discover its tools again.

### First circuit

1. Use `native_create_circuit` for a blank project. Before editing an existing project, use `native_open_copy`. Both tools create a project in the system temp directory when `output_path` is omitted. To hand that copy to COM, close it and reopen the copy with `native_open_circuit` first.
2. Find exact parts with `native_search_library`. For example, `74LS153N` has a `TTL / 74LS` entry. Pass the name, group, and family to `native_place_component`, then wire the actual pins.
3. Inspect pins and hidden supplies with `native_get_circuit_state`. Use `native_check_netlist` to verify connectivity and `native_check_layout` to inspect the drawing before saving. Use `native_export_image` if a schematic image is part of the deliverable.
4. Check digital logic using [interactive simulation](#verify-live-f5-logic). For numerical analysis, stop interactive simulation, then use `native_run_analysis` for operating point or transient analysis, or `native_run_ac_sweep` for AC. Pass the returned `raw_path` to `native_read_waveform` to read samples.

### Working copies and deliverables

Use one temporary working copy per task. Compare placement and routing in memory and keep any inspection images in the same temporary directory. Deliver one main project per requested circuit or method and keep its filename on later revisions. Use the delivery directory for final projects and requested reports, images, or test results. Use `native_save_copy` to save the final project to its delivery path. In direct mode, saving to the delivery path removes the gateway-created temporary source. In comparison-copy mode, close the scratch tab with `save_changes: false` and `discard_copy_path` so the gateway can remove its own temporary working file. The client manages any paths it explicitly chose. Give the exact paths of the final files.

### Schematic layout and routing

Call `native_export_image` without `output_path` to view the complete schematic before choosing what to move or reroute. Identify detours, crowded junctions, and leads that a part move could straighten. Review the complete drawing again after editing and use `region` for details. The preview returns an MCP image and removes the temporary render. Supply `output_path` when you need an exported image file. If the client does not pass images to the model, use its image viewer to open the exported PNG or report that visual review is pending. Use netlist and layout checks to verify connectivity and locate problems.

To lay out an entire schematic, call `native_plan_sheet_layout` on a working copy. Use `blocks` to name functional groups of part references, for example `{"inputs":["K1","K2"],"logic":["U1"],"outputs":["Y1","Y2"]}`. The tool compares block moves, terminal alignment, and rerouting in place. Use `fixed_refs` to lock parts and `canvas: [width, height]` to enlarge the sheet. With `supply_load_pins`, the tool also tries to connect the selected loads to an existing rail on their net and reports that branch's changes separately. Apply the recommended `plan_id` with `native_apply_layout_plan` and export matched before/after images if needed. If no candidate improves the current layout, use the candidate metrics and conflicts to revise the block grouping.

You can omit `blocks` to infer groups from native connectivity and aligned component rows or columns. The preview reports those groups so you can override them. `native_plan_sheet_layout` tries alternative routes jointly for wires competing in the same area. It also tries narrowing corridors free of parts, labels, and turns while preserving the order of the wires through them.

After placing parts, pass `planned_nets`, for example `{"addr0":[["K1","OUT"],["U1","A"]]}`, to preview placement and routing before wiring. List the driving pin first, followed by the load pins. The planner compares pin alignment, staggered switch positions, and shared routing space. With `wire_planned_nets: true`, applying the reviewed `plan_id` places and wires the sheet in one native edit with junctions at shared branches. By default, the plan only applies placement and changes to existing wires. Compare candidates in memory and reuse one working copy until you save the final design. To discard the scratch tab, call `native_close_copy` with `save_changes: false` and its absolute `discard_copy_path` before removing or reusing the file. Each planned pin must be free and belong to a single planned net.

Use `blocks` to include parts that need coordinated placement. Recommended candidates must clear symbols and labels, keep separate nets from overlapping, and avoid increasing long stretches of crowded parallel lines. If none qualifies, `tradeoffs` reports the closest candidates and the issues to resolve. Adjust the blocks, fixed positions, or canvas and preview again.

For `repeated_wire_crossing`, pass its `wire_ids` to `native_plan_local_routing` with `include_neighbors: true` to compare competing tracks. For `crowded_crossing_region`, pass up to 16 of the region’s `wire_ids` to `native_plan_local_placement` to infer movable parts and junctions and compare their routes with fixed placement. Use `fixed_refs` to lock parts.

<details>
<summary>Local placement, wiring, and inspection tools</summary>

Align frequently connected pins before routing. Preview shared trunks with `native_simplify_branches` and bend reductions with `native_simplify_wiring`. Set `apply: true` to apply either set of changes. The `placement_refs` option estimates alignment benefits for selected parts. Use `native_upright_labels` to repair existing mirrored labels.

For long detours, pass `wire_ids` and `include_obstacle_routes: true` to compare upstream obstacle-routing candidates. Use `native_plan_wire_route` for a standalone preview. When placement creates a detour, move the relevant components first, then reroute from the updated pin coordinates. `native_check_layout` returns nearby clear label positions in `label_move_hints`. Apply selected suggestions with `native_move_component_label`.

Route cleanup prioritizes overlap between distinct nets, point contacts, bends and length, in that order. Use `native_plan_component_group` to preview an evenly spaced row or column. Apply the part moves and tidy the affected wires, then call the tool again for consistent reference and value label positions.

`native_check_layout` reports routes that touch a symbol outline, cross another pin lead or leave too little clearance as `wire_symbol_clearance`. `native_simplify_wiring` avoids these areas and allows a normal outward lead at the connected pin.

Use `native_plan_local_routing` when wires compete for the same space. Select 1 to 16 wires with `wire_ids` or `component_refs`. The tool keeps pins and junctions fixed and prefers more space between long parallel tracks. Use `apply: true` to apply the top result and check terminal groups. `native_check_layout` also suggests alignment moves for single-pin switches and indicators. Use `native_plan_local_placement` to preview the move and the resulting routes together.

Use `native_plan_local_placement` to compare placement and routing together when fixed pins force detours. Pass `movable_refs` and optionally `movable_junction_ids`. The result compares the best fixed routing with movable candidates and reports both local and whole-sheet metrics.

Use `native_preview_ordered_wiring` for facing pin pairs, for example `pairs: [[['K1','2'],['U1','1D']],[['K2','2'],['U1','2D']]]`. Reserve turning columns with `reserved_columns`. Use `supply_load_pins` to attach loads to an existing supply trunk in the same plan. Both previews return a `plan_id` for `native_apply_layout_plan`, which verifies terminal groups and layout in the same document and undoes failed edits. An absolute `image_prefix` and optional `region` create same-scale before/after images.

Use `native_plan_parallel_trunk` when the junctions and wires of a parallel supply branch need to move together. Pass `load_pins`, for example `{"R1": "1", "R2": "1"}`. The tool follows native connectivity to find a same-net, single-feed branch. Set `reuse_existing: true` to look for an existing trunk and attach the loads directly to it. Use `apply: true` to apply the plan and verify native terminal groups.

Use `native_compare_placements` to compare layouts of connected parts. Pass `candidates` such as `{"closer": {"U4": [0, -81]}, "spread": {"U4": [18, 0]}}`. Include current junction IDs to move them with the parts. The read-only tool compares pin approach, symbol clearance and routes, and reports unroutable wires. In `native_edit_batch`, use `move_component_preserving_wiring` and `move_junction` for the chosen moves. Check actual endpoints before applying `route_wire`.

For repeated branches between two facing rows of pins, pass `component_refs` alone to generate placements. Select both stages, the tap components and any series components that should move with them. `detected_lanes` lists the branches, `module_delta` compares crossings and bends, and `label_moves` suggests label positions. Export before and after images with the same `region` and `dpi`.

</details>

### Verify live F5 logic

Provide one input combination and expected indicator states per row to `native_verify_f5_cases`. See [F5 input](#f5-input). Use the same switch and indicator names throughout. The tool waits a specified simulated interval after switching inputs and takes one sample. That interval does not establish that the circuit is stable. A timeout stops the remaining cases. Uncertain indicator readings are marked `indeterminate`.

The supported parts are Multisim's built-in `INTERACTIVE_DIGITAL_CONSTANT` and red, green, blue or orange digital probes. The tool restores the switches and stops a run it started. Resume or stop an already-paused run first. For individual operations, use `native_control_interactive`, `native_set_logic_input`, and `native_read_logic_indicators`. These call Multisim's native events without moving the desktop pointer or typing keys.

<details>
<summary>Manual setup, circuit handoff, and regression tests</summary>

#### Manual installation

Install the matching [requirements](requirements/) lock in each Python environment, then install the gateway package. See the [manual commands](#manual-install). Copy [multisim.example.toml](multisim.example.toml) to `multisim.local.toml`, fill in absolute interpreter paths, and use `MULTISIM_NATIVE_INSTALL` under `[native.env]` for a custom Multisim directory. Point the client to the config with `multisim-unified-mcp --config`.

#### Hand a native document to COM

Use COM for a capability that needs it, a cross-check, or an explicit request. Pass the absolute path of the active `.ms14` that may be saved in place to `handoff_to_com`. The gateway checks the path, stops interactive simulation, saves, releases Native, connects COM, and opens the same file. On success it reports `saved_path` and `opened_path`. On failure, check `stage`, the confirmation fields, and `recovery`. A cancelled or timed-out step may have taken effect. Inspect the document and session before retrying. Disconnect COM before editing again.

Find voltage outputs with `com_enum_outputs` and use tools such as `com_run_transient` to measure them. See the [COM upstream install guidance](https://github.com/yxy050208/multisim-mcp/blob/v1.3.1/mcp_server/README.md#install) for optional XML conversion.

#### Verify saved logic cases

Call `com_verify_logic_cases` with saved `.ms14` cases whose inputs are held constant. See [COM input](#com-input). Each case uses a single transient run and compares the final sample at the same time across channels. Default TTL thresholds are ≤0.8 V for low and ≥2.0 V for high. In-between values fail. Set `duration_s` to cover propagation. Use this for combinational logic and validate timing separately. A custom COM server without synchronized multi-channel sampling can still verify one output per case.

#### Attach to the schematic editor

If several editors are open, use `native_attach` with the desired PID and document index. Inspect the project list with `native_list_projects`. Editor discovery skips `/SimServer` instances.

#### Regression test

[CI](.github/workflows/ci.yml) runs unit and MCP protocol tests without Multisim. The real regression uses temporary copies of user-supplied fixtures and requires an activated local installation. Close other Multisim editor windows and follow the [test commands and fixture guide](#tests).

</details>

## Multisim 14.3 compatibility

产品版本、安装包版本和可执行文件版本分别记录。通过安装器的文件版本检查后，仍需用 `--doctor` 核对运行时。COM 取决于 32 位 Automation API 的注册和授权。 / Product, package, and executable versions are tracked separately. Run `--doctor` after the installer version check. COM requires the 32-bit Automation API to be registered and available under your license.

| 环境 / Environment | 证据 / Evidence | 状态 / Status |
| --- | --- | --- |
| Patch 3，32 位 / x86，Education 安装包 / installer | 本项目实机验证，产品 / product `14.3.3.0`，NI 包 / package `14.3.3.49192`，`multisim.exe` 和 / and `MSInterface.dll` 文件 / file version `14.3.1500.0`。 | **已验证并支持 / Verified and supported**，Native、F5、COM、工程交接 / handoff |
| Patch 3，32 位 / x86，Professional | 外部项目实测 COM，报告相同的产品及文件版本。 / An independent project tested COM and reported the same product and file versions. | **仅有外部 COM 证据 / External COM evidence only**，本项目未验收 / unverified here。[External test report](https://github.com/egg-pikaq/multisim-agent#当前本机验证状态) |
| `14.3.0` | NI 核心包 / core package `14.3.0.49153-0+f1`，`multisim.exe` 文件版本 / file version `14.3.1482.0`。 | 安装器拒绝，Native 和 F5 指纹不匹配，COM 待实机验证。 / Rejected by the installer, Native and F5 fingerprints differ, COM untested here. |
| `14.3.1` | NI 核心包 / core package `14.3.1.49156-0+f4`，`multisim.exe` 文件版本 / file version `14.3.1480.0`。 | 安装器拒绝，Native 和 F5 指纹不匹配，COM 待实机验证。 / Rejected by the installer, Native and F5 fingerprints differ, COM untested here. |
| `14.3.2` | NI 核心包 / core package `14.3.2.49162-0+f10`，`multisim.exe` 文件版本 / file version `14.3.1482.0`。 | 安装器拒绝，Native 和 F5 指纹不匹配，COM 待实机验证。 / Rejected by the installer, Native and F5 fingerprints differ, COM untested here. |
| Native 模块或 F5 指纹不匹配 / Native or F5 fingerprint mismatch | Native 校验失败时拒绝启动或附加编辑器。基础指纹通过且仅 F5 指纹不匹配时，仍可使用基础 Native 功能。 / A base mismatch blocks Native launch and attachment. An F5-only mismatch blocks switch and indicator automation. | **对应功能不兼容 / Affected capability unsupported** |
| 64 位 Multisim 进程或只有 64 位 COM 注册 / 64-bit process or 64-bit-only COM registration | 当前 Native 配置针对 x86，COM 工作进程也是 32 位。 / The Native profile and COM worker target x86. | **不支持 / Unsupported** |

NI 的 Education 和 Professional 索引为四个版本分别列出相同的核心包 SHA-256。按 NI 索引验证并离线解包后，前三版与 Patch 3 的全部 15 项 Native 指纹及独立的 `interact.dll` 指纹均不匹配。四版 `MSInterface.dll` 中用于 COM 注册的资源逐字节相同，类型库的差异集中在 MIDL 编译信息。这为 COM 单独验证提供了依据。 / The NI Education and Professional feeds list the same core package checksum for each of the four versions. Offline extraction of checksum-verified packages showed that all 15 Native fingerprints and the separate `interact.dll` fingerprint differ from Patch 3 in the three earlier versions. The COM registration resource is identical across all four versions, and type library differences are confined to MIDL build metadata. This supports testing COM separately.

NI 资料 / NI sources · [Education package index](https://download.ni.com/support/nipkg/products/ni-c/ni-cds-educational/14.3/released/Packages) · [Professional package index](https://download.ni.com/support/nipkg/products/ni-c/ni-cds-professional/14.3/released/Packages) · [14.3 Readme](https://www.ni.com/pdf/manuals/circuit-design-suite-14.3.html) · [Patch 1](https://www.ni.com/en/support/documentation/supplemental/25/circuit-design-suite-14-3-patch-1-details.html) · [Patch 2](https://www.ni.com/en/support/documentation/supplemental/25/circuit-design-suite-14-3-patch-2-details.html) · [Patch 3](https://www.ni.com/en/support/documentation/supplemental/26/circuit-design-suite-14-3-patch-3-details.html) · [Automation API](https://www.ni.com/docs/en-US/bundle/multisim/page/topics/automation-api.html)

## Shared examples

### Install and diagnose

```powershell
.\install.ps1
.\.install\gateway\Scripts\multisim-unified-mcp.exe --config .install\multisim.local.toml --doctor
```

### Manual install

Run each command in its matching environment / 在对应环境运行。

```powershell
# 64-bit gateway
python -m pip install --no-deps --only-binary=:all: -r requirements/gateway.txt
python -m pip install --no-deps .
# 32-bit Native
python -m pip install --no-deps --only-binary=:all: -r requirements/native.txt
# 32-bit COM
python -m pip install --no-deps --only-binary=:all: -r requirements/com.txt
# All three / 三个环境均执行
python -m pip check
```

### F5 input

```json
{
  "settle_time_s": 0.001,
  "cases": [
    {"name": "000", "inputs": {"A": 0, "B": 0, "Cin": 0}, "expected": {"S": 0, "Cout": 0}},
    {"name": "001", "inputs": {"A": 0, "B": 0, "Cin": 1}, "expected": {"S": 1, "Cout": 0}}
  ]
}
```

### COM input

```json
{
  "cases": [
    {"name": "000", "path": "ABSOLUTE_PATH_TO_ADDER_000.ms14",
     "expected": {"V(OutProbe)": 0, "V(OutProbe1)": 0}},
    {"name": "111", "path": "ABSOLUTE_PATH_TO_ADDER_111.ms14",
     "expected": {"V(OutProbe)": 1, "V(OutProbe1)": 1}}
  ]
}
```

### Lab workflows

- For self-starting oscillators try `native_measure_oscillation(signal="U1.OUT", period_hint_s=0.001)`. The default UIC skips the DC operating point for this run only. Use an explicit RAW vector such as `V(5)` if the pin has no unambiguous connection to a two-terminal SPICE primitive. Check the returned cycle count and warnings.
- On a stopped managed copy, add `watch=["U2.QA","U1.S0"]` to `native_verify_sequence`. Each row's internal bits follow that order. Sampling can miss pulses. Refresh handles after restoration.

- On a blank managed sheet use `native_build_circuit` with parts and driver-first nets. Logical 74LS00N A/B/Y gates share physical packages. Stock digital switches get unique keys. Inspect `wired` and `stage_path` before continuing. Use `native_place_instrument` for XLV or XSC. On a fresh managed sheet the first save checks for layout improvements unless a plan was already applied. Set `auto_layout=false` to keep exact positions.
- In `native_edit_batch`, place a 74LS00N gate A, then use its actual `package_ref` and `gate_index` 2–4 for the other gates. Omit the new reference. Check `native_pin_table` before wiring.
- Preview `native_distribute_ground` for downward branches along a shared analog ground rail. Apply only after checking clearance. Named rails are preserved.
- With real-time pacing enabled and F5 stopped, use `native_compare_startup` for an active-low reset switch. Check missed samples before interpreting mismatches.
- Run `com_probe_sweep` in an idle COM session on a single sheet without probes. Select an interior wire point and provide cases such as `[{"R2":4700,"C1":1e-7},{"R2":10000,"C1":1e-7}]`. Allow several cycles after `start_s`. The probe is added to a disposable copy.
- For custom LVDChild Speaker panels, stop F5 after capture and click Play Sound manually. Waveform audio uses a separate buffer.

### Tests

```powershell
python -m unittest discover -s tests -v
.\.install\gateway\Scripts\python.exe tests\smoke_multisim.py --config .install\multisim.local.toml --adder $adderFile --cases-dir $caseDirectory
```

| Fixture / 夹具 | Requirements / 要求 |
| --- | --- |
| `--adder` | Full adder / 全加器 `.ms14` with switches / 开关 `A`, `B`, `Cin`; indicators / 指示灯 `S`, `Cout`; outputs / 电压输出 `V(OutProbe)`, `V(OutProbe1)`; free reference / 空闲位号 `U3`. |
| `--cases-dir` | Eight saved input combinations / 八种已保存的输入组合. Use / 文件名为 `E5_000.ms14`–`E5_111.ms14`, with the same voltage outputs / 电压输出名相同. |
| `--analog` (optional / 可选) | A wired analog `.ms14` with a source and ground for checking layout, netlist, image export, and numerical analysis. 用带电源和地的模拟电路检查布局、网表、导图及数值分析。 |

## 实验工具与验证边界

### 第一次布图

1. 用 `native_search_library` 查询器件。可用“逻辑开关”“双向移位寄存器”“与非门”等常用中文名称。库存器件和仪器面板分开核实。
2. `native_pin_table` 给出内部编号、图面标号、物理脚号和布局引用 `planning_ref`。同一标号有多个单元时，按单元核对。74LS00 的分组是配片建议，不会修改器件的真实封装。
3. 新图用 `native_plan_sheet_layout` 传入驱动端在首位的 `planned_nets`，并启用 `wire_planned_nets`。对至少四个可移动信号元件的未布线新图，增加紧凑和宽松的分列候选。局部改图用 `blocks` 限定范围，`fixed_refs` 锁定不动的元件。指定 `optimize_power=false` 固定自动识别的电源。共用电源网络不会自动拆开。
4. `native_check_layout.quality` 返回交叉、转角、总长、绕线、长供电线与越界信息。分数用于同一电路的方案比较。优先看阻断项、引脚网络和实际图面。没有更好的可行方案时可以保留原图。
5. 默认按现有范围向右、向下扩页。用 `native_auto_fit_page` 单独预览，留白以 96 单位每英寸计算。左上越界时先处理 `shift_required`。核对后用 `native_apply_layout_plan` 应用，保存前再次检查。
6. `native_select_project` 按绝对路径选择已打开的工程。切换后重新读取对象 ID。受管临时工程应先正常结束。可用 `native_session_changes` 查看相对上一版的变动。

### 四灯逐拍测试

使用 `native_verify_sequence`。下面的采样延时针对复位后第一拍在半秒内出现的示例。按实际时钟相位设置，避免采到翻转边沿。

```json
{
  "indicators": ["X1", "X2", "X3", "X4"],
  "expected": ["1000","1100","1110","1111","0111","0011","0001","0000","1111","0000"],
  "reset_ref": "U5",
  "step_s": 1,
  "first_sample_s": 0.75,
  "tolerance_s": 0.24,
  "cycles": 1
}
```

省略 `reset_ref` 可观察原有启动状态，不会强制开关为 1。复位与直接启动应分开测试。查看 `target_s`、`time_s`、`max_poll_gap_s` 和 `missed`。漏拍或未知状态无法通过验收。离散采样不能排除两次读取之间的毛刺。可用 `native_configure_interactive(real_time=true, persist=false)` 临时启用实时节奏。

### 555 测量、试听与排错

- `native_run_analysis` 生成瞬态 RAW 后先看实际向量名。用 `native_measure_signal` 指定 `raw_path`、`signal` 和启动结束后的 `start_s`。周期、高低电平时长以秒计，频率以 Hz 计，占空比为百分数。完整周期需要至少两个上升沿。
- `native_run_parameter_sweep` 的参数用 SI 单位。用 `native_get_parameters` 查值槽，先确认电阻和电容的实际编号与索引。扫描结束核实 `restored` 和每组状态。单组失败不能当作测量结果。
- `native_capture_digital_trace` 仅处理已记录的瞬态模拟向量，阈值交点由线性插值得出。纯数字灯态用 F5。
- `native_waveform_audio` 对录得的向量重采样，返回交流有效值和静音判断。可指定新 WAV 文件路径，只有明确要求试听时才设 `play=true`。波形试听不代表 XLV1 已播放。
- `native_speaker_panel` 只面向同一进程、单一工程中已打开的 Speaker-XLV 面板。先检查可用控件。自绘面板不一定暴露标准 Windows 按钮或输入框。核对设置后用 `native_capture_speaker` 等待指定仿真时长并停止，最后检查播放按钮。发出播放请求不能证明系统有音频输出。
- `native_diagnose_simulation` 汇总 F5、数值分析、隐藏电源和可能缺少直流通路的节点。电容及仪器提示依靠元件编号筛查，需用 `native_check_netlist` 核实。先查看 `native_simulation_settings` 再决定是否调整求解器。弹窗期间不要重复提交写操作。
- 对网关独占的隔离副本，数值分析进程退出时尝试重开分析前快照，失败会给出检查点路径。不会重放仿真。直接连接的用户工程不自动重启。可在停机后用 `native_recovery_checkpoint` 主动创建快照。

### 实验电路补充操作

- native_create_circuit 和 native_open_copy 默认同时打开符号与印迹管脚名称。传 show_pins=false 保留原设置。native_pin_display 可单独检查或设置当前图纸。
- 对自激振荡器，可用 `native_measure_oscillation(signal="U1.OUT", period_hint_s=0.001)`。周期估值单位是秒。默认仅本次使用初始条件启动，跳过直流工作点。取约 12 个估计周期，跳过最初 2 个估计周期后统计实际完整周期。引脚要能通过同网的二端元件定位到导出的 SPICE 节点，否则按返回的 RAW 向量名测量。注意核对供电极性和直流通路。
- 在停止的托管副本中，给 `native_verify_sequence` 添加 `watch=["U2.QA","U1.S0"]` 可同步观察内部引脚。每行的 `internal` 按此顺序排列。临时探针会改变负载，采样点间可能漏掉短脉冲。结束后自动恢复，需刷新句柄。原图验收应单独运行不带探针的测试。
- 新建托管空白图后，可将元件列表和网络表一起交给 `native_build_circuit`。例如 `parts=[{"ref":"A","name":"INTERACTIVE_DIGITAL_CONSTANT"},{"ref":"GM","name":"PROBE_DIG_GREEN"}]`，`nets={"signal":[["A","OUT"],["GM","1"]]}`。驱动端写在最前。工具为开关分配按键，按 A、B、Y 指定的 74LS00N 门自动合封。查看 `wired` 和阶段快照路径，若仅放置成功就从当前图继续接线。
- `native_place_instrument` 可在托管副本放置 XLV 扬声器、XSC 示波器。手动分批建图时，首次保存前默认尝试自动布局，已应用过布局的工程跳过。要保留位置用 `auto_layout=false`。用 `native_get_circuit_state` 查阅阶段快照，用 `native_open_copy` 从快照恢复。时序检查失败时，先核对漏采和首个错误节拍。
- native_edit_batch 放置 74LS00N 时先放 A 门，再给后续放置操作的 arguments 传 package_ref（如 U1）和 gate_index（2、3、4）。用 native_pin_table 对照各单元的物理脚号。
- native_distribute_ground 预览把单个模拟地共用干线上的向下支路改为就近接地。apply=true 执行并核对端点分组。保留直连支路。
- native_compare_startup 在停止的副本上比较高电平启动与低脉冲复位。先启用实时仿真，按实际节拍检查 missed。
- com_probe_sweep 在独立空闲 COM 会话中使用单页无探针工程，x、y 选导线内部。cases 使用 SI 单位。临时副本中限制自动瞬态步长并测量探针波形。高速信号可缩短 duration 并调小 max_step_s。Multisim 的 LVDChild 扬声器面板可识别，无法用标准按钮接口播放。
