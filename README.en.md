# multisim-mcp

[简体中文](README.md) · **English**

**An unofficial MCP server for NI Multisim with automatic schematic generation, placement and routing, simulation, and verification.**

Use natural language to select components, draw schematics and analyze simulation results in your local Multisim installation. Open, edit and run the resulting native `.ms14` files directly in Multisim.

This project **substantially extends automatic placement and routing** across the entire schematic. A built-in planner uses connectivity, signal flow and pin locations to choose component positions and wire paths together. Adaptive routing reduces crossings, overlaps and unnecessary bends while relying less on the AI model’s spatial reasoning.

[Quick start](QUICKSTART.md#english) · [What's new in v1.0.0](#whats-new-in-v100) · [Layout and routing examples](QUICKSTART.md#schematic-layout-and-routing)

## Key features

- **Automatic placement and routing** — Plan the entire sheet or lock existing components and reroute a specific area.
- **Native schematic editing** — Find and place library parts, change their orientation and values, and connect pins.
- **Circuit construction** — Submit parts and nets together to place components, route wires and verify connections in one operation.
- **Interactive simulation** — Toggle switches, read logic states, check truth tables and verify sequential outputs step by step.
- **Numerical analysis** — Run DC operating point, transient, AC sweep and parameter sweep analyses, and measure waveforms.
- **Circuit diagnostics** — Check pin-to-net assignments and locate overlapping wires, obscured components and awkward pin connections.
- **Project protection and recovery** — Preview edits on temporary copies and resume work from stage snapshots.

## Installation and configuration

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

- **Major placement and routing upgrade.** A new whole-sheet planner uses signal flow and pin order to position and orient parts with fewer crossings and detours.
- **Better handling of complex routes.** The planner merges branches on shared trunks, adjusts feedback paths, leaves room for pin leads and reroutes related wires together.
- **Adaptive planning.** The planner budgets search time by circuit size and complexity, compares candidates and stops early after repeated attempts yield no improvement.
- **Improved layout review.** Lock components, preview local edits and compare crossings, bends and spacing before and after optimization.
- **One-step circuit construction.** Build a schematic from parts and nets with automatic switch key assignment, placement, routing and connectivity checks.
- **Expanded digital verification.** Temporarily probe internal pins during sequence checks, record state changes and identify the first unexpected output step.
- **Expanded analog measurements.** Configure transient analysis from an estimated period, locate voltage nodes by pin and measure period, frequency and duty cycle from waveforms.
- **Project recovery.** Save stage snapshots and recover eligible layout plans from the same source file across sessions. Simulation error handling and process isolation have also improved.
- **Simpler AI interaction.** Shorter tool descriptions and default responses give assistants a recommended plan and a clear next action.
- **Broader test coverage.** New tests cover whole-sheet placement and routing, planning benchmarks and workflow regressions.

## Compatibility and limits

- Real tests verified 32-bit NI Multisim `14.3.3.0` on 64-bit Windows, with `multisim.exe` file version `14.3.1500.0`. The installer checks the file version. Native verifies the fingerprints of key modules before use. See the [compatibility matrix](QUICKSTART.md#multisim-143-compatibility) for patch and edition coverage.
- Use `INTERACTIVE_DIGITAL_CONSTANT` with red, green, blue or orange digital probes. Use `native_verify_sequence` for timed F5 samples and `native_measure_signal` for complete cycles in transient data.
- The routing planner compares a finite set of candidates. Review the result on a working copy, paying particular attention to feedback loops, power rails, and manually routed areas.
- COM numerical analysis uses the Windows automation interface. Logic checks on saved COM cases are intended for combinational circuits with held inputs. Native and COM run in separate processes behind one stdio MCP connection.

## Source installation and documentation

You can also run `./install.ps1` from source in PowerShell, then add the generated stdio configuration to your MCP client. [QUICKSTART.md](QUICKSTART.md#english) covers requirements, diagnostics, and verification. [AGENTS.md](AGENTS.md) covers circuit checks and protecting the original design.

DeepSeek Harness can connect to the local gateway through the adapter in this repository. See the [Harness adapter setup](integrations/deepseek-harness/README.md#english).

## Acknowledgments

This project builds on [Multisim Native MCP v0.5.2](https://github.com/y-wi/multisim-native-mcp/tree/v0.5.2) for native editing and simulation and [Multisim MCP v1.3.1](https://github.com/yxy050208/multisim-mcp/tree/v1.3.1) for COM numerical analysis. We thank both upstream teams for their work.

## License

The gateway uses the [MIT license](LICENSE). Users install and activate their own copy of Multisim. See the [third-party notices](THIRD_PARTY_NOTICES.md) for Frida, non-public interfaces, and upstream dependencies.
