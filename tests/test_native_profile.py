import asyncio
from os import environ
from pathlib import Path
from shutil import copyfile
from subprocess import run
import sys
from tempfile import TemporaryDirectory
from unittest import IsolatedAsyncioTestCase, TestCase
from unittest.mock import AsyncMock, MagicMock, Mock, patch

from multisim_unified_mcp import native_worker
from multisim_unified_mcp.native_worker import (
    EditorFrida, distant_power_labels, missing_global_supplies, render_bitmap, reuse_editor_views,
)


class NativeWorkerStartupTest(TestCase):
    def test_owned_editor_is_shown_without_taking_focus(self):
        host = Mock(owned=True)
        host.agent.exports_sync.identity.return_value = {"hwnd": "0x1234"}
        with patch.object(native_worker.ctypes, "WinDLL", create=True) as library:
            native_worker.show_owned_editor(host)

        library.assert_called_once_with("user32")
        library.return_value.ShowWindowAsync.assert_called_once_with(0x1234, 4)

    def test_attached_editor_keeps_its_window_state(self):
        host = Mock(owned=False)
        with patch.object(native_worker.ctypes, "WinDLL", create=True) as library:
            native_worker.show_owned_editor(host)

        host.agent.exports_sync.identity.assert_not_called()
        library.assert_not_called()

    def test_gateway_site_packages_do_not_override_native_dependencies(self):
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            native_site = root / "native-site"
            gateway_site = root / "gateway-site"
            worker = gateway_site / "multisim_unified_mcp" / "native_worker.py"
            worker.parent.mkdir(parents=True)
            native_site.mkdir()
            copyfile(native_worker.__file__, worker)
            (native_site / "frida.py").write_text("raise SystemExit(23)", encoding="utf-8")
            (gateway_site / "frida.py").write_text("raise SystemExit(24)", encoding="utf-8")

            process = run(
                [sys.executable, str(worker)], cwd=root,
                env={**environ, "PYTHONPATH": str(native_site)},
                capture_output=True, text=True, timeout=10,
            )
            self.assertEqual(process.returncode, 23, process.stderr)


class NativeDialogTest(IsolatedAsyncioTestCase):
    async def test_existing_dialog_prevents_dispatch(self):
        call = AsyncMock()
        guarded = native_worker.guard_editor_tool_calls(Mock(process=Mock(pid=123)), call)
        with patch.object(native_worker, "blocking_editor_dialog", return_value="Save changes?") as scan:
            result = await guarded("native_save_copy", {})
        scan.assert_called_once_with(123)
        call.assert_not_awaited()
        self.assertTrue(result.is_error)
        self.assertEqual(result.structured_content["code"], "native_dialog")
        self.assertEqual(result.structured_content["dialog_title"], "Save changes?")
        self.assertFalse(result.structured_content["in_flight"])

    async def test_dialog_during_write_returns_promptly_without_repeating_the_write(self):
        release = asyncio.Event()
        dialog = None

        async def call(name, arguments, context):
            nonlocal dialog
            if name == "native_save_copy":
                dialog = "Overwrite?"
                await release.wait()
            return name

        upstream = AsyncMock(side_effect=call)
        guarded = native_worker.guard_editor_tool_calls(Mock(process=Mock(pid=123)), upstream, poll_interval=0.01)
        with patch.object(native_worker, "blocking_editor_dialog", side_effect=lambda _: dialog):
            result = await asyncio.wait_for(guarded("native_save_copy", {}), timeout=1)
            self.assertTrue(result.structured_content["in_flight"])
            self.assertEqual(result.structured_content["code"], "native_dialog")
            dialog = None
            blocked = await guarded("native_save_copy", {})
            self.assertEqual(blocked.structured_content["code"], "native_operation_pending")
            upstream.assert_awaited_once()
            self.assertEqual(await guarded("native_runtime_status", {}), "native_runtime_status")
            release.set()
            await asyncio.sleep(0)
            self.assertEqual(await guarded("native_get_circuit_state", {}), "native_get_circuit_state")


class WorkingOutputTest(TestCase):
    def test_omitted_output_is_managed_and_discard_removes_only_the_copy(self):
        with TemporaryDirectory() as directory:
            folder = Path(directory).resolve() / "scratch"
            folder.mkdir()
            managed = set()

            def open_document(path):
                Path(path).write_bytes(b"working")
                return {"working_path": path}

            with patch.object(native_worker, "mkdtemp", return_value=str(folder)):
                opened = native_worker.open_with_output(open_document, None, managed)
            path = Path(opened["temporary_working_copy"])
            self.assertEqual(path.parent, folder)
            self.assertEqual(path, Path(opened["working_path"]))
            final = folder / "final.png"
            final.write_bytes(b"final")
            self.assertTrue(native_worker.discard_managed_copy(path, managed))
            self.assertFalse(path.exists())
            self.assertTrue(final.exists())

    def test_save_restores_only_same_comparison_document(self):
        with TemporaryDirectory() as directory:
            scratch = Path(directory).resolve() / 'working.ms14'
            saved = scratch.with_name('out.ms14')
            project = dict(id='same',selected=True,path=str(scratch))
            host = Mock(isolated=True, working=scratch)
            def call(method,args=None):
                if method == 'projects':
                    return dict(projects=[project.copy()])
                if method == 'inspect':
                    return dict(projectPath=project['path'])
                self.assertEqual(method,'setProjectPath')
                project.update(path=args['path'])
                return True
            host.call.side_effect = call
            host.save_copy.side_effect = lambda *a: project.update(path=str(saved))
            native_worker.save_comparison(host,str(saved),False,False,True)
            self.assertEqual(project['path'],str(scratch))
            host.save_copy.side_effect = lambda *a: project.update(path=str(saved),id='another')
            with self.assertRaisesRegex(RuntimeError,'selection changed'):
                native_worker.save_comparison(host,str(saved),False,False,True)
            self.assertEqual(project['path'],str(saved))

    def test_explicit_output_keeps_existing_path_and_ownership(self):
        open_document = Mock(return_value={"working_path": "output.ms14"})
        managed = set()
        opened = native_worker.open_with_output(open_document, "output.ms14", managed)
        open_document.assert_called_once_with("output.ms14")
        self.assertNotIn("temporary_working_copy", opened)
        self.assertFalse(native_worker.discard_managed_copy(Path("output.ms14"), managed))


class NativeProfileTest(TestCase):
    def setUp(self):
        self.install = Path("verified-install").resolve()
        self.image = str(self.install / "multisim.exe")
        self.frida = Mock()
        self.runtime_status = Mock(return_value={"available": True, "compatible": True})
        self.editor = EditorFrida(self.frida, self.install, self.runtime_status)

    def test_verified_install_can_attach(self):
        with patch("multisim_unified_mcp.native_worker.multisim_processes", return_value={7: (None, self.image)}):
            self.assertIs(self.editor.attach(7), self.frida.attach.return_value)
        self.frida.attach.assert_called_once_with(7)

    def test_incompatible_installed_modules_block_attach(self):
        self.runtime_status.return_value["compatible"] = False
        with patch("multisim_unified_mcp.native_worker.multisim_processes", return_value={7: (None, self.image)}):
            with self.assertRaisesRegex(RuntimeError, "module fingerprints"):
                self.editor.attach(7)
        self.frida.attach.assert_not_called()

    def test_unidentified_or_different_process_blocks_attach(self):
        for image in (None, str(self.install.parent / "other-install" / "multisim.exe")):
            with self.subTest(image=image):
                with patch("multisim_unified_mcp.native_worker.multisim_processes", return_value={7: (None, image)}):
                    with self.assertRaisesRegex(RuntimeError, "configured Multisim executable"):
                        self.editor.attach(7)
                self.frida.attach.assert_not_called()


class BitmapExportTest(TestCase):
    def setUp(self):
        self.args = {
            "path": "capture.bmp", "render_scale": 1.5, "show_frame": False, "show_grid": False,
            "region": {"left": -20, "top": 40, "right": 200, "bottom": 120},
        }
        self.bounds = {"left": 40, "top": 50, "right": 100, "bottom": 80}
        self.call = Mock(side_effect=[{"content_bounds": self.bounds}, {"ready": True}])

    def test_crops_native_pixels_at_original_origin(self):
        image = MagicMock()
        bitmap = image.open.return_value.__enter__.return_value
        bitmap.width, bitmap.height = 300, 180
        with patch.dict("sys.modules", {"PIL": Mock(Image=image)}):
            result = render_bitmap(self.call, "exportInteractiveImage", self.args)
        operation, render_args = self.call.call_args.args
        self.assertEqual(operation, "exportInteractiveImage")
        self.assertEqual(render_args["region"], {"left": 0, "top": 0, "right": 200, "bottom": 120})
        self.assertEqual(result["region"], self.args["region"])
        self.assertEqual((result["width"], result["height"]), (330, 120))
        bitmap.crop.assert_called_once_with((51, 66, 159, 129))
        image.new.return_value.paste.assert_called_once_with(bitmap.crop.return_value, (81, 6))

    def test_preserves_native_rendering_for_actual_off_sheet_content(self):
        self.bounds["left"] = -10
        render_bitmap(self.call, "exportImage", self.args)
        self.call.assert_called_with("exportImage", self.args)

    def test_waiting_for_live_frame_does_not_read_bitmap(self):
        waiting = {"ready": False, "state": 1}
        self.call.side_effect = [{"content_bounds": self.bounds}, waiting]
        self.assertIs(render_bitmap(self.call, "exportInteractiveImage", self.args), waiting)

    def test_inline_preview_fits_content_and_removes_rendered_file(self):
        def export(path, *_):
            Path(path).write_bytes(b"\x89PNG\r\n\x1a\n")
            return {"path": path, "width": 1, "height": 1}

        exporter = Mock(side_effect=export)
        result = native_worker.export_schematic_image(
            exporter, None, False, 96, 1.0, None, None, 18, False, False,
        )
        path, _, _, _, _, fit_content, *_ = exporter.call_args.args
        self.assertTrue(fit_content)
        self.assertFalse(Path(path).exists())
        self.assertEqual(result.structured_content, {"width": 1, "height": 1})
        self.assertEqual(result.content[0].data, "iVBORw0KGgo=")

    def test_existing_image_export_keeps_path_and_default_crop(self):
        exporter = Mock(return_value={"path": "export.png"})
        result = native_worker.export_schematic_image(
            exporter, "export.png", False, 96, 1.0, None, None, 18, False, False,
        )
        exporter.assert_called_once_with("export.png", False, 96, 1.0, None, False, 18, False, False)
        self.assertEqual(result, exporter.return_value)


class PowerLabelLayoutTest(TestCase):
    def setUp(self):
        self.page = {"left": 0, "top": 0, "right": 1000, "bottom": 800}
        self.body = {"left": 504, "top": 450, "right": 522, "bottom": 468}
        self.label = {"id": "label", "kind": "reference", "text": "0",
                      "bounds": {"left": 459, "top": 405, "right": 470, "bottom": 421}}
        self.symbol = {"id": "symbol", "ref": "0", "body_bounds": self.body,
                       "labels": [self.label], "power_symbol": True}

    def test_reports_the_displaced_ground_label_and_a_repair(self):
        result = distant_power_labels([self.symbol], [], self.page, Mock(return_value=False))
        self.assertEqual(len(result), 1)
        self.assertEqual(result[0]["kind"], "distant_power_label")
        self.assertEqual(result[0]["suggested_arguments"],
                         {"component_ref": "symbol", "kind": "reference", "x": 534, "y": 459})

    def test_ignores_non_power_labels_and_nearby_power_labels(self):
        regular_part = {**self.symbol, "power_symbol": False}
        nearby_label = {**self.label, "bounds": {"left": 528, "top": 450, "right": 539, "bottom": 466}}
        nearby_power = {**self.symbol, "labels": [nearby_label]}
        self.assertEqual(distant_power_labels([regular_part, nearby_power], [], self.page, Mock()), [])

    def test_suggestion_avoids_crossing_a_wire(self):
        wire = {"points": [{"x": 530, "y": 440}, {"x": 530, "y": 480}]}
        intersects = Mock(side_effect=[True, False])
        result = distant_power_labels([self.symbol], [wire], self.page, intersects)
        self.assertEqual(result[0]["suggested_arguments"]["x"], 492)


class HiddenPowerCheckTest(TestCase):
    def setUp(self):
        self.parts = [{"ref": "U1", "hidden_power_pins": [
            {"name": "GND", "number": "8", "net": "0"},
            {"name": "VCC", "number": "16", "net": "vcc"},
        ]}]
        self.bridge = ["xU1.2C3", "VCC", "dU1.2C3", "U1_OPEN_VCC", "U1_OPEN_GND", "TTL_LSRCV__NON__2"]

    def test_bridge_does_not_supply_the_hidden_pin(self):
        diagnostic, = missing_global_supplies(self.parts, [self.bridge], [])
        self.assertEqual(diagnostic["node"], "VCC")
        self.assertEqual(diagnostic["components"], [{"ref": "U1", "pin": "16", "name": "VCC"}])

    def test_native_source_and_existing_diagnostics_are_respected(self):
        source = ["VCCVCC", "VCC", "0", "dc", "5"]
        self.assertEqual(missing_global_supplies(self.parts, [self.bridge, source], []), [])
        self.assertEqual(missing_global_supplies(self.parts, [self.bridge], [{"node": "vcc"}]), [])


class EditorViewReuseTest(TestCase):
    def test_reuses_activation_without_changing_sheet_selection(self):
        source = (
            "const view=method('DrwEngine.dll','?ShowSheet@CProject@@','pointer',"
            "['pointer','uint8','uint8'],'mscdecl')(treeInstance(),0,1);\n"
            "for(const sheet of sheets){selectSheet({index:sheet.index});"
            "states.push({sheet_index:sheet.index,...circuitState(args)});}\n"
            "activateSheet();"
        )
        patched = reuse_editor_views(source)
        self.assertIn("diagram().candidates.filter(s=>/CSCH_CAPSubSheet/.test(s.name)).length===1?1:0,1)", patched)
        self.assertIn("selectSheet({index:sheet.index})", patched)
        self.assertTrue(patched.endswith("activateSheet();"))
