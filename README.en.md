# multisim-mcp

[简体中文](README.md) · **English**

**Give an AI assistant the connections. Let the planner place the parts and route the wires in Multisim.** Create an editable `.ms14` from parts and nets, or open an existing design, lock the parts you want to keep in place and tidy a crowded area.

[Multisim Native MCP](https://github.com/y-wi/multisim-native-mcp/tree/v0.5.2) provides native placement, wiring and simulation. [Multisim MCP](https://github.com/yxy050208/multisim-mcp/tree/v1.3.1) provides COM numerical analysis. This project builds on both with **automatic placement and routing across the entire schematic**. The planner compares component positions, selects routes, places junctions and checks connectivity after the edit.

Consider a four-light sequencer with inputs A–D of a 74LS194 tied together. A vertical wire along the pin tips saves space but can obscure pin numbers and make the middle pins look disconnected. The planner can extend each pin by two grid steps before joining the four visible branches to a common trunk.

[Quick start](QUICKSTART.md#english) · [What's new in v1.0.0](#whats-new-in-v100) · [Layout and routing examples](QUICKSTART.md#schematic-layout-and-routing)

This is an unofficial integration that runs locally with NI Multisim.

## Installation

On Windows with activated Multisim 14.3 Patch 3, 64-bit Python 3.11+, 32-bit CPython 3.12, and Node.js 20+, run:

```powershell
npm install --global https://github.com/Arthyra/multisim-mcp/releases/download/v1.0.0/multisim-mcp-1.0.0.tgz
multisim-mcp.cmd install
multisim-mcp.cmd --doctor
```

Add this stdio configuration to your MCP client (Windows):

```json
{"mcpServers":{"multisim":{"command":"cmd.exe","args":["/d","/c","multisim-mcp.cmd"]}}}
```

The gateway defaults to `%LOCALAPPDATA%\multisim-mcp`. Install the new release archive, run `multisim-mcp.cmd update` and reconnect the client to upgrade. You can also use the generated `multisim.client.toml`. Pass `-Python64`, `-Python32`, or `-MultisimPath` for custom interpreter or Multisim paths. DeepSeek Harness users can also install [dsh-multisim-mcp](https://www.npmjs.com/package/dsh-multisim-mcp) and set `installDir` to the gateway directory.

## What's new in v1.0.0

### Whole-sheet placement and routing

| Problem | How the planner handles it |
| --- | --- |
| Four indicators sit in reverse pin order, crossing the output wires | Compare pin order and component positions before wiring. Try swapping indicators while keeping locked parts in place. |
| Clock and reset lines fan out into several long runs | Look for shared routes, combine adjacent branches on the same net and mark splits with native Multisim junctions. |
| A feedback wire loops around a group of gates | Compare gate orientations, return paths and branch points. Try moving a group together or rerouting the wires alone. |
| Tied inputs obscure pin numbers | Leave room for outward leads. A slightly longer route can win on readability, crossings, spacing and bends. |
| Fixing one wire creates a new overlap or detour | Reroute nearby wires that cross, overlap or run too close together, then check the entire sheet. |

### Building and reviewing a schematic

- **Submit parts and nets together.** On a blank managed sheet, `native_build_circuit` packs NAND gates into shared 74LS00N packages, assigns unique switch keys, places parts, routes wires and checks connectivity. Regular batch builds also try layout improvements on first save. Set `auto_layout=false` to preserve manual placement.
- **Let the planner manage search time.** `native_plan_sheet_layout` adjusts its budget to circuit complexity and stops early after repeated attempts yield no improvement. The default response shows the recommended plan, before-and-after metrics and the next action. Use `include_details=true` to inspect candidate routes.
- **Preview before applying.** Lock parts with `fixed_refs` and highlight proposed wiring changes with `preview_image=true`. After applying, check pin-to-net assignments and use `native_check_layout(review_image=true)` to inspect the native drawing, collisions and pin approach directions. Skip layout when checking function alone.
- **Resume after a disconnect.** Unapplied whole-sheet plans marked `reopen_same_source` can be recomputed from the same file. The source, drawing and operation summary must match before applying. This cannot recover unsaved manual edits. See [layout and routing](QUICKSTART.md#schematic-layout-and-routing).

### Simulation and troubleshooting

- **Which step failed?** Use `native_verify_sequence` to watch internal pins alongside the lights, identify the first mismatch and inspect sampling gaps and observed transitions. The gateway restores the drawing after temporary probing. Refresh component handles afterwards.
- **What frequency does the 555 produce?** `native_measure_oscillation` uses an estimated period to configure transient analysis, then measures period, frequency and high duty cycle from the simulated waveform. Specify a voltage vector or a pin with an unambiguous netlist mapping.
- **Instruments and recovery.** Place XLV speakers and XSC oscilloscopes. The custom XLV panel requires manual playback. Placement alone cannot confirm sound. Builds support stage snapshots, and the gateway attempts to reopen its isolated copy after a numerical analysis crash. See the [lab guide](QUICKSTART.md#lab-workflows).

## Native editing and simulation

- **Edit schematics.** Look up and place specific parts from the Multisim master database, save an editable `.ms14`, and verify electrical connectivity using the native netlist.
- **Check a digital truth table.** Run interactive simulation in Multisim (press F5 to start it manually), set each switch combination, and compare live indicators with expected values after a specified simulated interval. The tool then restores the original switches.
- **Measure voltages and read waveforms.** Use Native first for DC operating-point, transient, and AC analysis. Hand the saved circuit to COM for a COM-specific capability, a cross-check, or an explicit request. The gateway verifies that both backends use the same file.

## Compatibility and limits

- Real tests verified 32-bit NI Multisim `14.3.3.0` on 64-bit Windows, with `multisim.exe` file version `14.3.1500.0`. The installer checks the file version. Native verifies the fingerprints of key modules before use. See the [compatibility matrix](QUICKSTART.md#multisim-143-compatibility) for patch and edition coverage.
- Use `INTERACTIVE_DIGITAL_CONSTANT` with red, green, blue or orange digital probes. Use `native_verify_sequence` for timed F5 samples and `native_measure_signal` for complete cycles in transient data.
- The routing planner compares a finite set of candidates. Review the result on a working copy, paying particular attention to feedback loops, power rails, and manually routed areas.
- COM numerical analysis uses the Windows automation interface. Logic checks on saved COM cases are intended for combinational circuits with held inputs. Native and COM run in separate processes behind one stdio MCP connection.

## Source installation and documentation

You can also run `./install.ps1` from source in PowerShell, then add the generated stdio configuration to your MCP client. [QUICKSTART.md](QUICKSTART.md#english) covers requirements, diagnostics, and verification. [AGENTS.md](AGENTS.md) covers circuit checks and protecting the original design.

DeepSeek Harness can connect to the local gateway through the adapter in this repository. See the [Harness adapter setup](integrations/deepseek-harness/README.md#english).

## License

The gateway uses the [MIT license](LICENSE). Users install and activate their own copy of Multisim. See the [third-party notices](THIRD_PARTY_NOTICES.md) for Frida, non-public interfaces, and upstream dependencies.
