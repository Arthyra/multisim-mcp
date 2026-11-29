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
    "Plan placement from the actual pin connections. Group parts by signal path and reserve room for "
    "shared trunks with short branches. Move parts when their positions cause detours or crowd labels. "
    "Align single-pin switches and indicators with the pins or junctions they serve. Leave at least two "
    "grid steps between long parallel tracks where space permits. For placed but unwired parts, preview placement "
    "and routes using native_plan_sheet_layout with planned_nets and wire_planned_nets=true. Apply the reviewed plan on the same working copy and inspect native_check_layout and the drawing."
)
DELIVERY_GUIDANCE = (
    "Use one task-scoped temporary working copy for drafts, comparisons, and retries. Omit output_path "
    "when creating or opening a temporary working copy to use the system temp directory. "
    "Preview in memory. Export trial images only when needed, "
    "into the same temporary directory. Save one clearly named final "
    "project per requested circuit or method. Keep that filename on later revisions. Put only requested "
    "deliverables in the delivery directory. Close the scratch tab and remove task-owned temporary files "
    "after delivery. Preserve originals and list the exact final files in the response."
)
LAYOUT_REVIEW_GUIDANCE = (
    "For layout work, call native_export_image without output_path to view the complete drawing before "
    "choosing what to move or reroute. Identify the specific wires, junctions or parts that need work. "
    "Before delivery, review the complete drawing at normal scale and crop a region only when detail is needed. "
    "Follow inputs through the logic to outputs, then review supply and feedback. Use layout findings to guide the review. "
    "If the model cannot view images, use the client's image viewer when available or report that visual review is pending."
)
VERIFICATION_GUIDANCE = (
    "For layout-only iterations, inspect the drawing and check affected pin-to-net assignments. "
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
        for name in (
            "native_create_circuit", "native_open_copy", "native_save_copy", "native_save_source", "native_export_image",
            "native_apply_layout_plan", "native_edit_batch", "native_plan_sheet_layout",
        ):
            if name in tools:
                tool = tools[name]
                guidance = (PLACEMENT_GUIDANCE if name in ("native_edit_batch", "native_plan_sheet_layout")
                            else DELIVERY_GUIDANCE)
                tools[name] = tool.model_copy(update={
                    "description": f"{tool.description or ''} {guidance}".strip(),
                })
        if (layout_tool := tools.get("native_check_layout")) is not None:
            tools[layout_tool.name] = layout_tool.model_copy(update={
                "description": f"{layout_tool.description or ''} {LAYOUT_REVIEW_GUIDANCE}".strip(),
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
                f"{PLACEMENT_GUIDANCE} "
                "Align frequently connected pins and place supply terminals near the pins they drive. Prefer straight runs or one turn "
                "where pin exits allow it. Use native junctions at the visible branch points. Preview "
                "native_simplify_branches for shared trunks. Set rebuild_network=true with one wire ID to preview "
                "a new shared trunk for that visible network. Preview native_plan_local_routing with include_neighbors=true to include crossing and crowded adjacent wires, "
                "native_plan_sheet_layout for whole-sheet functional blocks, native_plan_local_placement for small groups, and "
                "native_preview_ordered_wiring for matched pin groups. Apply reviewed plans with native_apply_layout_plan. Use "
                "native_plan_parallel_trunk to reorganize parallel supply taps, and native_plan_component_group "
                "to align repeated parts and labels. Use native_compare_placements "
                "to compare alternative layouts of connected parts before moving them. "
                f"{LAYOUT_REVIEW_GUIDANCE} Use crowded_crossing_region from "
                "native_check_layout to locate groups of crossings. Pass up to 16 of the region’s wire_ids to "
                "native_plan_local_placement to compare inferred moves with fixed placement. Export a comparison only when needed. "
                f"{VERIFICATION_GUIDANCE} Use native_verify_f5_cases to compare real indicators with the expected truth table. "
                "Use native_run_analysis or native_run_ac_sweep and native_read_waveform for numerical analysis. "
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
