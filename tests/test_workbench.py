"""Offline workbench contracts. Run: python -B tests/test_workbench.py.

Uses fake engine tools and temporary files; never connects to OpticStudio.
"""
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
import asyncio
import http.client
import inspect
import json
import math
import os
from pathlib import Path
import sys
import tempfile
import threading
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from core.workbench_client import WorkbenchClient, route_tool_aliases
from core.workbench_engine import EngineWorker
from core.workbench_snapshot import build_layout, capture_snapshot, json_safe, minimum_surface_gap, native_layout_issues, sag
from tests._v2_test_server import TestWorkbenchV2Server, write_test_service_file

ROOT = Path(__file__).resolve().parents[1]


def surface(index, radius=0., thickness=0., material="", half=5., **extra):
    return dict(index=index, radius=radius, thickness=thickness, material=material,
                semi_diameter=half, conic=0., type="Standard", is_stop=False, **extra)


def model():
    return {"units": "mm", "system_mode": "Sequential", "surfaces": [
        surface(0, math.inf, math.inf, half=math.inf),
        surface(1, 20., 4., "N-BK7", is_test=True),
        surface(2, -20., 30.), surface(3, math.inf, math.inf, half=2.)]}


def two_lenses(air_gap=.1):
    return {"units": "mm", "system_mode": "Sequential", "surfaces": [
        surface(0, math.inf, math.inf, half=math.inf),
        surface(1, 0., 2., "N-BK7"), surface(2, 20., air_gap, "AIR"),
        surface(3, -20., 2., "N-BK7"), surface(4, 0., 30., "AIR"),
        surface(5, math.inf, math.inf, half=2.)]}


class GeometryTests(unittest.TestCase):
    def test_spherical_sag_matches_circle_and_sign(self):
        for radius in (20., -20.):
            for height in (0., 2., -5.):
                expected = math.copysign(abs(radius) - math.sqrt(radius ** 2 - height ** 2), radius)
                self.assertAlmostEqual(sag(radius, 0., height), expected, places=12)

    def test_planes_and_parabola(self):
        self.assertEqual(sag(0., 0., 100.), 0.)
        self.assertEqual(sag(math.inf, 0., 100.), 0.)
        self.assertEqual(sag(20., -1., 4.), .4)

    def test_invalid_sag_is_rejected(self):
        for values in ((2., 0., 3.), (math.nan, 0., 1.), (2., math.nan, 1.)):
            with self.subTest(values=values), self.assertRaises(ValueError):
                sag(*values)

    def test_out_of_domain_surfaces_report_each_index_and_preserve_prescription(self):
        data = model()
        data["surfaces"][1].update(radius=-1.8205879295825702, semi_diameter=7.5)
        data["surfaces"][2].update(radius=-6.089717157889521, semi_diameter=7.5)
        original = deepcopy(data)
        layout = build_layout(data)
        self.assertEqual(layout["status"], "unsupported")
        self.assertEqual(len(layout["issues"]), 2)
        self.assertIn("S1", layout["issues"][0])
        self.assertIn("-1.82059 mm", layout["issues"][0])
        self.assertIn("S2", layout["issues"][1])
        self.assertIn("7.5 mm", layout["issues"][1])
        self.assertEqual(layout["surfaces"], [])
        self.assertEqual(layout["elements"], [])
        self.assertEqual(data, original)

    def test_object_infinity_not_used_as_internal_distance(self):
        layout = build_layout(model())
        self.assertEqual(layout["status"], "ready")
        self.assertEqual([s["vertex_z"] for s in layout["surfaces"]], [0., 4., 34.])
        self.assertEqual([s["index"] for s in layout["surfaces"]], [1, 2, 3])
        self.assertEqual(layout["surfaces"][-1]["points"][0], [34., -2.])
        self.assertEqual(layout["rays"], [])

    def test_glass_uses_both_real_curves(self):
        layout = build_layout(model())
        element, = layout["elements"]
        self.assertEqual((element["front"], element["back"]), (1, 2))
        self.assertEqual(element["points"][:97], layout["surfaces"][0]["points"])
        self.assertEqual(element["points"][97:], list(reversed(layout["surfaces"][1]["points"])))

    def test_curved_image_uses_native_sag(self):
        data = model()
        data["surfaces"][-1]["radius"] = 10.
        image = build_layout(data)["surfaces"][-1]
        self.assertAlmostEqual(image["points"][0][0], 34. + sag(10., 0., 2.))

    def test_invalid_or_unsupported_layout_never_leaves_partial_shapes(self):
        for update in ({"type": "CoordinateBreak"}, {"type": "EvenAsphere"}, {"material": "MIRROR"},
                       {"thickness": -1.}, {"thickness": math.inf}, {"semi_diameter": 0.},
                       {"radius": 2.}, {"thickness": .1}):
            data = model()
            data["surfaces"][1].update(update)
            layout = build_layout(data)
            with self.subTest(update=update):
                self.assertEqual(layout["status"], "unsupported")
                self.assertTrue(layout["issues"])
                self.assertEqual(layout["surfaces"], [])
                self.assertEqual(layout["elements"], [])

    def test_native_units_and_nonsequential_rejection(self):
        data = model()
        data["units"] = "in"
        self.assertEqual(build_layout(data)["surfaces"][-1]["vertex_z"], 34.)
        self.assertEqual(build_layout(data)["units"], "in")
        data["system_mode"] = "NonSequential"
        self.assertEqual(build_layout(data)["status"], "unsupported")

    def test_air_gap_collision_is_rejected_without_changing_prescription(self):
        # Independent spherical-circle sag: both glass layers have positive
        # thickness, but their shared air clearance is negative at y=5 mm.
        expected = .1 - 2 * (20 - math.sqrt(20 ** 2 - 5 ** 2))
        self.assertAlmostEqual(expected, -1.170166537925831, places=12)
        for unit, scale in (("mm", 1.), ("m", .001)):
            data = two_lenses()
            data["units"] = unit
            for row in data["surfaces"]:
                for key in ("radius", "thickness", "semi_diameter"):
                    row[key] *= scale
            original = deepcopy(data)
            layout = build_layout(data)
            with self.subTest(unit=unit):
                self.assertEqual(layout["status"], "unsupported")
                self.assertIn("S2 与 S3", layout["issues"][0])
                self.assertIn("空气", layout["issues"][0])
                self.assertEqual(layout["surfaces"], [])
                self.assertEqual(layout["elements"], [])
                self.assertEqual(data, original)

    def test_positive_air_clearance_and_unequal_apertures_remain_supported(self):
        self.assertGreater(2 - 2 * (20 - math.sqrt(20 ** 2 - 5 ** 2)), 0.)
        self.assertEqual(len(build_layout(two_lenses(2.))["elements"]), 2)
        for first_half, second_half in ((1., 5.), (5., 1.)):
            data = two_lenses()
            data["surfaces"][2]["semi_diameter"] = first_half
            data["surfaces"][3]["semi_diameter"] = second_half
            # The common clear aperture has y <= 1 mm; no edge collision there.
            self.assertGreater(.1 - 2 * (20 - math.sqrt(20 ** 2 - 1 ** 2)), 0.)
            self.assertEqual(build_layout(data)["status"], "ready")

    def test_conic_interior_collision_between_drawing_samples_is_rejected(self):
        data = two_lenses(.00625 - 1e-8)
        front, back = data["surfaces"][2:4]
        front["conic"] = -1.
        back.update(radius=21., conic=3.)
        # Independent formulas: front z=y^2/40, back z=(21-sqrt(441-4*y^2))/4.
        # Their slope equality is at y=sqrt(10.25), where sag_front-sag_back=.00625.
        drawing_gaps = [front["thickness"] + (21 - math.sqrt(441 - 4 * y ** 2)) / 4 - y ** 2 / 40
                        for y in (5 * (2 * i / 96 - 1) for i in range(97))]
        self.assertGreater(min(drawing_gaps), 0.)
        gap, height = minimum_surface_gap(front, back, front["thickness"], 5.)
        self.assertAlmostEqual(height, math.sqrt(10.25), places=12)
        self.assertAlmostEqual(gap, -1e-8, places=12)
        layout = build_layout(data)
        self.assertEqual(layout["status"], "unsupported")
        self.assertIn("S2 与 S3", layout["issues"][0])
        self.assertEqual((layout["surfaces"], layout["elements"]), ([], []))
        # Reflect both curvatures: the stationary point becomes a maximum, so
        # the minimum must instead be the aperture endpoint.
        front["radius"], back["radius"] = -20., -21.
        gap, height = minimum_surface_gap(front, back, front["thickness"], 5.)
        self.assertEqual(height, 5.)
        self.assertAlmostEqual(gap, front["thickness"] + (math.sqrt(341) - 21) / 4 + 25 / 40, places=12)

    def test_cemented_interface_and_coincident_zero_air_boundary_are_valid(self):
        data = two_lenses(2.)
        del data["surfaces"][3]  # One shared surface between the two glasses.
        data["surfaces"][2]["material"] = "N-SF11"
        for i, row in enumerate(data["surfaces"]):
            row["index"] = i
        layout = build_layout(data)
        self.assertEqual(layout["status"], "ready")
        self.assertEqual([(e["front"], e["back"]) for e in layout["elements"]], [(1, 2), (2, 3)])
        contact = two_lenses(0.)
        contact["surfaces"][3]["radius"] = 20.
        self.assertEqual(build_layout(contact)["status"], "ready")

    def test_zero_thickness_virtual_stop_neither_causes_nor_hides_collision(self):
        for air_gap, expected in ((2., "ready"), (.1, "unsupported")):
            data = two_lenses(air_gap)
            dummy = surface(3, 0., 0., "AIR")
            dummy["is_stop"] = True
            data["surfaces"].insert(3, dummy)
            for i, row in enumerate(data["surfaces"]):
                row["index"] = i
            layout = build_layout(data)
            with self.subTest(air_gap=air_gap):
                self.assertEqual(layout["status"], expected)
                if expected == "ready":
                    self.assertTrue(layout["surfaces"][2]["is_stop"])
                    self.assertEqual(len(layout["elements"]), 2)
                else:
                    self.assertIn("S2 与 S4", layout["issues"][0])
                    self.assertEqual((layout["surfaces"], layout["elements"]), ([], []))

    def test_zero_glass_thickness_is_rejected_even_for_planes(self):
        data = model()
        data["surfaces"][1].update(radius=0., thickness=0.)
        data["surfaces"][2]["radius"] = 0.
        layout = build_layout(data)
        self.assertEqual(layout["status"], "unsupported")
        self.assertEqual((layout["surfaces"], layout["elements"]), ([], []))

    def test_optical_infinities_are_strict_json(self):
        safe = json_safe({"values": (math.inf, -math.inf, math.nan)})
        self.assertEqual(json.loads(json.dumps(safe, allow_nan=False)), {"values": ["Infinity", "-Infinity", None]})

    def test_native_transforms_and_custom_apertures_are_not_drawn_as_axial(self):
        for transformed, aperture in ((True, "None"), (False, "CircularObscuration")):
            tilt = SimpleNamespace(**{side + "Surface" + component: 0. for side in ("Before", "After")
                                     for component in ("DecenterX", "DecenterY", "TiltX", "TiltY", "TiltZ")},
                                   AfterSurfaceMode="Explicit", CoordinateReturn="None")
            tilt.BeforeSurfaceTiltX = 5. if transformed else 0.
            row = SimpleNamespace(TiltDecenterData=tilt,
                                  ApertureData=SimpleNamespace(CurrentType=aperture))
            system = SimpleNamespace(LDE=SimpleNamespace(NumberOfSurfaces=2, GetSurfaceAt=lambda index: row))
            data = model()
            data["layout_issues"] = native_layout_issues(system)
            self.assertEqual(build_layout(data)["status"], "unsupported")
            self.assertEqual(build_layout(data)["surfaces"], [])
        tilt.BeforeSurfaceTiltX = 0.
        row.ApertureData.CurrentType = "None"
        self.assertEqual(native_layout_issues(system), [])

    def test_snapshot_revision_is_stable_and_native_read_is_not_mutated(self):
        data = {"status": "success", "surfaces": model()["surfaces"], "fields": [], "wavelengths": [], "general": {}}
        original = deepcopy(data)
        fake = SimpleNamespace(last_recovery_error=None, current_filepath="example.zmx", model_project="example", mode="Standalone",
            system=SimpleNamespace(Mode="Sequential", MCE=SimpleNamespace(CurrentConfiguration=1, NumberOfConfigurations=2),
                                   SystemData=SimpleNamespace(Units=SimpleNamespace(LensUnits="Inches"))))
        with patch("core.zos_session.ZOSSession.get_instance", return_value=fake), patch("tools.system_tools.zemax_get_system_data", return_value=data), patch("core.workbench_snapshot.native_layout_issues", return_value=[]), patch("core.workbench_trace.native_field_table", return_value=([], "Radial")), patch("core.workbench_display.native_display_layout", return_value={"status":"unsupported"}):
            first, second = capture_snapshot(), capture_snapshot()
        self.assertEqual(data, original)
        self.assertEqual(first["revision"], second["revision"])
        self.assertEqual(first["model"]["units"], "in")
        self.assertEqual(first["model"]["configuration_count"], 2)
        self.assertEqual(first["capabilities"], {"ray_trace": True, "analysis": False, "editing": False})
        json.dumps(first, allow_nan=False)

    def test_unsaved_snapshot_reads_native_title_notes_and_empty_title_falls_back(self):
        data = {"status":"success","surfaces":model()["surfaces"],"fields":[],"wavelengths":[],"general":{}}
        notes = SimpleNamespace(Title="")
        fake = SimpleNamespace(last_recovery_error=None,current_filepath=None,model_project=None,mode="Standalone",
            system=SimpleNamespace(Mode="Sequential",MCE=SimpleNamespace(CurrentConfiguration=1,NumberOfConfigurations=1),
                SystemData=SimpleNamespace(Units=SimpleNamespace(LensUnits="Millimeters"),TitleNotes=notes)))
        with patch("core.zos_session.ZOSSession.get_instance",return_value=fake), patch("tools.system_tools.zemax_get_system_data",return_value=data), patch("core.workbench_snapshot.native_layout_issues",return_value=[]), patch("core.workbench_trace.native_field_table",return_value=([],"Radial")), patch("core.workbench_display.native_display_layout",return_value={"status":"unsupported"}):
            self.assertEqual(capture_snapshot()["model"]["name"],"未命名模型")
            notes.Title="未保存的真实设计"
            self.assertEqual(capture_snapshot()["model"]["name"],notes.Title)
            del notes.Title
            self.assertEqual(capture_snapshot()["model"]["name"],"未命名模型")
            del fake.system.SystemData.TitleNotes
            self.assertEqual(capture_snapshot()["model"]["name"],"未命名模型")


class WorkerTests(unittest.TestCase):
    def test_concurrent_calls_share_one_engine_thread(self):
        records = []
        def tool(value):
            records.append((threading.get_ident(), value, "start"))
            time.sleep(.001)
            records.append((threading.get_ident(), value, "end"))
            return {"status": "success", "value": value}
        engine = EngineWorker({"tool": tool})
        self.addCleanup(engine.executor.shutdown)
        with ThreadPoolExecutor(max_workers=8) as clients:
            values = list(clients.map(lambda n: engine.call("tool", {"value": n})["value"], range(24)))
        self.assertEqual(values, list(range(24)))
        self.assertEqual(len({row[0] for row in records}), 1)
        for start, end in zip(records[::2], records[1::2]):
            self.assertEqual(start[:2], end[:2])

    def test_import_snapshot_is_atomic_with_other_imports(self):
        state = {}
        entered, release = threading.Event(), threading.Event()
        def load(filepath):
            state["file"] = filepath
            if filepath == "a.zmx":
                entered.set()
                if not release.wait(2):
                    raise RuntimeError("test synchronization timed out")
            return {"status": "success"}
        engine = EngineWorker({"zemax_load_file": load, "zemax_get_workbench_snapshot": lambda: {"status": "success", **state}})
        self.addCleanup(engine.executor.shutdown)
        with ThreadPoolExecutor(max_workers=2) as clients:
            context = engine.state.context()
            a = clients.submit(engine.load_model, "a.zmx", expected_context=context)
            self.assertTrue(entered.wait(2))
            b = clients.submit(engine.load_model, "b.zmx", expected_context=context)
            release.set()
            self.assertEqual(a.result()["state"]["snapshot"]["file"], "a.zmx")
            self.assertEqual(b.result()["result"]["code"], "WORKBENCH_CONTEXT_STALE")
            latest = engine.load_model("b.zmx", expected_context=engine.state.context())
            self.assertEqual(latest["state"]["snapshot"]["file"], "b.zmx")

    def test_errors_return_data_instead_of_dropping_http_request(self):
        def fail():
            raise RuntimeError("test error")
        engine = EngineWorker({"fail": fail})
        self.addCleanup(engine.executor.shutdown)
        self.assertEqual(engine.call("missing")["code"], "UNKNOWN_TOOL")
        self.assertEqual(engine.call("fail")["message"], "test error")
        engine.registry = None
        with patch.dict(sys.modules, {"tools": None}):
            self.assertEqual(engine.call("fail")["status"], "error")


class TransportTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="optiforge-workbench-")
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        dist = self.root / "dist"
        dist.mkdir()
        (dist / "index.html").write_text("<h1>workbench</h1>", encoding="utf-8")
        self.loaded = []
        self.engine = EngineWorker({
            "zemax_get_workbench_snapshot": lambda: {"status": "success", "native": True},
            "zemax_load_file": lambda filepath: (self.loaded.append(filepath) or {"status": "success"}),
            "echo": lambda value=7: {"status": "success", "value": value},
        })
        self.addCleanup(self.engine.executor.shutdown)
        self.engine.call("zemax_get_workbench_snapshot")
        self.dist = dist
        self.server = TestWorkbenchV2Server(
            self.engine,
            dist=dist,
            output_root=self.root / "output",
        ).start()
        self.addCleanup(self.stop)
        self.url = self.server.url
        self.credentials = self.root / "service.json"
        write_test_service_file(self.server, self.credentials)

    def stop(self):
        self.server.shutdown()
        self.server.server_close()

    def request(self, path, method="GET", data=None, headers=None, token=True, *, server=None):
        target = server or self.server
        connection = http.client.HTTPConnection("127.0.0.1", target.server_port, timeout=3)
        merged = {"X-OptiForge-Token": target.token} if token else {}
        if path == "/api/model/import":
            merged.update({"X-OptiForge-Protocol": "2", "X-Expected-Context": json.dumps(self.engine.state.context())})
        merged.update(headers or {})
        connection.request(method, path, data, merged)
        response = connection.getresponse()
        body = response.read()
        connection.close()
        return response.status, body

    def test_state_requires_token_and_external_origins_are_rejected(self):
        self.assertEqual(self.request("/api/state", token=False)[0], 403)
        self.assertEqual(self.request("/api/state")[0], 200)
        self.assertEqual(self.request("/api/session", token=False)[0], 403)
        self.assertEqual(
            self.request("/api/session", headers={"X-OptiForge-Bootstrap": self.server.bootstrap_token}, token=False)[0],
            200,
        )
        for headers in (
            {"Origin": "https://example.com"},
            {"Origin": "http://127.0.0.1:5173"},
            {"Host": "untrusted.test"},
            {"Sec-Fetch-Site": "cross-site"},
        ):
            self.assertEqual(self.request("/api/session", headers=headers, token=True)[0], 403)

    def test_static_files_cannot_escape_distribution(self):
        (self.root / "private.txt").write_text("private", encoding="utf-8")
        self.assertEqual(self.request("/", token=False)[0], 200)
        self.assertEqual(self.request("/%2e%2e/private.txt", token=False)[0], 403)

    def test_bad_json_and_tool_parameters_are_reported(self):
        for body in (b"{", b'[]', b'{"name":"echo","arguments":[]}', b'{"name":"echo","arguments":{"value":NaN}}'):
            self.assertEqual(self.request("/api/tool", "POST", body, {"Content-Type": "application/json"})[0], 400)
        status, body = self.request("/api/tool", "POST", b'{"protocol_version":2,"name":"missing"}', {"Content-Type": "application/json"})
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(body)["result"]["code"], "UNKNOWN_TOOL")

    def test_file_import_uses_local_copy_and_atomic_read(self):
        status, body = self.request("/api/model/import", "POST", b"local fixture",
            {"Content-Type": "application/octet-stream", "X-File-Name": "sample.zmx"})
        self.assertEqual(status, 200)
        self.assertTrue(json.loads(body)["state"]["snapshot"]["native"])
        loaded = Path(self.loaded[0])
        self.assertTrue(loaded.is_relative_to(self.root / "output"))
        self.assertEqual(loaded.read_bytes(), b"local fixture")

    def test_fixed_model_preview_advertises_no_import_and_never_stages_file(self):
        readonly = TestWorkbenchV2Server(
            self.engine,
            dist=self.dist,
            output_root=self.root / "output",
            model_import=False,
        ).start()
        try:
            self.assertEqual(self.request("/api/session", token=False, server=readonly)[0], 403)
            status_sess, body_sess = self.request(
                "/api/session",
                headers={"X-OptiForge-Bootstrap": readonly.bootstrap_token},
                token=False,
                server=readonly,
            )
            self.assertEqual(status_sess, 200)
            self.assertFalse(json.loads(body_sess)["capabilities"]["model_import"])
            with patch.object(self.engine, "load_model") as loader:
                status, body = self.request(
                    "/api/model/import",
                    "POST",
                    b"local fixture",
                    {"Content-Type": "application/octet-stream", "X-File-Name": "sample.zmx"},
                    server=readonly,
                )
            self.assertEqual(status, 403)
            self.assertEqual(json.loads(body)["code"], "MODEL_IMPORT_UNAVAILABLE")
            loader.assert_not_called()
            self.assertFalse((self.root / "output").exists())
        finally:
            readonly.server_close()

    def test_normal_service_advertises_model_import(self):
        self.assertEqual(self.request("/api/session", token=False)[0], 403)
        status, body = self.request(
            "/api/session",
            headers={"X-OptiForge-Bootstrap": self.server.bootstrap_token},
            token=False,
        )
        self.assertEqual(status, 200)
        self.assertTrue(json.loads(body)["capabilities"]["model_import"])

    def test_invalid_import_names_never_reach_native_loader(self):
        for name in ("../sample.zmx", "CON.zmx", "sample.zmx.", "bad%3F.zmx", "file.txt"):
            self.assertEqual(self.request("/api/model/import", "POST", b"fixture",
                {"Content-Type": "application/octet-stream", "X-File-Name": name})[0], 400)
        self.assertEqual(self.loaded, [])

    def test_stdio_proxy_preserves_signature_and_forwards_arguments(self):
        def echo(value: int = 7):
            raise AssertionError("a proxy must not run a second local engine")
        echo.__module__ = "tools.fake"
        namespace = {"_echo": echo}
        with patch.dict("os.environ", {"OPTIFORGE_SERVICE_URL": self.url, "OPTIFORGE_SERVICE_FILE": str(self.credentials)}):
            route_tool_aliases(namespace)
        proxy = namespace["_echo"]
        self.assertEqual(inspect.signature(proxy), inspect.signature(echo))
        self.assertEqual(proxy(9), {"status": "success", "value": 9})
        self.assertEqual(proxy(), {"status": "success", "value": 7})
        with self.assertRaises(TypeError):
            proxy(1, 2)

    def test_nested_optical_infinity_keeps_strict_json_and_other_values(self):
        payload = {"surfaces": [{"thickness": math.inf, "params": {"par1": -math.inf}}],
                   "finite": [0, 1.25, -3.5], "label": "Infinity", "enabled": True, "optional": None}
        result = WorkbenchClient(self.url, self.credentials).call("echo", {"value": payload})
        self.assertEqual(result, {"status": "success", "value": {
            "surfaces": [{"thickness": "Infinity", "params": {"par1": "-Infinity"}}],
            "finite": [0, 1.25, -3.5], "label": "Infinity", "enabled": True, "optional": None}})
        self.assertEqual(payload["surfaces"][0]["thickness"], math.inf)

    def test_invalid_encoding_is_an_argument_error_before_transport(self):
        client = WorkbenchClient(self.url, self.credentials)
        with patch("core.workbench_client.urllib.request.Request", side_effect=AssertionError("request sent")):
            for value in (math.nan, {"surfaces": [{"params": {"par1": math.nan}}]}, {1, 2}):
                with self.subTest(value=value):
                    self.assertEqual(client.call("echo", {"value": value})["code"], "INVALID_TOOL_ARGUMENTS")
            self.assertEqual(client.call("echo", [1, 2])["code"], "INVALID_TOOL_ARGUMENTS")
            self.assertEqual(client.call(1, {})["code"], "INVALID_TOOL_ARGUMENTS")
        self.assertEqual(client.call("echo", {"value": 2.5}), {"status": "success", "value": 2.5})

    def test_encoded_infinity_respects_finite_validation_and_proposal_gate(self):
        from tools.surface_tools import zemax_surface_operations
        self.engine.registry["zemax_surface_operations"] = zemax_surface_operations
        proxy = WorkbenchClient(self.url, self.credentials).wrap(zemax_surface_operations)
        with patch("core.zos_session.ZOSSession.get_instance", side_effect=AssertionError("native model accessed")) as native, \
             patch("tools.project_manager.get_active_project_name", return_value="unconfirmed-fixture"), \
             patch("tools.system_tools.get_current_design_proposal", return_value={"user_confirmed_to_simulate": False}):
            rejected = proxy(surface_index=0, conic=math.inf)
            self.assertEqual(rejected["status"], "error")
            self.assertIn("conic must be finite", rejected["message"])
            self.assertNotIn("code", rejected)  # Preserve the existing business error.
            blocked = proxy(surface_index=0, thickness=math.inf)
            self.assertEqual(blocked["code"], "PROPOSAL_NOT_CONFIRMED")
            self.assertEqual(blocked["active_project"], "unconfirmed-fixture")
            native.assert_not_called()

    def test_real_stdio_mcp_parses_and_forwards_optical_infinity(self):
        from core.input_validation import validate_arguments
        from tools.surface_tools import zemax_surface_operations
        received = []
        signature = inspect.signature(zemax_surface_operations)
        def simulated_surface_tool(**arguments):
            received.append(arguments.copy())
            bound = signature.bind(**arguments)
            bound.apply_defaults()
            validate_arguments("zemax_surface_operations", bound.arguments)
            return {"status": "success", "thickness": float(arguments["thickness"]),
                    "comment": arguments.get("comment")}
        self.engine.registry["zemax_surface_operations"] = simulated_surface_tool

        async def exercise():
            from mcp import ClientSession
            from mcp.client.stdio import StdioServerParameters, stdio_client
            parameters = StdioServerParameters(command=sys.executable, args=["-B", str(ROOT / "server.py")], cwd=ROOT,
                env={**os.environ, "OPTIFORGE_SERVICE_URL": self.url, "OPTIFORGE_SERVICE_FILE": str(self.credentials)})
            with (self.root / "mcp.log").open("w", encoding="utf-8") as log:
                async with stdio_client(parameters, errlog=log) as streams:
                    async with ClientSession(*streams, read_timeout_seconds=20) as session:
                        await session.initialize()
                        for value, expected in ((12.5, 12.5), ("Infinity", "Infinity"), ("-Infinity", "-Infinity")):
                            result = await session.call_tool("zemax_surface_operations", {
                                "surface_index": 0, "thickness": value, "comment": "Infinity"})
                            self.assertFalse(result.is_error)
                            self.assertEqual(json.loads(result.content[0].text), {
                                "status": "success", "thickness": expected, "comment": "Infinity"})
                        count = len(received)
                        invalid = await session.call_tool("zemax_surface_operations", {"surface_index": 0, "thickness": "NaN"})
                        self.assertEqual(json.loads(invalid.content[0].text)["code"], "INVALID_TOOL_ARGUMENTS")
                        self.assertEqual(len(received), count)
        asyncio.run(exercise())
        self.assertEqual([request["thickness"] for request in received], [12.5, "Infinity", "-Infinity"])
        self.assertEqual([request["comment"] for request in received], ["Infinity"] * 3)

    def test_unavailable_proxy_never_falls_back_to_native(self):
        client = WorkbenchClient(self.url, self.root / "missing.json")
        self.assertEqual(client.call("echo", {"value": 1})["code"], "WORKBENCH_UNAVAILABLE")
        for url in ("https://localhost", "http://example.com", "http://127.0.0.1/extra", "http://name@localhost"):
            with self.assertRaises(ValueError):
                WorkbenchClient(url)
        self.stop()
        self.assertEqual(WorkbenchClient(self.url, self.credentials).call("echo", {"value": 1})["code"], "WORKBENCH_UNAVAILABLE")


if __name__ == "__main__":
    unittest.main(verbosity=2)
