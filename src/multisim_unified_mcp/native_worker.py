"""Launch the pinned native backend with editor-only process discovery."""

from __future__ import annotations

import asyncio
from base64 import b64encode
import ctypes
from ctypes import wintypes
from functools import cache
from pathlib import Path
import re
from subprocess import TimeoutExpired
from tempfile import TemporaryDirectory, mkdtemp
from typing import Literal


NATIVE_VERSION = "0.5.2"
INTERACT_SHA256 = "68a99100ed189486f72fbe06c9aa92ab21b20f8ce0d72d3c51b9aa2093fca3f6"
SIM_SERVER = re.compile(r'(?:^|\s)"?/simserver(?=[:\s"]|$)', re.IGNORECASE)


def layout_token(plan_id):
    """Ignore only copy/paste whitespace. Never infer missing token characters."""
    key = ''.join(plan_id.split())
    return key, re.fullmatch(r'auto:([a-f0-9]{32}):([a-f0-9]{64}):[a-f0-9]{32}', key)


def open_with_output(open_document, output_path, managed_copies):
    """Give omitted outputs an isolated location outside the user's project."""
    if output_path:
        return open_document(output_path)
    path = Path(mkdtemp(prefix="multisim-mcp-")).resolve() / "working.ms14"
    try:
        result = open_document(str(path))
    except Exception:
        if not path.exists() and not any(path.parent.iterdir()):
            path.parent.rmdir()
        raise
    managed_copies.add(path)
    return {**result, "temporary_working_copy": str(path)}


def save_comparison(host, output_path, overwrite, allow_off_page, verify):
    """Native Save As changes the window path, even when the host retains the scratch path."""
    original = host.working
    if not host.isolated or not original:
        return host.save_copy(output_path, overwrite, allow_off_page, verify)
    projects = host.call('projects')['projects']
    current = next((p for p in projects if p['selected']), None)
    if not current or Path(current['path']).resolve() != original:
        raise ValueError('Active project does not match the comparison copy')
    try:
        return host.save_copy(output_path, overwrite, allow_off_page, verify)
    finally:
        active = next((p for p in host.call('projects')['projects'] if p['selected']), None)
        if not active or active['id'] != current['id']:
            raise RuntimeError('Project selection changed during save. Inspect open projects before closing.')
        if Path(active['path']).resolve() != original:
            if (Path(active['path']).resolve() != Path(output_path).resolve() or
                    not host.call('setProjectPath', {'path':str(original)}) or
                    Path(host.call('inspect')['projectPath']).resolve() != original):
                raise RuntimeError('Unable to restore the working path. Inspect open projects before closing.')


def discard_managed_copy(path, managed_copies):
    """Remove only the implicit working file and its directory if empty."""
    if path not in managed_copies:
        return False
    path.unlink(missing_ok=True)
    managed_copies.remove(path)
    if not any(path.parent.iterdir()):
        path.parent.rmdir()
    return True


def export_schematic_image(export_image, output_path, overwrite, dpi, scale, region,
                           fit_content, padding, show_frame, show_grid):
    """Use the native exporter for both file export and transient MCP previews."""
    if fit_content is None:
        fit_content = output_path is None and region is None
    options = (overwrite, dpi, scale, region, fit_content, padding, show_frame, show_grid)
    if output_path is not None:
        return export_image(output_path, *options)

    from mcp.types import CallToolResult, ImageContent

    with TemporaryDirectory(prefix="multisim-mcp-preview-") as directory:
        png = Path(directory) / "schematic.png"
        metadata = export_image(str(png), *options)
        data = b64encode(png.read_bytes()).decode("ascii")
    return CallToolResult(
        content=[ImageContent(type="image", mime_type="image/png", data=data)],
        structured_content={key: value for key, value in metadata.items() if key != "path"},
    )


def reuse_editor_views(script):
    """Make the pinned agent reuse views for single-sheet schematics."""
    activate = "'mscdecl')(treeInstance(),0,1);"
    if script.count(activate) != 1:
        raise RuntimeError("The pinned native editor's sheet activation code has changed")
    # The native reuse flag worked on single-sheet projects. During multi-sheet
    # save verification it can crash the editor, so keep that workflow unchanged.
    return script.replace(activate, "'mscdecl')(treeInstance(),"
                          "diagram().candidates.filter(s=>/CSCH_CAPSubSheet/.test(s.name)).length===1?1:0,1);")


def multisim_processes() -> dict[int, tuple[str | None, str | None]]:
    import pythoncom
    from win32com.client import GetObject

    pythoncom.CoInitialize()
    try:
        rows = GetObject("winmgmts:").ExecQuery(
            "SELECT ProcessId, CommandLine, ExecutablePath FROM Win32_Process WHERE Name='multisim.exe'"
        )
        try:
            return {row.ProcessId: (row.CommandLine, row.ExecutablePath) for row in rows}
        finally:
            del rows
    finally:
        pythoncom.CoUninitialize()


class EditorDevice:
    def __init__(self, device):
        self.device = device

    def enumerate_processes(self):
        excluded = {pid for pid, (command, _) in multisim_processes().items() if SIM_SERVER.search(command or "")}
        return [process for process in self.device.enumerate_processes() if process.pid not in excluded]


def require_native_profile(runtime_status):
    status = runtime_status()
    if not (status["available"] and status["compatible"]):
        raise RuntimeError("Native requires the verified Multisim 14.3.1500.0 module fingerprints")


def show_owned_editor(host):
    """Keep the editor reachable if Windows sends it a file-open request."""
    if not host.owned:
        return
    hwnd = int(host.agent.exports_sync.identity()["hwnd"], 16)
    if hwnd:
        show = ctypes.WinDLL("user32").ShowWindowAsync
        show.argtypes = [wintypes.HWND, ctypes.c_int]
        show.restype = wintypes.BOOL
        show(hwnd, 4)  # SW_SHOWNOACTIVATE


@cache
def dialog_window_api():
    user = ctypes.WinDLL("user32")
    callback_type = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    for name, args, result in (
        ("EnumWindows", [callback_type, wintypes.LPARAM], wintypes.BOOL),
        ("GetWindowThreadProcessId", [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)], wintypes.DWORD),
        ("GetWindow", [wintypes.HWND, wintypes.UINT], wintypes.HWND),
        ("IsWindowEnabled", [wintypes.HWND], wintypes.BOOL),
        ("IsWindowVisible", [wintypes.HWND], wintypes.BOOL),
        ("GetClassNameW", [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int], ctypes.c_int),
        ("GetWindowTextW", [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int], ctypes.c_int),
    ):
        fn = getattr(user, name)
        fn.argtypes, fn.restype = args, result
    return user, callback_type


def blocking_editor_dialog(pid):
    """Read a visible Win32 dialog belonging to this editor with a disabled owner."""
    user, callback_type = dialog_window_api()
    title = None
    window_pid = wintypes.DWORD()

    @callback_type
    def visit(hwnd, _):
        nonlocal title
        if not user.GetWindowThreadProcessId(hwnd, ctypes.byref(window_pid)) or window_pid.value != pid:
            return True
        if not user.IsWindowVisible(hwnd) or not user.IsWindowEnabled(hwnd):
            return True
        owner = user.GetWindow(hwnd, 4)  # GW_OWNER
        if not owner or user.IsWindowEnabled(owner):
            return True
        if not user.GetWindowThreadProcessId(owner, ctypes.byref(window_pid)) or window_pid.value != pid:
            return True
        value = ctypes.create_unicode_buffer(256)
        if not user.GetClassNameW(hwnd, value, len(value)) or value.value != "#32770":
            return True
        title = value.value if user.GetWindowTextW(hwnd, value, len(value)) else "Untitled dialog"
        return False

    user.EnumWindows(visit, 0)
    return title


def guard_editor_tool_calls(host, call_tool, *, poll_interval=0.25, managed=None):
    """Report modal dialogs without cancelling a dispatched Native operation."""
    from mcp.types import CallToolResult, TextContent

    pending = None

    def blocked(name, title, in_flight):
        if title is not None:
            message = f'Multisim is waiting for its "{title}" dialog. Review and close it in Multisim.'
        else:
            message = "The previous Native operation is still running."
        if in_flight:
            message += " It may still complete. Inspect the active document and output before repeating it."
        details = []
        if title and host.process:
            from multisim_unified_mcp.instrument_panel import dialog_text
            try:
                details = dialog_text(host.process.pid, title)
            except (ImportError, OSError, RuntimeError):
                details = []
        return CallToolResult(is_error=True, content=[TextContent(type="text", text=message)],
                              structured_content={"code": "native_dialog" if title is not None else "native_operation_pending",
                                                  "error": message, "dialog_title": title, "in_flight": in_flight,
                                                  "operation": name, "dialog_messages": details})

    def dialog():
        process = host.process
        return blocking_editor_dialog(process.pid) if process is not None else None

    async def guarded(name, arguments, context=None):
        nonlocal pending
        if name == "native_runtime_status":
            return await call_tool(name, arguments, context)
        if pending is not None and not pending.done():
            return blocked(pending.get_name(), dialog(), True)
        title = dialog()
        if title is not None:
            return blocked(name, title, False)
        task = pending = asyncio.create_task(call_tool(name, arguments, context), name=name)
        # The caller may already have received a modal error when the operation settles.
        task.add_done_callback(lambda finished: finished.exception() if not finished.cancelled() else None)
        declined = False
        while not (await asyncio.wait({task}, timeout=poll_interval))[0]:
            title = dialog()
            if title is not None:
                if managed and host.owned and host.working in managed and name=='native_build_circuit':
                    from multisim_unified_mcp.instrument_panel import SWITCH_DIALOG
                    if title in SWITCH_DIALOG:
                        continue
                if managed and host.owned and host.working in managed and name in ('native_run_analysis','native_measure_oscillation') and not declined:
                    from multisim_unified_mcp.instrument_panel import decline_convergence
                    if decline_convergence(host.process.pid,title):
                        declined = True
                        continue
                return blocked(name, title, True)
        result = task.result()
        if declined:
            return CallToolResult(is_error=True, content=[TextContent(type='text',
                text=f'Convergence failed. Declined automatic changes. Check ground and DC paths. Pre-analysis checkpoint: {host.analysis_path}')])
        return result

    return guarded


def distant_power_labels(components, wires, page, intersects):
    """Warn about power labels more than three eighths of an inch from their symbols."""
    issues = []
    segments = [(a, b) for wire in wires for a, b in zip(wire["points"], wire["points"][1:])]
    for part in components:
        if not part.get("power_symbol"):
            continue
        body = part["body_bounds"]
        for label in part["labels"]:
            if not label["text"] or not label.get("bounds"):
                continue
            box = label["bounds"]
            dx = max(body["left"] - box["right"], box["left"] - body["right"], 0)
            dy = max(body["top"] - box["bottom"], box["top"] - body["bottom"], 0)
            if dx * dx + dy * dy <= 36 * 36:
                continue

            issue = {"kind": "distant_power_label", "severity": "warning", "component": part["ref"],
                     "label_kind": label["kind"], "label_id": label["id"], "label_text": label["text"],
                     "distance": round((dx * dx + dy * dy) ** .5, 1),
                     "message": "The power label is far from its symbol (distance in sheet units)."}
            obstacles = [p["body_bounds"] for p in components]
            obstacles += [l["bounds"] for p in components for l in p.get("labels", ())
                          if l["id"] != label["id"] and l["text"] and l.get("bounds")]
            half_width = (box["right"] - box["left"]) / 2
            half_height = (box["bottom"] - box["top"]) / 2
            mid_x = (body["left"] + body["right"]) / 2
            mid_y = (body["top"] + body["bottom"]) / 2
            candidates = ((body["right"] + 6 + half_width, mid_y), (body["left"] - 6 - half_width, mid_y),
                          (mid_x, body["bottom"] + 6 + half_height), (mid_x, body["top"] - 6 - half_height))
            for x, y in candidates:
                x, y = round(x), round(y)
                bounds = {"left": x - half_width, "right": x + half_width,
                          "top": y - half_height, "bottom": y + half_height}
                if not (page["left"] <= bounds["left"] <= bounds["right"] <= page["right"] and
                        page["top"] <= bounds["top"] <= bounds["bottom"] <= page["bottom"]):
                    continue
                if any(max(r["left"], bounds["left"]) < min(r["right"], bounds["right"]) and
                       max(r["top"], bounds["top"]) < min(r["bottom"], bounds["bottom"]) for r in obstacles):
                    continue
                if any(intersects(a, b, bounds) for a, b in segments):
                    continue
                issue["suggestion"] = "move_component_label"
                issue["suggested_arguments"] = {"component_ref": part["id"], "kind": label["kind"], "x": x, "y": y}
                break
            issues.append(issue)
    return issues


def missing_global_supplies(components, netlist_statements, diagnostics):
    """Report global rail names found on hidden pins but absent outside logic bridges."""
    rails = {"VCC", "GND", "VDD", "VSS", "VEE"}
    already_reported = {d.get("node", "").upper() for d in diagnostics}
    circuit_nodes = set()
    for statement in netlist_statements:
        body = [token.upper() for token in statement[1:]]
        if (statement[0].upper().startswith("X") and
                any(re.match(r"(?:TTL|CMOS)\w*(?:RCV|DRV)(?:_|$)", token) for token in body)):
            continue
        circuit_nodes.update(body)

    missing = {}
    for part in components:
        for pin in part.get("hidden_power_pins", ()):
            node = (pin["net"] or "").upper()
            if node in rails and node not in circuit_nodes and node not in already_reported:
                missing.setdefault(node, []).append({"ref": part["ref"], "pin": pin["number"], "name": pin["name"]})
    return [{"kind": "hidden_power_rail", "severity": "warning", "node": node, "components": parts,
             "reason": "missing_connection", "suggestion": "connect_hidden_power_rail",
             "message": f"Hidden power pins use {node}, but it has no external connection in the native netlist."}
            for node, parts in sorted(missing.items())]


def render_bitmap(call, operation, args):
    region = args["region"]
    left, top, right, bottom = (region[key] for key in ("left", "top", "right", "bottom"))
    if not (left or top) or right <= 0 or bottom <= 0:
        return call(operation, args)
    bounds = call("circuitState")["content_bounds"]
    if bounds and ((left < 0 and bounds["left"] < 0) or (top < 0 and bounds["top"] < 0)):
        # Retain the upstream renderer for real objects left of or above the sheet origin.
        return call(operation, args)

    # Moving the drawing root for a crop leaves interactive switch faces behind.
    # Render at the original origin and crop the actual native pixels instead.
    origin_region = {**region, "left": 0, "top": 0}
    result = call(operation, {**args, "region": origin_region})
    if operation == "exportInteractiveImage" and not result["ready"]:
        return result

    from PIL import Image

    factor = args["render_scale"]
    width, height = round((right - left) * factor), round((bottom - top) * factor)
    offset_x, offset_y = round(left * factor), round(top * factor)
    path = Path(args["path"])
    with Image.open(path) as bitmap:
        cropped = Image.new("RGB", (width, height), "white")
        if bounds and not args["show_frame"] and not args["show_grid"]:
            # The renderer may still draw coordinate rulers with the frame disabled.
            # Preserve content, including its antialiased edge, on a clean canvas.
            x0 = max(0, round((bounds["left"] - 6) * factor))
            y0 = max(0, round((bounds["top"] - 6) * factor))
            x1 = min(bitmap.width, round((bounds["right"] + 6) * factor))
            y1 = min(bitmap.height, round((bounds["bottom"] + 6) * factor))
            if x1 > x0 and y1 > y0:
                cropped.paste(bitmap.crop((x0, y0, x1, y1)), (x0 - offset_x, y0 - offset_y))
        elif bounds or args["show_frame"] or args["show_grid"]:
            cropped.paste(bitmap, (-offset_x, -offset_y))
    cropped.save(path, format="BMP")
    return {**result, "region": region, "width": width, "height": height}


class EditorFrida:
    def __init__(self, frida, install, runtime_status):
        self.frida = frida
        self.executable = (install / "multisim.exe").resolve()
        self.runtime_status = runtime_status

    def get_local_device(self):
        return EditorDevice(self.frida.get_local_device())

    def attach(self, pid):
        _, image = multisim_processes().get(pid, (None, None))
        if not image or Path(image).resolve() != self.executable:
            raise RuntimeError("Native cannot verify that the selected process uses the configured Multisim executable")
        require_native_profile(self.runtime_status)
        return self.frida.attach(pid)

    def __getattr__(self, name):
        return getattr(self.frida, name)


def ensure_scratch_stopped(host, managed):
    if host.interactive_status()['state_name'] not in ('running', 'paused'):
        return
    if host.owned and managed and host.numeric_session_used:
        if host.control_interactive('stop', 10).get('transition_confirmed'):
            return
    raise ValueError('Stop interactive simulation before discarding the working copy')


def protected_analysis(host, run, *args, **kwargs):
    """Recover only a crashed, gateway-owned scratch editor. Never replay an analysis."""
    with host.lock:
        if not (host.owned and (host.isolated or getattr(host,"managed_analysis",False)) and host.agent and host.process
                and host.process.poll() is None) or kwargs.get('save_to_source'):
            return run(*args, **kwargs)
        checkpoint = host.checkpoint()
        host.analysis_path = checkpoint["path"]
        try:
            return run(*args, **kwargs)
        except RuntimeError as failure:
            if 'script has been destroyed' in str(failure):
                # The RPC script can disappear before Windows reports process exit.
                # Never query that script or close an editor whose exit is unconfirmed.
                if host.process is None:
                    raise RuntimeError(
                        f"{failure}. Editor unavailable. Checkpoint: {checkpoint['path']}"
                    ) from failure
                try:
                    host.process.wait(timeout=10)
                except TimeoutExpired:
                    raise RuntimeError(
                        f"{failure}. Editor exit not confirmed. Checkpoint: {checkpoint['path']}"
                    ) from failure
            elif not host.process or host.process.poll() is None:
                from multisim_unified_mcp.lab_tools import output_warnings
                try:
                    warnings = output_warnings(host.call('circuitState'))
                except RuntimeError:
                    raise failure
                # A completed numerical command may leave the editor in a phantom
                # F5 session. Do not interrupt a real F5 run or any other document.
                failed_numeric = ('Native analysis failed at analysis' in str(failure)
                                  and host.numeric_session_used and host.managed_analysis
                                  and host.interactive_status()['state_name'] not in ('stopped','unprepared'))
                if not failed_numeric or len(host.call('projects')['projects'])!=1:
                    hint = f' Check DC return paths: {warnings}.' if warnings else ''
                    raise RuntimeError(f"{failure}.{hint} Checkpoint: {checkpoint['path']}") from failure
            path = checkpoint['path']
            try:
                host.close()
                host.open_recovery(checkpoint, checkpoint['document'])
                host.numeric_session_used = False
                host.handle_generation += 1
            except Exception as recovery_error:
                raise RuntimeError(f'{failure}. Recovery failed: {recovery_error}. Checkpoint: {path}') from failure
            raise RuntimeError(f'{failure}. Reopened pre-analysis snapshot {path}. '
                               'Refresh handles. No simulation results were verified.') from failure


def main() -> None:
    import frida
    from multisim_native_mcp import __version__
    from multisim_native_mcp import bridge, server, service
    from multisim_unified_mcp.layout_workflow import (
        apply_reviewed_layout, layout_identity, placement_operations, register_layout_plan,
        preview_wire_replacements, local_change_ok,
    )

    from uuid import uuid4
    from multisim_unified_mcp.layout_workflow import review_digest
    session_id = uuid4().hex
    layout_plans = {}
    managed_copies = set()
    new_designs = set()
    saved_drafts = set()
    stages = {}

    def stage(label):
        host = server.host
        path = host.checkpoint()['path']
        stages.setdefault(host.working,{})[label] = path
        return path

    if __version__ != NATIVE_VERSION:
        raise RuntimeError(f"The native worker requires multisim-native-mcp {NATIVE_VERSION}")

    upstream_status = server.host.runtime_status

    def runtime_status():
        return {**upstream_status(), "profile_enforced": True}

    server.host.runtime_status = runtime_status
    # Both upstream attachment paths use this guard before loading private code.
    bridge.frida = service.frida = EditorFrida(frida, bridge.INSTALL, runtime_status)

    upstream_call = server.host.call

    def call_editor(operation, args=None):
        if operation in ("exportImage", "exportInteractiveImage") and args and args.get("region"):
            return render_bitmap(upstream_call, operation, args)
        return upstream_call(operation, args)

    server.host.call = call_editor

    upstream_open = bridge.NativeHost._open

    def open_editor(host, source_path, isolated=False, output_path=None, _startup_attempt=0):
        require_native_profile(runtime_status)
        try:
            opened = upstream_open(host, source_path, isolated, output_path, _startup_attempt)
        except RuntimeError as error:
            # On some cold launches the x86 Frida agent exits before the
            # circuit is editable. Retry only the creation of an owned editor.
            if _startup_attempt or str(error) != "Multisim exited during startup with code 3221225477":
                raise
            if isolated:
                from filecmp import cmp
                copy = host.working
                if (not output_path or host.process is not None or not host.owned or not copy
                        or copy != Path(output_path).resolve() or not copy.is_file()
                        or copy.samefile(source_path) or not cmp(copy,source_path,shallow=False)):
                    raise
                # The upstream copy constructor requires an unused target on retry.
                copy.unlink()
            opened = upstream_open(host, source_path, isolated, output_path, _startup_attempt=1)
        # The pinned backend hides its editor after startup. Windows may still
        # route .ms14 files to that editor, so show it without moving focus.
        show_owned_editor(host)
        return opened

    bridge.NativeHost._open = open_editor

    upstream_analysis = server.host.run_analysis

    def run_analysis(*args, **kwargs):
        server.host.managed_analysis = server.host.working in managed_copies or server.host.working in saved_drafts
        return protected_analysis(server.host, upstream_analysis, *args, **kwargs)

    server.host.run_analysis = run_analysis
    upstream_create = server.host.create

    def create_editor(title="Circuit", output_path=None):
        require_native_profile(runtime_status)
        return upstream_create(title, output_path)

    server.host.create = create_editor

    upstream_script = bridge.editor_script
    logic_script = Path(__file__).with_name("interactive_logic.js").read_text(encoding="utf-8")
    diagnostics_script = Path(__file__).with_name("schematic_diagnostics.js").read_text(encoding="utf-8")

    def editor_script():
        logic_profile_matches.cache_clear()
        source = reuse_editor_views(upstream_script())
        dispatch = "op.operation==='move'?move(a):"
        if source.count(dispatch) != 1:
            raise RuntimeError('Unsupported native move dispatch')
        source = source.replace(dispatch, "op.operation==='move'?(a.preserve_geometry===true?movePreservingGeometry(a):move(a)):")
        signature = 'function sheetDisplaySettings(args={}) {'
        if source.count(signature) != 1:
            raise RuntimeError('Unsupported native sheet display implementation')
        source = source.replace(signature, 'function sheetDisplaySettings(args={}, keysOverride=null) {'
                                'const sheetDisplayKeys=keysOverride || defaultDisplayKeys;')
        source = source.replace('const sheetDisplayKeys={show_grid:', 'const defaultDisplayKeys={show_grid:')
        source = source.replace('const sharedPower=/^(VDD|','const sharedPower=/^(GROUND|VDD|')
        factory = '(handler,out,name,1,1,d.graph,treeInstance(),1,0,ptr(0),ptr(0),record)'
        if source.count(factory) != 1:
            raise RuntimeError('Unsupported component factory')
        source = source.replace(factory, factory.replace('name,1,1', 'name,selectedGate(args),1'))
        source = source.replace(",name=pathString(''),out=Memory.alloc(4)", ",name=pathString(packageName(args)),out=Memory.alloc(4)")
        source = source.replace("if(c.ref!==ref)renameComponent({ref:c.id,new_ref:ref});",
                                "if(args.package_ref)joinGate(c,args);else if(c.ref!==ref)renameComponent({ref:c.id,new_ref:ref});")
        source = source.replace("if(components().components.some(c=>c.ref===args.new_ref))",
                                "if(args.section!==gateToken && components().components.some(c=>c.ref===args.new_ref))")
        source = source.replace('const metadata=parameterInfo({ref:c.id});',
                                'applyPinDefaults(c);const metadata=parameterInfo({ref:c.id});')
        label_function = "function straightenComponentLabels(ref) {"
        if source.count(label_function) != 1:
            raise RuntimeError("The pinned native editor's label orientation code has changed")
        source = source.replace(label_function, label_function + "\n  uprightReflections(ref);")
        return "\n".join((source, logic_script, diagnostics_script))

    bridge.editor_script = service.editor_script = editor_script
    from multisim_native_mcp import edit_contracts

    service.MUTATIONS.update(("uprightLabels", "moveForPlacement"))
    edit_contracts.OPERATIONS["move_component_preserving_wiring"] = "moveForPlacement"
    edit_contracts.COMPONENT_OPERATIONS.add("moveForPlacement")

    def power_netlist(include_parameters=False):
        from multisim_native_mcp.netlist_diagnostics import statements

        result = server.host.netlist()
        state = server.host.call("circuitStateWithPower", {"include_parameters": include_parameters})
        if not result.get("failed"):
            result["diagnostics"].extend(missing_global_supplies(
                state["components"], statements(result["content"]), result["diagnostics"],
            ))
        return result, state

    upstream_batch = server.host.batch

    def batch(operations,include_state=False,atomic=True):
        host = server.host
        with host.lock:
            result = upstream_batch(operations,include_state,atomic)
            if (host.working in managed_copies and host.working in new_designs and len(operations)>1
                    and not getattr(host,'temporary_probes',False)):
                try:
                    result['stage_path'] = stage('batch')
                except Exception as exc:
                    result['stage_warning'] = f'Edits succeeded but checkpoint failed: {exc}'
            return result

    server.host.batch = batch
    server.server.remove_tool("native_open_copy")
    server.server.remove_tool("native_create_circuit")
    server.server.remove_tool("native_close_copy")
    server.server.remove_tool("native_save_copy")

    @server.server.tool()
    @server.checked
    def native_open_copy(source_path: str, output_path: str | None = None, include_parameters: bool = False, show_pins: bool = True) -> dict:
        """Open a comparison copy. Both pin name and number displays default on. Pass show_pins=false to preserve the source display. Omit output_path for a system-temp working file. An explicit output_path must be an unused absolute .ms14 path. Results include the working path and circuit state."""
        host = server.host
        with host.lock:
            opened = open_with_output(lambda path: host.open_copy(source_path, path), output_path, managed_copies)
            if show_pins:
                opened['pin_display'] = pin_display(host, True, True)
            return {**opened, "state": host.call("circuitState", {"include_parameters": include_parameters})}

    @server.server.tool()
    @server.checked
    def native_create_circuit(output_path: str | None = None, title: str = "Circuit", show_pins: bool = True) -> dict:
        """Create a native .ms14 design. Both pin name and number displays default on. Use show_pins=false to keep template settings. Omit output_path for a working file in the system temp directory, or give an unused absolute path for an intended deliverable."""
        host = server.host
        with host.lock:
            opened = open_with_output(lambda path: host.create(title, path), output_path, managed_copies)
            if host.working in managed_copies:
                new_designs.add(host.working)
                opened['next_tool'] = 'native_build_circuit'
            if show_pins:
                opened['pin_display'] = pin_display(host, True, True)
            return {**opened, "state": host.call("circuitState")}

    @server.server.tool()
    @server.checked
    def native_save_copy(output_path: str, overwrite: bool = False,
                         allow_off_page: bool = False, verify: bool = True, auto_layout: bool = True) -> dict:
        """Save to an explicit absolute .ms14 path while stopped. In direct mode the saved file becomes the active document and replaces a gateway-managed scratch file. Comparison mode keeps its working copy. Reopen verification is enabled by default."""
        host = server.host
        with host.lock:
            previous = host.working
            layout = None
            if auto_layout and previous in new_designs and host.call('layoutState')['wires']:
                ensure_scratch_stopped(host, True)
                stage('before_layout')
                preview = native_plan_sheet_layout()
                if isinstance(preview,dict) and preview.get('plan_id'):
                    layout = native_apply_layout_plan(preview['plan_id'])
                    if not isinstance(layout,dict):
                        return layout
                else:
                    layout = dict(applied=False,reason='No reviewed improvement')
            result = save_comparison(host, output_path, overwrite, allow_off_page, verify)
            new_designs.discard(previous)
            if layout:
                result['auto_layout'] = layout
            if previous in managed_copies and previous != host.working:
                saved_drafts.add(host.working)
                result["temporary_working_copy_removed"] = discard_managed_copy(previous, managed_copies)
            return result

    @server.server.tool()
    @server.checked
    def native_close_copy(save_changes: bool = True, discard_copy_path: str | None = None) -> dict:
        """Finish the Native session. Pass save_changes=false with the exact discard_copy_path to close a scratch tab. If the gateway chose that temporary path, it also removes the working file. Paths supplied by the client are kept. Normal close preserves the file for reuse or COM handoff."""
        host = server.host
        with host.lock:
            if discard_copy_path is None:
                keep = host.working
                result = host.finish(save_changes)
                managed_copies.discard(keep)  # Explicit close preserves files for handoff.
                layout_plans.clear()
                return result
            copy = Path(discard_copy_path)
            if (save_changes or not copy.is_absolute() or copy.suffix.lower() != '.ms14'
                    or host.working is None or copy.resolve() != host.working):
                raise ValueError('Use save_changes=false and the exact active working copy path')
            if host.owned:
                projects = host.call('projects')['projects']
                if len(projects) != 1 or Path(projects[0]['path']).resolve() != copy.resolve():
                    raise ValueError('Expected only the active scratch document. Check native_list_projects for extra windows or a path change.')
            ensure_scratch_stopped(host, copy.resolve() in managed_copies)
            if not host.owned:
                host.call('discardWorkingDocument', {'path': str(copy.resolve())})
            result = host.finish(False)
            layout_plans.clear()
            return {**result, 'document_closed': True,
                    'temporary_working_copy_removed': discard_managed_copy(copy.resolve(), managed_copies)}

    server.server.remove_tool("native_get_circuit_state")
    server.server.remove_tool("native_export_image")

    @server.server.tool()
    @server.checked
    def native_export_image(output_path: str | None = None, overwrite: bool = False, dpi: int = 96,
                            scale: float = 1., region: dict[str, int] | None = None,
                            fit_content: bool | None = None, padding: int = 18,
                            show_frame: bool = False, show_grid: bool = False) -> dict:
        """View the native schematic as a PNG in the tool response. Omit output_path for a temporary preview; by default it fits the whole drawing. Pass a region to inspect a detail. Set output_path to export a PNG/BMP file with the original export options."""
        return export_schematic_image(server.host.export_image, output_path, overwrite, dpi, scale,
                                      region, fit_content, padding, show_frame, show_grid)

    @server.server.tool()
    @server.checked
    def native_get_circuit_state(include_parameters: bool = False, check_power: bool = False) -> dict:
        """Read selected-sheet geometry, components, wires, visible pins with physical_number when available, and hidden power pins with native node names. check_power=true runs native netlist diagnostics for missing global supplies and requires F5 to be stopped. Coordinates are sheet units (96 per inch)."""
        netlist = None
        if check_power:
            with server.host.lock:
                netlist, state = power_netlist(include_parameters)
        else:
            state = server.host.call("circuitStateWithPower", {"include_parameters": include_parameters})
        missing = [{"ref": part["ref"], **pin} for part in state["components"]
                   for pin in part.get("hidden_power_pins", ()) if pin["net"] is None]
        if missing:
            state["unassigned_hidden_power_pins"] = missing
        if netlist is not None:
            state["power_check"] = {"failed": bool(netlist.get("failed")), "diagnostics": netlist["diagnostics"]}
            for key in ("handles_invalidated", "handle_generation", "id_map", "unresolved_ids"):
                if key in netlist:
                    state[key] = netlist[key]
        if server.host.working in stages:
            state['stage_paths'] = dict(stages[server.host.working])
        return state

    server.server.remove_tool("native_check_netlist")

    @server.server.tool()
    @server.checked
    def native_check_netlist() -> dict:
        """Generate native SPICE and report missing or floating global supplies, including dependencies obtained from hidden pin mappings. Regenerating after topology changes can invalidate handles; use the returned state and id_map."""
        with server.host.lock:
            result, _ = power_netlist()
        return result

    server.server.remove_tool("native_check_layout")

    @server.server.tool()
    @server.checked
    def native_check_layout(review_image: bool = False) -> dict:
        """Check endpoints, collisions, overlaps, tight parallel tracks and clusters of crossings. For delivery use review_image=true to inspect a native PNG together with blockers and quality. Single-pin alignment hints identify parts that can be moved to remove lead bends."""
        from multisim_native_mcp.layout import check_layout, intersects
        from multisim_unified_mcp.wiring import (
            crossing_cluster_issues, label_move_hints, pin_alignment_hints, repeated_crossing_issues, wire_body_clearance_issues,
            wire_overlaps, wire_spacing_issues,
        )

        data = server.host.call("layoutWithPowerSymbols")
        result = check_layout(data["components"], data["wires"])
        warnings = distant_power_labels(data["components"], data["wires"], data["page"], intersects)
        warnings.extend(wire_overlaps(data["wires"]))
        warnings.extend(wire_spacing_issues(data["wires"]))
        warnings.extend(repeated_crossing_issues(data["wires"]))
        warnings.extend(crossing_cluster_issues(data["wires"]))
        crossings = {(issue['wire'], issue['component']) for issue in result['issues']
                     if issue['kind'] == 'wire_crosses_component'}
        warnings.extend(issue for issue in wire_body_clearance_issues(data['components'], data['wires'], intersects)
                        if (issue['wire'], issue['component']) not in crossings)
        from multisim_unified_mcp.drawing_review import score_sheet
        result["quality"] = score_sheet(data, result["issues"] + warnings)
        if result["quality"]["page"]["off_page"]:
            warnings.append(dict(kind="off_page", severity="warning", suggestion="native_auto_fit_page"))
        result["issues"].extend(warnings)
        result["warnings"] += len(warnings)
        result["passed"] = not result["issues"]
        result["label_move_hints"] = label_move_hints(
            {**data, "page": {"bounds": data["page"]}}, result["issues"], intersects
        )
        single_pin = {part['id'] for part in data['components'] if len(part['pins']) == 1 and not part.get('power_symbol')}
        result['pin_alignment_hints'] = pin_alignment_hints({**data, 'page': {'bounds': data['page']}}, single_pin)
        from multisim_unified_mcp.layout_workflow import checked_layout_issues, pin_approach_hints
        checks = checked_layout_issues(data, check_layout, intersects)
        hints = pin_approach_hints(data['wires'], checks)
        if hints:
            result['pin_approach_hints'] = hints[:5]
        blockers = sorted(set(result['quality']['blockers']) | {issue[0] for issue in checks})
        result['delivery'] = {'geometry_clear': not blockers, 'blockers': blockers,
                              'visual_review_required': True}
        from multisim_unified_mcp.layout_search import layout_review_action
        result.update(layout_review_action(result,review_image))
        if review_image:
            preview = export_schematic_image(server.host.export_image, None, False, 96, 1., None,
                                             True, 18, False, False)
            preview.structured_content = result
            return preview
        return result

    @server.server.tool()
    @server.checked
    def native_simplify_branches(wire_ids: list[str] | None = None, apply: bool = False,
                                 rebuild_network: bool = False) -> dict:
        """Preview factoring shared fan-out segments. Set rebuild_network=true and pass one wire ID to preview a new shared trunk for its full visible network. User-named wires are preserved. apply=true uses an undoable edit, verifies terminal groups, and does not save."""
        from multisim_unified_mcp.wiring import plan_shared_trunks, terminal_groups

        with server.host.lock:
            state = server.host.call("branchState")
            requested = None if wire_ids is None else set(wire_ids)
            if requested is not None:
                missing = requested - {wire["id"] for wire in state["wires"]}
                if missing:
                    raise ValueError(f"Unknown wire IDs: {', '.join(sorted(missing))}")
            if rebuild_network:
                from multisim_native_mcp.layout import check_layout, intersects
                from multisim_unified_mcp.network_routing import plan_network_trunk

                if requested is None or len(requested) != 1:
                    raise ValueError('Select one wire ID to rebuild its network')
                plan = plan_network_trunk(state, next(iter(requested)), intersects)
                operations = plan.pop('operations', [])
                if apply and operations:
                    before = server.host.call('layoutState')
                    result = apply_reviewed_layout(
                        server.host, (layout_identity(server.host, before), operations, terminal_groups(before['wires']), None),
                        check_layout, intersects, service.NativeEditError,
                    )
                    return {**plan, **result}
                return {**plan, 'applied': False}
            changes, operations = plan_shared_trunks(state, requested)
            applied = bool(apply and operations)
            if applied:
                server.host.edit_sequence([*operations, {"operation": "repair_wire_geometry"}], {})
                after = server.host.call("layoutState")
                if terminal_groups(state["wires"]) != terminal_groups(after["wires"]):
                    recovery = server.host.history("undo")
                    raise service.NativeEditError("Branch edit changed native terminal groups and was undone", recovery)
        return {"applied": applied, "changes": changes, "length_removed": sum(c["length_removed"] for c in changes),
                "bends_removed": sum(c["bends_removed"] for c in changes)}

    @server.server.tool()
    @server.checked
    def native_upright_labels(component_refs: list[str]) -> dict:
        """Correct reflected reference and value text without moving components, pins or wires. Existing label centers are kept. The change is undoable."""
        if not component_refs:
            return {"changed": []}
        result = server.host.batch([{"operation": "uprightLabels", "arguments": {"refs": component_refs}}])
        return result["results"][0]

    @server.server.tool()
    @server.checked
    def native_plan_parallel_trunk(load_pins: dict[str, str], trunk_y: int | None = None,
                                   reuse_existing: bool = False, apply: bool = False) -> dict:
        """Preview same-net vertical taps. reuse_existing replaces the selected single-feed branch with drops from an existing same-net span. Optional trunk_y selects the 9-unit sheet coordinate. With apply=true, apply the chosen plan in one undoable edit, verify native terminal groups, and leave saving to the caller."""
        from multisim_native_mcp.layout import intersects
        from multisim_unified_mcp.wiring import plan_parallel_trunk, terminal_groups

        host = server.host
        with host.lock:
            state = host.call("branchState")
            plan = plan_parallel_trunk(state, load_pins, intersects, trunk_y, reuse_existing)
            if not apply or "reason" in plan:
                return plan
            operations = plan.get("operations")
            if operations is None:
                operations = [{"operation":"move_junction", "arguments": move} for move in plan["junction_moves"]]
                operations.extend({"operation":"route_wire", "arguments": route} for route in plan["routes"])
            host.edit_sequence([*operations, {"operation":"repair_wire_geometry"}], {})
            if terminal_groups(state["wires"]) != terminal_groups(host.call("layoutState")["wires"]):
                recovery = host.history("undo")
                raise service.NativeEditError("Trunk edit changed native terminal groups and was undone", recovery)
            return {**plan, "applied": True}

    def local_preview_ok(state, routes, moves=None, junctions=None):
        from multisim_native_mcp.layout import check_layout, intersects
        from multisim_unified_mcp.wiring import preview_route_state
        after = preview_route_state(state, moves or {}, junctions or {}, routes)
        return local_change_ok(state, after, check_layout, intersects)

    server.server.remove_tool("native_auto_route_wire")

    @server.server.tool()
    @server.checked
    def native_auto_route_wire(wire_id: str, clearance: int = 9,
                               engine: Literal['native','obstacle'] = 'native') -> dict:
        """Repair one remaining detour. Keep the original if a reroute harms whole-sheet readability. Prefer native_plan_sheet_layout for multiple wires."""
        from multisim_native_mcp.layout import check_layout, intersects
        host = server.host
        with host.lock:
            state = host.call('layoutState')
            if engine == 'obstacle':
                plan = server.native_plan_wire_route(wire_id, clearance)
                if not local_preview_ok(state, [dict(wire_id=wire_id, points=plan['points'])]):
                    return dict(applied=False, reason='keep_existing_route', next_action='review_image')
                wire = host.edit('route', {'id':wire_id, 'points':plan['points']})
                result = {**plan, 'wire':wire, 'routing_engine':engine}
            else:
                result = host.edit('autoWire', {'id':wire_id})
            try:
                after = host.call('layoutState')
                if state['wires'] == after['wires']:
                    return dict(applied=False, reason='unchanged', next_action='review_image')
                if local_change_ok(state, after, check_layout, intersects):
                    return {**result, 'applied':True, 'next_action':'review_image'}
            except Exception as exc:
                raise service.NativeEditError(str(exc), host.history('undo')) from exc
            restored = host.history('undo')
            return dict(applied=False, reason='restored_original_route', handles_invalidated=True,
                        handle_generation=restored['handle_generation'], next_action='refresh_state')

    @server.server.tool()
    @server.checked
    def native_simplify_wiring(wire_ids: list[str] | None = None, apply: bool = False,
                               placement_refs: list[str] | None = None, include_obstacle_routes: bool = False) -> dict:
        """Preview clearer orthogonal routes with at least one grid step of symbol clearance except outward pin leads. Then prefer less overlap, fewer point contacts and bends, and shorter length. Preserve native endpoints and pin approach directions. Use include_obstacle_routes with explicit wire_ids to compare upstream routes. apply=true edits routes in one undoable batch."""
        from multisim_native_mcp.layout import intersects, plan_wire
        from multisim_unified_mcp.wiring import pin_alignment_hints, plan_shorter_wires

        with server.host.lock:
            state = server.host.call("layoutState")
            requested = None if wire_ids is None else set(wire_ids)
            if requested is not None:
                missing = requested - {wire["id"] for wire in state["wires"]}
                if missing:
                    raise ValueError(f"Unknown wire IDs: {', '.join(sorted(missing))}")
            extra_routes = {}
            if include_obstacle_routes:
                if not requested:
                    raise ValueError("Specify wire_ids when comparing obstacle routes")
                for wire in state["wires"]:
                    if wire["id"] not in requested:
                        continue
                    try:
                        points = plan_wire(state["components"], wire)["points"]
                    except ValueError:
                        continue
                    extra_routes[wire["id"]] = [[(point["x"], point["y"]) for point in points]]
            changes = plan_shorter_wires(state, intersects, requested, extra_routes)
            if changes and not local_preview_ok(state, changes):
                return dict(applied=False, changes=[], bends_removed=0, reason='keep_existing_routes',
                            next_action='review_image')
            placement = pin_alignment_hints(state, set(placement_refs)) if placement_refs else None
            applied = bool(apply and changes)
            if applied:
                server.host.batch([
                    {"operation": "route_wire", "arguments": {"wire_id": change["wire_id"], "points": change["points"]}}
                    for change in changes
                ], atomic=True)
        result = {"applied": applied, "changes": changes,
                  "bends_removed": sum(change["bends_before"] - change["bends_after"] for change in changes)}
        if placement is not None:
            result["alignment_hints"] = placement
        return result

    @server.server.tool()
    @server.checked
    def native_plan_local_routing(wire_ids: list[str] | None = None, component_refs: list[str] | None = None,
                                  apply: bool = False, include_neighbors: bool = False) -> dict:
        """Compare routes for 1–16 nearby wires, with all pins and junctions fixed. Select wire_ids or wires incident on component_refs. include_neighbors also considers wires that cross or run too close to the selection. Compare intersections, symbol and track spacing, bends and length. apply=true applies the best combination as an undoable batch without saving."""
        from multisim_native_mcp.layout import intersects
        from multisim_unified_mcp.sheet_routing import competing_wires, shared_channel_options
        from multisim_unified_mcp.wiring import plan_local_routing, repeated_crossing_issues, terminal_groups

        if bool(wire_ids) == bool(component_refs):
            raise ValueError("Select wire_ids or component_refs")
        host = server.host
        with host.lock:
            state = host.call("layoutState")
            if component_refs:
                requested = set(component_refs)
                unknown = requested - {part['ref'] for part in state['components']}
                if unknown:
                    raise ValueError(f"Unknown component references: {', '.join(sorted(unknown))}")
                selected = {wire['id'] for wire in state['wires'] if any(
                    wire[key].get('ref') in requested for key in ('source', 'target'))}
            else:
                selected = set(wire_ids or ())
            if len(selected) > 16:
                return dict(applied=False, alternatives=[], reason='scope_exceeds_16_wires',
                            next_action='global_layout', next_tool='native_plan_sheet_layout')
            if include_neighbors and 0 < len(selected) < 16:
                selected |= competing_wires(state, selected)
            if include_neighbors and 1 <= len(selected) <= 16 and selected <= {w['id'] for w in state['wires']}:
                result = plan_local_routing(state, intersects, selected,
                                            extra_routes=shared_channel_options(state, selected),
                                            preserve_parallel_spacing=True)
            else:
                result = plan_local_routing(state, intersects, selected)
                if result['baseline']['repeated_crossings'] and any(
                    selected.intersection(issue['wire_ids']) for issue in repeated_crossing_issues(state['wires'])
                ):
                    result = plan_local_routing(state, intersects, selected,
                                                extra_routes=shared_channel_options(state, selected),
                                                preserve_parallel_spacing=True)
            if include_neighbors:
                result['selected_wire_ids'] = sorted(selected)
            result['alternatives'] = [item for item in result['alternatives']
                                      if local_preview_ok(state, item['changes'])]
            if not result['alternatives']:
                return {**result, 'applied':False, 'reason':'keep_existing_routes', 'next_action':'review_image'}
            if not apply:
                return {**result, 'applied': False}
            host.batch([{'operation':'route_wire', 'arguments':change}
                        for change in result['alternatives'][0]['changes']], atomic=True)
            if terminal_groups(state['wires']) != terminal_groups(host.call('layoutState')['wires']):
                recovery = host.history('undo')
                raise service.NativeEditError('Local routing changed native terminal groups and was undone', recovery)
            return {**result, 'applied': True}

    @server.server.tool()
    @server.checked
    def native_preview_ordered_wiring(pairs: list[tuple[tuple[str,str], tuple[str,str]]],
                                      reserved_columns: list[int] | None = None,
                                      supply_load_pins: dict[str,str] | None = None) -> dict:
        """Preview 2–8 ordered horizontal pin pairs using separate vertical channels. Each pair is [[source_ref,pin],[target_ref,pin]]. Reserve columns for adjacent signals. Free pin pairs are connected, existing direct wires are rerouted. Optionally merge selected supply loads onto an existing same-net trunk in the same plan. Use native_apply_layout_plan to apply the returned plan_id."""
        from multisim_native_mcp.layout import intersects
        from multisim_unified_mcp.wiring import plan_ordered_wiring, plan_parallel_trunk, terminal_groups

        host = server.host
        with host.lock:
            state = host.call('layoutState')
            ordered = plan_ordered_wiring(state,pairs,intersects,reserved_columns or ())
            if 'reason' in ordered:
                return ordered
            supply = None
            operations = ordered.pop('operations')
            if supply_load_pins:
                supply = plan_parallel_trunk(host.call('branchState'),supply_load_pins,intersects,reuse_existing=True)
                if 'reason' in supply:
                    return {**ordered,'supply':supply,'reason':'Supply trunk has no feasible plan'}
                operations.extend(supply.pop('operations'))
            identity = layout_identity(host,state)
            expected = terminal_groups(state['wires'] + ordered.pop('new_links'))
            ident = register_layout_plan(layout_plans,identity,operations,expected)
            return {**ordered,'supply':supply,'plan_id':ident}

    @server.server.tool()
    @server.checked
    def native_apply_layout_plan(plan_id: str, image_prefix: str | None = None,
                                 region: dict[str,int] | None = None,
                                 recover_source_path: str | None = None) -> dict:
        """Apply one reviewed plan in its original session. After disconnect retry with the original plan_id and recover_source_path pointing to the same original in an empty session. Recoverable auto plans are regenerated and must match exactly. Review any replacement preview. An absolute image_prefix exports before/after PNGs. Does not save."""
        from multisim_native_mcp.layout import check_layout, intersects

        host = server.host
        with host.lock:
            recovered = False
            reopened = {}
            plan_id, token = layout_token(plan_id)
            if plan_id not in layout_plans:
                if not token or token[1] == session_id:
                    raise ValueError('Unknown, expired or consumed plan. Preview again in this same session.')
                if recover_source_path and not host.agent:
                    opened = native_open_copy(source_path=recover_source_path)
                    reopened['temporary_working_copy'] = opened['temporary_working_copy']
                if not host.agent or host.working not in managed_copies or not host.isolated:
                    return dict(applied=False, reason='session_ended', next_action='reopen_original',
                                next_tool='native_open_copy')
                if recover_source_path and (not host.source or Path(recover_source_path).resolve()!=Path(host.source).resolve()):
                    raise ValueError('Different source is active. No documents were switched or edited.')
                preview = native_plan_sheet_layout()
                fresh = preview.get('plan_id','')
                if not fresh.startswith(f'auto:{session_id}:{token[2]}:'):
                    return {**preview, **reopened, 'applied':False, 'recovery':'preview_changed'}
                plan_id = fresh
                recovered = True
            result = apply_reviewed_layout(host,layout_plans[plan_id],check_layout,intersects,
                                           service.NativeEditError,image_prefix,region)
            layout_plans.pop(plan_id)
            new_designs.discard(host.working)
            if recovered:
                result.update(reopened, recovered=True)
            return result

    @server.server.tool()
    @server.checked
    def native_plan_local_placement(movable_refs: list[str] | None = None, movable_junction_ids: list[str] | None = None,
                                    wire_ids: list[str] | None = None,
                                    candidates: dict[str, dict[str, tuple[int,int]]] | None = None,
                                    fixed_refs: list[str] | None = None) -> dict:
        """Preview joint placement and routing for 1–3 movable parts. Pass only wire_ids from a crowded crossing region to infer movable feeders and nearby junctions. fixed_refs locks parts in that mode. With explicit movable_refs, wire_ids can add stationary-end wires. For more than 16 affected wires, compare translated routes against the existing fixed drawing without searching fixed-position route combinations. Apply a reviewed candidate with native_apply_layout_plan."""
        from multisim_native_mcp.layout import check_layout, intersects, orthogonal_path
        from multisim_unified_mcp.sheet_layout import sheet_unit_references
        from multisim_unified_mcp.sheet_routing import crossing_placement_candidates, rank_crossing_placements
        from multisim_unified_mcp.wiring import plan_local_placement, terminal_groups

        host = server.host
        with host.lock:
            original = host.call('layoutState')
            state, component_ids = sheet_unit_references(original)
            inferred = movable_refs is None
            if inferred:
                if candidates is not None or movable_junction_ids is not None:
                    raise ValueError('Provide movable_refs with explicit moves or junctions')
                movable_refs, movable_junction_ids, candidates = crossing_placement_candidates(
                    state, set(wire_ids or ()), set(fixed_refs or ()))
                if not movable_refs:
                    return {'recommended': None, 'reason': 'No movable feeder fits the selected wire scope'}
            elif fixed_refs:
                raise ValueError('Use fixed_refs when inferring movable parts from wire_ids')
            result = plan_local_placement(state,intersects,orthogonal_path,movable_refs,movable_junction_ids or (),
                                          wire_ids or (),candidates,check_layout=check_layout)
            for item in [result['fixed'], *result['candidates']]:
                if 'routes' in item and not local_preview_ok(state, item['routes'], item.get('moves'),
                                                             item.get('junction_moves')):
                    item.pop('routes')
                    item.pop('metrics', None)
                    item['reason'] = 'keep_existing_routes'
                    if item.get('name') == result.get('recommended'):
                        result['recommended'] = None
            if inferred:
                result.update(movable_refs=movable_refs, movable_junction_ids=movable_junction_ids)
                rank_crossing_placements(state, result)
            identity = layout_identity(host,original)
            expected = terminal_groups(original['wires'])
            for candidate in [result['fixed'],*result['candidates']]:
                if 'routes' not in candidate:
                    continue
                operations = placement_operations(state, {**candidate, 'moves': candidate.get('moves', {})}, component_ids)
                candidate['plan_id'] = register_layout_plan(layout_plans,identity,operations,expected)
            return result

    @server.server.tool()
    @server.checked
    def native_plan_sheet_layout(blocks: dict[str, list[str]] | None = None, fixed_refs: list[str] | None = None,
                                 canvas: tuple[int, int] | None = None,
                                 supply_load_pins: dict[str, str] | None = None,
                                 planned_nets: dict[str, list[tuple[str, str]]] | None = None,
                                 wire_planned_nets: bool = False,
                                 replace_wire_ids: list[str] | None = None,
                                 auto_canvas: bool = True, optimize_power: bool = True,
                                 mode: Literal['auto', 'fast', 'balanced', 'quality'] = 'auto',
                                 budget_ms: int | None = None, include_details: bool = False,
                                 preview_image: bool = False) -> dict:
        """Adaptive pin clearance, global placement and local rerouting. Apply plan_id before disconnecting. Only reopen_same_source plans support recovery. Omit budget_ms for automatic timing. Geometry is [before, projected]. include_details=true returns candidates and paths. budget_ms=25..30000 is a soft limit. Use native_pin_table planning_ref. For new wiring pass planned_nets={name: [[ref,pin], ...]} driver first and wire_planned_nets=true. For rewiring also pass replace_wire_ids of obsolete wires only. Pins must then be free."""
        from multisim_native_mcp.layout import check_layout, intersects, orthogonal_path
        from multisim_unified_mcp.network_routing import planned_network_operations
        from multisim_unified_mcp.prewire_layout import plan_unwired_sheet
        from multisim_unified_mcp.sheet_layout import (
            infer_layout_blocks, plan_sheet_layout, sheet_canvas, sheet_unit_references,
        )
        from multisim_unified_mcp.wiring import plan_parallel_trunk, preview_route_state, terminal_groups

        host = server.host
        with host.lock:
            if wire_planned_nets and not planned_nets:
                raise ValueError('wire_planned_nets requires planned_nets')
            if replace_wire_ids and not wire_planned_nets:
                raise ValueError('replace_wire_ids requires planned_nets and wire_planned_nets=true')
            recoverable = (host.isolated and host.working in managed_copies and host.source
                           and not host.undo_stack and blocks is None and not fixed_refs and canvas is None
                           and auto_canvas and optimize_power and budget_ms is None
                           and planned_nets is None and not supply_load_pins)
            original = host.call('layoutState')
            state, component_ids = sheet_unit_references(original)
            removals = []
            if replace_wire_ids:
                state, removals = preview_wire_replacements(state, replace_wire_ids)
            from multisim_unified_mcp.drawing_review import fit_page
            if canvas is None and auto_canvas:
                sizing = fit_page(state)
                if any(sizing['shift_required']):
                    raise ValueError(f"Move left/top overflow onto the sheet first: {sizing['shift_required']}")
                canvas = tuple(sizing['canvas'])
            # Keep explicit constraints across pin clearance. Re-infer only automatic blocks.
            replan = {key: value for key, value in (
                ('blocks', blocks), ('fixed_refs', fixed_refs), ('budget_ms', budget_ms),
                ('auto_canvas', False if not auto_canvas else None),
                ('optimize_power', False if not optimize_power else None),
            ) if value is not None}
            inferred = blocks is None
            if inferred:
                blocks, power_refs = infer_layout_blocks(state)
                if optimize_power:
                    for ref in sorted(power_refs):
                        blocks.setdefault('supply:' + ref, [ref])
                else:
                    fixed_refs = sorted(set(fixed_refs or ()) | set(power_refs))
            elif not optimize_power:
                _, power_refs = infer_layout_blocks(state)
                fixed_refs = sorted(set(fixed_refs or ()) | set(power_refs))
            from multisim_unified_mcp.layout_search import (
                SearchBudget, after_sheet_apply, concise_plan, orient, sheet_feedback,
            )
            budget = SearchBudget(mode, budget_ms, state, planned_nets)
            if (planned_nets is None and not supply_load_pins
                    and budget.before['pin_edge_links']):
                named = set(host.call('namedWireIds')['ids'])
                state = {**state, 'wires': [dict(w,user_named=w['id'] in named) for w in state['wires']]}
            if planned_nets is not None:
                if supply_load_pins is not None:
                    raise ValueError('Use planned_nets for free pins and supply_load_pins for an existing rail')
                expanded, resize = sheet_canvas(state, canvas)
                refs = {ref for members in blocks.values() for ref in members}
                if (refs | set(fixed_refs or ())) - {part['ref'] for part in state['components']}:
                    raise ValueError('Use unambiguous component references from the active sheet')
                result = plan_unwired_sheet(expanded, planned_nets, refs - set(fixed_refs or ()), intersects,
                                            orthogonal_path, check_layout, blocks=blocks, replacing=bool(removals), budget=budget)
            else:
                result, resize = plan_sheet_layout(state, blocks, fixed_refs or (), canvas, intersects,
                                                   orthogonal_path, check_layout, budget=budget,
                                                   expand_banks=not supply_load_pins)
            if resize and not result['ranked'] and not planned_nets and not supply_load_pins:
                result['candidates'].append(dict(name='resize_only', moves={}, routes=[]))
                result['ranked'].append('resize_only')
            result.update(blocks=blocks, fixed_refs=fixed_refs or [], blocks_inferred=inferred)
            if removals:
                result['replaced_wire_ids'] = replace_wire_ids
            candidates = {candidate['name']: candidate for candidate in result['candidates']}
            branch_state = sheet_unit_references(host.call('branchState'))[0] if supply_load_pins else None
            for name in result['ranked']:
                candidate = candidates[name]
                operations = [*removals, *placement_operations(state, candidate, component_ids),
                              *candidate.pop('bank_edits', ())]
                if resize:
                    operations.insert(0, resize)
                if branch_state is not None:
                    projected = preview_route_state(orient(branch_state, candidate.get('transforms')), candidate['moves'],
                                                    candidate.get('junction_moves', {}), candidate['routes'])
                    supply = plan_parallel_trunk(projected, supply_load_pins, intersects, reuse_existing=True)
                    if 'reason' in supply:
                        candidate['supply'] = supply
                        continue
                    operations.extend(supply.pop('operations'))
                    candidate['supply'] = supply
                expected = terminal_groups(state['wires'])
                if wire_planned_nets:
                    projected = preview_route_state(orient(expanded, candidate.get('transforms')), candidate['moves'], {}, candidate['routes'])
                    try:
                        wiring, new_groups = planned_network_operations(projected, candidate['planned_routes'])
                    except ValueError as exc:
                        candidate['wiring_reason'] = str(exc)
                        continue
                    operations.extend(wiring)
                    expected |= new_groups
                    candidate['planned_net_count'] = len(new_groups)
                    candidate['planned_native_junctions'] = sum(edit['operation'] == 'split_wire' for edit in wiring)
                result['after_apply'] = after_sheet_apply(
                    candidate, wire_planned_nets=wire_planned_nets,
                    placement_only=planned_nets is not None and not wire_planned_nets)
                if result['after_apply']['next_action'] == 'global_layout':
                    result['after_apply']['next_arguments'] = replan
                prefix = ''
                if recoverable:
                    digest = review_digest(host.source, host.source_hash, original, operations)
                    prefix = f'auto:{session_id}:{digest}:'
                candidate['plan_id'] = register_layout_plan(
                    layout_plans, layout_identity(host, original), operations, expected, result['after_apply'],
                    prefix=prefix)
                result['plan_scope'] = 'reopen_same_source' if prefix else 'same_session'
                if prefix:
                    result['recover_source_path'] = str(host.source)
                result['plan_id'] = candidate['plan_id']
                result['recommended'] = name
                break
            else:
                result['recommended'] = None
            result['search'] = budget.report()
            if include_details:
                result.update(sheet_feedback(result, wiring_requested=budget.new_nets or bool(supply_load_pins)))
            else:
                result = concise_plan(result, budget, supply_requested=bool(supply_load_pins))
            if preview_image and result.get('plan_id'):
                from multisim_unified_mcp.layout_preview import projected_image
                if supply_load_pins:
                    result['preview_unavailable'] = 'Supply trunk edits need native rendering'
                    return result
                view = budget.projection or preview_route_state(
                    orient(state, candidate.get('transforms')), candidate['moves'],
                    candidate.get('junction_moves', {}), candidate['routes'])
                if wire_planned_nets:
                    view = dict(view,wires=[*view['wires'],*candidate['planned_routes']])
                return projected_image(view,original,result)
            return result

    @server.server.tool()
    @server.checked
    def native_plan_component_group(component_refs: list[str], axis: Literal['column', 'row'] = 'column',
                                    spacing: int | None = None) -> dict:
        """Preview aligned, evenly spaced parts in existing visual order. Apply selected component_moves with native_edit_batch, reroute affected wires, then call again for common collision-free reference/value label positions. Spacing is a grid multiple in sheet units, inferred from the group by default. Read-only."""
        from multisim_native_mcp.layout import intersects
        from multisim_unified_mcp.wiring import plan_component_group

        state = server.host.call("circuitState")
        return plan_component_group(state, set(component_refs), axis, intersects, spacing)

    @server.server.tool()
    @server.checked
    def native_compare_placements(candidates: dict[str, dict[str, tuple[int, int]]] | None = None,
                                  component_refs: list[str] | None = None) -> dict:
        """Compare named placement plans or generate layouts for a selected parallel fan-out block. Use component_refs alone for automatic plans connecting two horizontal stages with repeated vertical taps. Each lane reserves a separate track. With explicit candidates, keys are component references or junction IDs and offsets are 9-unit grid steps. Pass component_refs to include module-only metrics. Read-only. Apply reviewed moves and routes through native_edit_batch."""
        from multisim_native_mcp.layout import check_layout, intersects, orthogonal_path
        from multisim_unified_mcp.wiring import compare_placements, module_placement_proposals

        if not candidates and not component_refs:
            raise ValueError("Provide named placement candidates or select module components")
        state = server.host.call("circuitState")
        if candidates:
            proposals = [{"name": name, "moves": moves} for name, moves in candidates.items()]
            return compare_placements(state, proposals, intersects, orthogonal_path, component_refs)
        proposals, lanes = module_placement_proposals(state, set(component_refs))
        result = compare_placements(state, proposals, intersects, orthogonal_path, component_refs, check_layout)
        result["detected_lanes"] = lanes
        if not lanes:
            result["reason"] = "No repeated three-way branches connecting two horizontal stages and vertical taps"
        return result

    @server.server.tool()
    @server.checked
    def native_build_circuit(parts: list[dict], nets: dict[str,list[tuple[str,str]]]) -> dict:
        """Build a blank native_create_circuit sheet. parts=[{ref,name,...place options}] without coordinates. nets={name:[[ref,pin],...]} driver first. 74LS00N A/B/Y auto-pack. Auto-assigns switch keys and checks pin groups."""
        from multisim_unified_mcp.design_flow import build_design
        host = server.host
        with host.lock:
            if not host.owned or host.working not in managed_copies:
                raise ValueError('Start with native_create_circuit without output_path')
            return build_design(host,parts,nets,native_plan_sheet_layout,native_apply_layout_plan,stage)

    @server.server.tool()
    @server.checked
    def native_place_instrument(kind: Literal['XLV','XSC'], x: int, y: int) -> dict:
        """Place the actual XLV speaker or XSC oscilloscope at sheet center coordinates x,y on a managed scratch copy. Returns reference and pins for wiring."""
        from multisim_unified_mcp.instrument_panel import place_instrument
        host = server.host
        with host.lock:
            if host.working not in managed_copies:
                raise ValueError('Use a managed scratch copy')
            require_native_profile(runtime_status)
            result = place_instrument(host,kind,x,y)
            result['stage_path'] = stage('instrument')
            return result

    @server.server.tool()
    @server.checked
    def native_handoff_context() -> dict:
        """Read the current document identity for a gateway handoff."""
        host = server.host
        return {**host.document_context(), "project_path": host.call("inspect")["projectPath"]}

    @cache
    def logic_profile_matches():
        try:
            return (server.host.runtime_status()["compatible"]
                    and bridge.sha256(bridge.INSTALL / "interact.dll") == INTERACT_SHA256)
        except OSError:
            return False

    def require_logic_profile():
        if not logic_profile_matches():
            raise RuntimeError("Logic I/O requires the tested Multisim 14.3.1500.0 runtime and interact.dll")

    @server.server.tool()
    @server.checked
    def native_logic_profile_status() -> dict:
        """Check the pinned interactive-logic build profile without opening a document."""
        return {"compatible": logic_profile_matches()}

    @server.server.tool()
    @server.checked
    def native_set_logic_input(component_ref: str, state: Literal[0, 1]) -> dict:
        """Set a stock INTERACTIVE_DIGITAL_CONSTANT during a running F5 simulation."""
        require_logic_profile()
        return server.host.call("setLogicInput", {"ref": component_ref, "state": state})

    @server.server.tool()
    @server.checked
    def native_read_logic_indicators(component_refs: list[str]) -> dict:
        """Read the actual illuminated state of stock red, green, blue and orange PROBE_DIG indicators in F5."""
        require_logic_profile()
        return server.host.call("readLogicIndicators", {"refs": component_refs})

    @server.server.tool()
    @server.checked
    def native_f5_logic_snapshot(
        input_refs: list[str], changes: dict[str, Literal[0, 1]], indicator_refs: list[str],
    ) -> dict:
        """Read or set F5 logic inputs and take a same-dispatch clock and output snapshot."""
        require_logic_profile()
        return server.host.call("f5LogicSnapshot", {
            "input_refs": input_refs, "changes": changes, "indicator_refs": indicator_refs,
        })

    from multisim_unified_mcp.lab_tools import install_lab_tools, pin_display
    install_lab_tools(server, require_logic_profile, layout_plans, layout_identity, register_layout_plan, managed_copies)
    server.server.call_tool = guard_editor_tool_calls(server.host, server.server.call_tool, managed=managed_copies)
    try:
        server.main()
    finally:
        # The upstream server closes its editor on EOF. Only remove an abandoned
        # managed duplicate if its bytes still match the original source.
        host = server.host
        if (host.owned and host.isolated and host.working in managed_copies and not host.process
                and host.working.is_file() and host.source and host.source.is_file()):
            from filecmp import cmp
            if cmp(host.working, host.source, shallow=False):
                discard_managed_copy(host.working, managed_copies)


if __name__ == "__main__":
    import sys

    # The gateway starts this script in the isolated Native Python environment.
    # Resolve our sibling modules without shadowing the Native environment's
    # dependencies with the gateway's (potentially 64-bit) site-packages.
    sys.path.append(str(Path(__file__).resolve().parent.parent))
    main()
