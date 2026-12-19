# multisim-mcp

[简体中文](README.md) · **English**

An unofficial local MCP integration for NI Multisim, focused on helping AI assistants produce clean, readable schematic wiring. It supports native project editing, interactive simulation, and numerical analysis.

[Open the quick-start guide](QUICKSTART.md#english)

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

- Adaptive layout planning budgets search time by circuit complexity, considers shared trunks, feedback and pin clearance, and checks terminal groups after applying a plan.

- Build a blank managed sheet from parts and nets with `native_build_circuit`. The gateway packs 74LS00N gates, assigns switch keys and checks connectivity. Use `auto_layout=false` to preserve manual placement on first save.
- Watch internal pins with `native_verify_sequence` on a stopped managed copy. The gateway restores the original diagram after sampling. Refresh handles afterwards.
- Measure a transient oscillator waveform with `native_measure_oscillation`. Use a pin with a verifiable netlist mapping or an explicit voltage vector.
- Place XLV and XSC instruments on managed copies. Recover work from stage checkpoints. Instrument placement alone does not confirm playback.

### What's new in v0.9.0

- New sheets and working copies show symbol pin names and footprint pin numbers by default. Set `show_pins=false` to keep the original settings. Global Multisim preferences stay unchanged.
- Place gates A through D in one 74LS00N package, check physical pin numbers and preview local analog ground connections.
- Compare direct and reset startup one beat at a time in F5. Sweep RLC values and measure period, frequency and duty cycle from transient voltage traces.
- Initial layout planning compares pin order, wire crossings and page bounds. After a numeric analysis crash, the gateway attempts to recover its own isolated copy.

Reconnect the MCP client after upgrading. Custom Speaker panels still require manual playback. See the [lab guide](QUICKSTART.md#lab-workflows).

## Schematic routing

- **Plan placement from pin connections.** Whole-sheet planning can infer component groups from native connectivity or use groups and locked positions you specify. It compares placements and routing corridors to reduce bends, crossings, and tight parallel runs.
- **Share a trunk within a net.** New wires and native branch junctions can be created in one edit. For existing circuits, local rerouting can include neighboring wires that cross, overlap, or run too close for long stretches.
- **Preview and verify the edit.** Compare candidates on one working copy, then verify pin-to-net assignments and check for collisions after applying a plan. Export before-and-after images at the same scale when needed. See [schematic layout and routing](QUICKSTART.md#schematic-layout-and-routing).

## Native editing and simulation

- **Edit schematics.** Look up and place specific parts from the Multisim master database, save an editable `.ms14`, and verify electrical connectivity using the native netlist.
- **Check a digital truth table.** Run interactive simulation in Multisim (press F5 to start it manually), set each switch combination, and compare live indicators with expected values after a specified simulated interval. The tool then restores the original switches.
- **Measure voltages and read waveforms.** Use Native first for DC operating-point, transient, and AC analysis. Hand the saved circuit to COM for a COM-specific capability, a cross-check, or an explicit request. The gateway verifies that both backends use the same file.

## Compatibility and limits

- Real tests verified 32-bit NI Multisim `14.3.3.0` on 64-bit Windows, with `multisim.exe` file version `14.3.1500.0`. The installer checks the file version. Native verifies the fingerprints of key modules before use. See the [compatibility matrix](QUICKSTART.md#multisim-143-compatibility) for patch and edition coverage.
- Use `INTERACTIVE_DIGITAL_CONSTANT` with red, green, blue or orange digital probes. Use `native_verify_sequence` for timed F5 samples and `native_measure_signal` for complete cycles in transient data.
- The routing planner compares a finite set of candidates. Review the result on a working copy, paying particular attention to feedback loops, power rails, and manually routed areas.
- COM numerical analysis uses the Windows automation interface. Logic checks on saved COM cases are intended for combinational circuits with held inputs. Native and COM run in separate processes behind one stdio MCP connection.

## Documentation and upstream projects

You can also run `./install.ps1` from source in PowerShell, then add the generated stdio configuration to your MCP client. [QUICKSTART.md](QUICKSTART.md#english) covers requirements, diagnostics, and verification. [AGENTS.md](AGENTS.md) covers circuit checks and protecting the original design.

DeepSeek Harness can connect to the local gateway through the adapter in this repository. See the [Harness adapter setup](integrations/deepseek-harness/README.md#english).

[Multisim Native MCP v0.5.2](https://github.com/y-wi/multisim-native-mcp/tree/v0.5.2) provides native editing, checks, and simulation. [Multisim MCP v1.3.1](https://github.com/yxy050208/multisim-mcp/tree/v1.3.1) provides COM numerical analysis. This project adds whole-sheet layout and routing, row-by-row interactive truth-table checks, and a same-file handoff.

## License

The gateway uses the [MIT license](LICENSE). Users install and activate their own copy of Multisim. See the [third-party notices](THIRD_PARTY_NOTICES.md) for Frida, non-public interfaces, and upstream dependencies.
