"""Expose selected Multisim tools through one persistent stdio MCP session."""

from __future__ import annotations

import argparse
import asyncio
from importlib.metadata import version
import json
from pathlib import Path
import sys
import tomllib

from anyio import CancelScope
from mcp import types
from mcp.shared.exceptions import MCPError
from mcp.server.lowlevel import Server
from mcp.server.stdio import stdio_server
from pydantic import ValidationError

from .backends import Backend, start_backends
from .f5_cases import VERIFY_F5_TOOL, verify_f5_cases
from .handoff import HANDOFF_TOOL, handoff_to_com
from .logic_cases import VERIFY_LOGIC_TOOL, verify_logic_cases


TOOLS = {
    "native": (
        "native_runtime_status",
        "native_open_circuit",
        "native_create_circuit",
        "native_attach",
        "native_list_projects",
        "native_get_circuit_state",
        "native_search_library",
        "native_place_component",
        "native_move_component",
        "native_move_component_label",
        "native_connect_endpoints",
        "native_label_wire",
        "native_add_text",
        "native_delete_object",
        "native_edit_batch",
        "native_save_source",
        "native_save_copy",
        "native_close_copy",
        "native_control_interactive",
        "native_interactive_status",
        "native_export_interactive_image",
        "native_set_logic_input",
        "native_read_logic_indicators",
        "native_open_copy",
        "native_get_parameters",
        "native_check_netlist",
        "native_check_layout",
        "native_plan_wire_route",
        "native_auto_route_wire",
        "native_simplify_wiring",
        "native_plan_local_routing",
        "native_plan_local_placement",
        "native_plan_sheet_layout",
        "native_preview_ordered_wiring",
        "native_apply_layout_plan",
        "native_plan_component_group",
        "native_compare_placements",
        "native_simplify_branches",
        "native_plan_parallel_trunk",
        "native_upright_labels",
        "native_export_image",
        "native_run_analysis",
        "native_run_ac_sweep",
        "native_read_waveform",
        "native_measure_waveform",
        "native_verify_waveform",
        "native_run_parameter_sweep",
        "native_simulation_settings",
        "native_configure_interactive",
        "native_session_changes",
        "native_analysis_status",
        "native_diagnostics",
        "native_undo",
        "native_redo",
        "native_select_project",
        "native_auto_fit_page",
        "native_diagnose_simulation",
        "native_verify_sequence",
        "native_compare_startup",
        "native_distribute_ground",
        "native_capture_digital_trace",
        "native_measure_signal",
        "native_waveform_audio",
        "native_pin_table",
        "native_pin_display",
        "native_speaker_panel",
        "native_capture_speaker",
        "native_recovery_checkpoint",
    ),
    "com": (
        "runtime_status",
        "connect",
        "disconnect",
        "open_circuit",
        "enum_components",
        "enum_inputs",
        "enum_outputs",
        "run_transient",
        "probe_sweep",
        "run_ac_sweep",
        "run_dc_operating_point",
        "report_netlist",
        "decode_ms14",
    ),
}

REQUIRED_TOOLS = {
    "native": ("native_runtime_status", "native_open_circuit", "native_get_circuit_state"),
    "com": ("runtime_status", "connect", "open_circuit"),
}

WORKFLOW_TOOLS = {
    VERIFY_F5_TOOL.name: {
        "native": ("native_interactive_status", "native_control_interactive", "native_f5_logic_snapshot"),
    },
    VERIFY_LOGIC_TOOL.name: {"com": ("open_circuit",)},
}

PLACEMENT_GUIDANCE = (
    "For a new drawing, plan placement from the actual pin connections before routing. Group parts by signal flow, "
    "order inputs by destination pin, align repeated branches, and leave room for shared trunks and labels. "
    "Count the routes between blocks before choosing their spacing. Place feedback and control near the parts "
    "they serve and reserve a separate path for return wiring when it would cross the main signal flow. "
    "Align single-pin switches and indicators with the pins or junctions they serve. Leave at least two "
    "grid steps between long parallel tracks where space permits. For placed but unwired parts, use "
    "native_plan_sheet_layout with planned_nets and wire_planned_nets=true to preview placement and routing together."
)
REWIRE_GUIDANCE = (
    "When changing the logic of an existing block, record its intended pin groups, including feedback and supplies. "
    "Keep neighboring parts fixed and preview placement and the new routes together with native_plan_sheet_layout. "
    "Pass replace_wire_ids for the obsolete wires and planned_nets with wire_planned_nets=true for the new connections. "
    "Review the existing layout findings and any new issues before applying. If there is no acceptable plan, "
    "revise the placement or draft explicit routes "
    "before editing the working copy."
)
BATCH_GUIDANCE = (
    "To share a 74LS00N package, place gate A first, then pass package_ref (e.g. U1) and gate_index "
    "2, 3 or 4 to place_component without a new reference. Check native_pin_table. "
    "Component moves preserve electrical connections and may retain old bends. When rerouting, include explicit "
    "route_wire points at the moved pin coordinates. Deleting wires can automatically remove their orphaned junctions. "
    "Delete the obsolete wires first and refresh the native state before attempting to remove any leftover junction."
)
ROUTING_GUIDANCE = (
    "For an existing drawing, view the full schematic first and name the defect a change should fix. "
    "Straighten an isolated detour in place. "
    "When several wires detour around the same part, compare fixed placement with a small component move "
    "and rerouting in the same region at the same scale. Prefer a clear single crossing to a long detour. "
    "When a corridor is too narrow, spread the parts or use more of the sheet before tightening the wire spacing. "
    "Use one native trunk per shared run with a junction at each visible tap. Keep different nets off the same segment. "
    "Examine tradeoffs in crossings, spacing, bends and labels. A shorter route can still make the drawing harder to read. "
    "Choose the smallest change that fixes the defect without introducing ambiguous connections. Keep the baseline "
    "when no candidate improves the drawing."
)
DELIVERY_GUIDANCE = (
    "Use one task-scoped temporary working copy for drafts, comparisons, and retries. Omit output_path "
    "when creating or opening a temporary working copy to use the system temp directory. "
    "Preview in memory. Export trial images only when needed, "
    "into the same temporary directory. Save one clearly named final "
    "project per requested circuit or method. Keep that filename on later revisions. Put only requested "
    "deliverables in the delivery directory. Close the scratch tab and remove task-owned temporary files "
    "after delivery. Preserve originals and list the exact final files in the response. "
    "If the saved file is current but the user still sees an older drawing, ask them to close that tab "
    "and reopen the final file from disk. If the view remains stale, ask them to save their other work "
    "and restart Multisim before reopening the file."
)
LAYOUT_REVIEW_GUIDANCE = (
    "For layout work, call native_export_image without output_path to view the complete drawing before "
    "choosing what to move or reroute. Before delivery, review the complete drawing at normal scale once. "
    "Follow inputs through the logic to outputs, then review supply and feedback. Look for unnecessary bends, "
    "tight tracks, wires against symbols or labels, loose stubs, and junction dots away from visible branches. "
    "Use layout findings to focus the visual review. Crop a region when detail is needed. "
    "If the model cannot view images, use the client's image viewer when available or report that visual review is pending."
)
VERIFICATION_GUIDANCE = (
    "For layout-only iterations, inspect the drawing and check affected pin-to-net assignments using "
    "component references and pin names. Distinguish the intended pin grouping, visible junctions and the native "
    "electrical nets. If a junction looks wrong, inspect its incident wires and their nets before reconnecting anything. "
    "When testing changed behavior, choose inputs that distinguish the intended circuit from the suspected fault. "
    "When comparing simulation results, use the same stimuli, "
    "analysis settings and measurement points. Report missing evidence as unverified. "
    "Reuse prior simulation results when component parameters and pin-to-net assignments match the "
    "verified circuit. For a new circuit, an electrical change, or a request to retest, run the relevant "
    "simulation once from the final saved file."
)


STATUS_TOOL = types.Tool(
    name="gateway_status",
    description=(
        "Report backend connection state and a bounded MCP ping (reachable). "
        "A connected backend may be busy and fail to respond within 0.5 seconds. "
        "A ping does not test Multisim or open a circuit."
    ),
    input_schema={"type": "object", "properties": {}, "additionalProperties": False},
)


def configured_backends(config: dict) -> dict[str, Backend]:
    return {
        role: Backend(role, config.get(role), required)
        for role, required in REQUIRED_TOOLS.items()
    }


def tool_result(result, *, is_error=False) -> types.CallToolResult:
    return types.CallToolResult(
        content=[types.TextContent(type="text", text=json.dumps(result, ensure_ascii=False))],
        structured_content=result,
        is_error=is_error,
    )


async def serve(backends: dict[str, Backend]) -> None:
    async with start_backends(backends, sys.stderr):
        f5_tool = VERIFY_F5_TOOL.model_copy(update={
            "description": f"{VERIFY_F5_TOOL.description} {VERIFICATION_GUIDANCE}",
        })
        builtins = {tool.name: tool for tool in (STATUS_TOOL, HANDOFF_TOOL, VERIFY_LOGIC_TOOL, f5_tool)}
        routes = {
            name if role == "native" else f"com_{name}": (backends[role], name)
            for role, names in TOOLS.items() for name in names
        }
        tools = {
            public: backend.tools[upstream].model_copy(update={"name": public})
            for public, (backend, upstream) in routes.items()
            if upstream in backend.tools and backend.session is not None
        }
        # Clients that use only tools/list also receive the workflow guidance.
        tool_guidance = {
            "native_create_circuit": DELIVERY_GUIDANCE,
            "native_open_copy": DELIVERY_GUIDANCE,
            "native_save_copy": DELIVERY_GUIDANCE,
            "native_save_source": DELIVERY_GUIDANCE,
            "native_export_image": DELIVERY_GUIDANCE,
            "native_apply_layout_plan": f"{DELIVERY_GUIDANCE} {LAYOUT_REVIEW_GUIDANCE} {VERIFICATION_GUIDANCE}",
            "native_edit_batch": f"{REWIRE_GUIDANCE} {BATCH_GUIDANCE}",
            "native_plan_sheet_layout": f"{PLACEMENT_GUIDANCE} {REWIRE_GUIDANCE}",
            "native_plan_local_routing": (
                f"{ROUTING_GUIDANCE} Use include_neighbors=true when a nearby wire limits the route, "
                "and preview before applying a change."
            ),
            "native_plan_local_placement": (
                f"{ROUTING_GUIDANCE} Keep accepted parts fixed. Supply an explicit alignment candidate if the automatic "
                "options miss a simple improvement you can see in the schematic."
            ),
            "native_compare_placements": ROUTING_GUIDANCE,
            "native_preview_ordered_wiring": (
                "Compare source order with destination pin order before routing. If the order differs, move or reorder "
                "the sources when allowed, then route the group with consistent spacing."
            ),
            "native_simplify_branches": (
                "Trace the source and taps on one native net. Preview a shared trunk when several branches duplicate "
                "the same run, and use a junction where each tap leaves the trunk."
            ),
            "native_distribute_ground": "Preview only for a long analog ground rail. Leave short connections alone.",
            "com_probe_sweep": (
                "Use a separate idle COM session with a saved single-sheet design and no existing probes. "
                "Pick an interior wire point away from junctions. Returns period, frequency and duty cycle. "
                "Choose duration for multiple cycles after start_s. Never disconnect another session to run this."
            ),
            "native_check_netlist": VERIFICATION_GUIDANCE,
            "native_check_layout": LAYOUT_REVIEW_GUIDANCE,
        }
        for name, guidance in tool_guidance.items():
            if name in tools:
                tool = tools[name]
                tools[name] = tool.model_copy(update={
                    "description": f"{tool.description or ''} {guidance}".strip(),
                })

        call_lock = asyncio.Lock()

        async def list_tools(_context, _params):
            # Keep the schemas discovered at startup valid for the entire session,
            # including for clients that cache tools/list.
            return types.ListToolsResult(tools=[*builtins.values(), *tools.values()])

        async def call_tool(_context, params):
            arguments = params.arguments or {}
            if params.name == STATUS_TOOL.name:
                probes = await asyncio.gather(*(backend.ping(timeout=0.5) for backend in backends.values()))
                statuses = {}
                for (name, backend), responded in zip(backends.items(), probes):
                    state = backend.status()
                    statuses[name] = {**state, "reachable": responded and state["available"]}
                return tool_result(statuses)
            # Both backends work on stateful Multisim sessions.
            async with call_lock:
                try:
                    if params.name == HANDOFF_TOOL.name:
                        return tool_result(await handoff_to_com(backends["native"], backends["com"], arguments))
                    for role, required in WORKFLOW_TOOLS.get(params.name, {}).items():
                        backend = backends[role]
                        missing = [name for name in required if not backend.supports(name)]
                        if missing:
                            return tool_result({
                                "error": f"{role} workflow tools unavailable", "backend": role,
                                "stage": backend.stage, "missing_tools": missing,
                                "code": "tool_unavailable" if backend.available() else "backend_unavailable",
                            }, is_error=True)
                    if params.name == VERIFY_LOGIC_TOOL.name:
                        return tool_result(await verify_logic_cases(backends["com"], arguments))
                    if params.name == VERIFY_F5_TOOL.name:
                        return tool_result(await verify_f5_cases(backends["native"], arguments))
                except (ValidationError, ValueError) as error:
                    return tool_result({"error": str(error), "code": "invalid_arguments"}, is_error=True)
                if params.name not in routes:
                    return tool_result({"error": f"Unknown tool: {params.name}"}, is_error=True)
                backend, upstream = routes[params.name]
                if not backend.available():
                    return tool_result({
                        "error": f"{backend.name} backend unavailable ({backend.stage})",
                        "code": "backend_unavailable", "backend": backend.name, "stage": backend.stage,
                    }, is_error=True)
                if params.name not in tools:
                    return tool_result({
                        "error": f"{backend.name} backend does not offer {upstream}",
                        "code": "tool_unavailable", "backend": backend.name, "stage": backend.stage,
                    }, is_error=True)
                try:
                    # Do not release the shared lock while a dispatched write is in flight.
                    with CancelScope(shield=True):
                        return await backend.call_tool(upstream, params.arguments, read_timeout_seconds=600)
                except (RuntimeError, MCPError, TimeoutError) as error:
                    code = "backend_call_failed" if backend.available() else "backend_unavailable"
                    return tool_result({
                        "error": str(error), "backend": backend.name, "stage": backend.stage, "code": code,
                    }, is_error=True)

        def input_schema(name):
            tool = builtins.get(name) or tools.get(name)
            return tool.input_schema if tool is not None else None

        server = Server(
            "multisim-mcp",
            version=version("multisim-unified-mcp"),
            instructions=(
                "Follow the requested circuit, textbook method and part models. "
                f"{DELIVERY_GUIDANCE} "
                "Close disposable tabs with native_close_copy and their exact discard_copy_path. "
                "Use Native for editing and supported simulations. "
                "Verify electrical connectivity with native nets or a netlist and inspect layout separately. "
                f"{PLACEMENT_GUIDANCE} {REWIRE_GUIDANCE} {ROUTING_GUIDANCE} "
                "Use native junctions at visible branches. Use native_plan_local_routing for fixed positions "
                "and native_plan_local_placement for small moves. Pass crowded_crossing_region wire_ids from "
                "native_check_layout to native_plan_local_placement to infer nearby movable parts. "
                "Apply reviewed plans with native_apply_layout_plan on the same working copy. "
                f"{LAYOUT_REVIEW_GUIDANCE} "
                f"{VERIFICATION_GUIDANCE} Use native_verify_f5_cases to compare real indicators with the expected truth table. "
                "Inspect native_check_layout quality, supply detours and page bounds before delivery. "
                "For startup-sensitive logic use native_compare_startup for a reset comparison or native_verify_sequence for one trace. "
                "Use native_run_analysis, native_measure_signal or native_run_parameter_sweep for quantitative checks. "
                "Do not equate waveform audio with XLV1 playback. "
                "Use handoff_to_com when COM is required or for a cross-check. It stops, saves and releases "
                "the active file and opens it in COM. Disconnect COM before returning to Native editing."
            ),
            on_list_tools=list_tools,
            on_call_tool=call_tool,
            get_tool_input_schema=input_schema,
        )

        async with stdio_server() as (reader, writer):
            await server.run(reader, writer, server.create_initialization_options())


def main() -> None:
    parser = argparse.ArgumentParser(description="Unified local MCP for NI Multisim")
    parser.add_argument("--config", type=Path, required=True, help="Backend configuration TOML")
    parser.add_argument("--doctor", action="store_true", help="Print path-free installation diagnostics")
    args = parser.parse_args()
    try:
        with args.config.open("rb") as file:
            config = tomllib.load(file)
    except (OSError, UnicodeError, tomllib.TOMLDecodeError):
        if args.doctor:
            print(json.dumps({"ok": False, "reason": "configuration_unreadable_or_invalid"}))
            raise SystemExit(1)
        parser.error("Could not read the backend configuration TOML")

    if args.doctor:
        from .doctor import diagnose

        report = asyncio.run(diagnose(configured_backends(config)))
        print(json.dumps(report, indent=2))
        raise SystemExit(0 if report["ok"] else 1)
    asyncio.run(serve(configured_backends(config)))
