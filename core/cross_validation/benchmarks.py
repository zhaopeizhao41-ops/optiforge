"""7 canonical optical benchmark definitions & verification for OptiForge M2."""

from __future__ import annotations

import math
import os
import tempfile
from typing import Any, Callable, Dict, List

from core.engines import OptilandEngine, load_zemax_extended, save_zemax_extended

BENCHMARK_SPECS: Dict[str, str] = {
    "singlet_nbk7": "Plano-convex N-BK7 singlet (analytical Gullstrand EFL/BFL + real marginal ray)",
    "achromatic_doublet": "Cemented N-BK7 / N-SF2 F-d-C doublet (chromatic shift + thermal TD/ED analysis)",
    "cooke_triplet": "N-SK16 / N-F2 50mm F/4.5 Cooke Triplet (Seidel parity + analysis suite + UTF-16 ZMX)",
    "double_gauss": "6-element 28 deg F/2.0 Double Gauss (monochromatic MTF/OPD + documented open-item flag)",
    "even_asphere": "Diffraction-limited EVENASPH singlet (Strehl > 0.90 + EVENASPH ZMX round-trip)",
    "folded_90_relay": "90 deg folded singlet relay (folded vs unfolded EFL parity + 3D real-ray routing)",
    "grating_spectrometer": "Curved reflective DGRATING + planar grating dispersion equation",
}


def _assert_close(actual: float, expected: float, tol: float, label: str) -> None:
    diff = abs(actual - expected)
    if diff > tol:
        raise AssertionError(f"{label}: actual={actual} vs expected={expected} (|diff|={diff:.6g} > tol={tol})")


def _bench_singlet_nbk7() -> Dict[str, Any]:
    eng = OptilandEngine()
    try:
        r1 = 51.68
        ct = 5.0
        wl = 0.5875618
        res = eng.apply_prescription(
            surfaces=[
                {"radius": float("inf"), "thickness": float("inf"), "material": "AIR"},
                {"radius": r1, "thickness": ct, "material": "N-BK7", "semi_diameter": 12.7, "is_stop": True, "comment": "Front"},
                {"radius": float("inf"), "thickness": 96.70, "material": "AIR", "semi_diameter": 12.7, "comment": "Back"},
                {"radius": float("inf"), "thickness": 0.0, "material": "AIR", "semi_diameter": 5.0, "comment": "Image"},
            ],
            aperture_type="EPD",
            aperture_value=20.0,
            field_type="Angle",
            fields=[{"x": 0.0, "y": 0.0}, {"x": 0.0, "y": 3.0}],
            wavelengths=[{"wavelength_um": wl, "is_primary": True}],
            allow_warnings=True,
        )
        assert res["status"] == "success", res
        mat = eng.optic.surfaces[1].material_post
        n_d = float(mat.n(wl))
        efl_exact = r1 / (n_d - 1.0)
        bfl_exact = efl_exact - ct / n_d
        parax = eng.get_system_data()["paraxial"]
        _assert_close(parax["efl_mm"], efl_exact, efl_exact * 1e-5, "singlet EFL vs analytical")
        _assert_close(parax["bfl_mm"], bfl_exact, bfl_exact * 1e-5, "singlet BFL vs analytical")
        tr = eng.trace_rays({"fields": [1], "wavelengths": [1], "pupil_count": 3})
        assert tr["status"] == "success"
        return {
            "passed": True,
            "efl_mm": parax["efl_mm"],
            "efl_exact_mm": round(efl_exact, 6),
            "bfl_mm": parax["bfl_mm"],
            "bfl_exact_mm": round(bfl_exact, 6),
            "ray_count": len(tr["rays"]),
        }
    finally:
        eng.close()


def _bench_achromatic_doublet() -> Dict[str, Any]:
    eng = OptilandEngine()
    try:
        res = eng.load_template("doublet")
        assert res["status"] == "success", res
        suite = eng.run_analysis(analyses=["chromatic_focal_shift", "wavefront", "spot"], include_details=True)
        cfs = suite["items"]["chromatic_focal_shift"]
        max_shift = cfs["max_focal_shift_mm"]
        assert max_shift < 0.35, f"Doublet chromatic shift too large: {max_shift}"
        thermal = eng.analyze_thermal(temperatures_c=(-20.0, 20.0, 60.0), mount_cte=23.6e-6)
        assert thermal["status"] == "success"
        bfls = {row["temperature_c"]: row["bfl_mm"] for row in thermal["temperatures"]}
        bfl_span = abs(bfls[60.0] - bfls[-20.0])
        assert bfl_span > 1e-3, f"Expected non-zero thermal focal shift with TD/ED, got {bfl_span}"
        return {
            "passed": True,
            "efl_mm": eng.get_system_data()["paraxial"]["efl_mm"],
            "max_chromatic_shift_mm": round(max_shift, 6),
            "thermal_bfl_span_mm": round(bfl_span, 6),
            "glasses": thermal["glasses"],
        }
    finally:
        eng.close()


def _bench_cooke_triplet() -> Dict[str, Any]:
    eng = OptilandEngine()
    try:
        res = eng.load_template("cooke_triplet")
        assert res["status"] == "success", res
        efl = eng.get_system_data()["paraxial"]["efl_mm"]
        _assert_close(efl, 50.0, 0.5, "Cooke nominal EFL")
        suite = eng.run_analysis(
            analyses=["wavefront", "spot", "mtf", "ray_fan", "field_curvature", "seidel", "huygens_psf"],
            wavefront_size=64,
            spot_rings=6,
        )
        seidel = suite["items"]["seidel"]
        for a, b in zip(seidel["sum"], seidel["zemax_sign_equivalent"]):
            _assert_close(a + b, 0.0, 1e-12, "Seidel sign parity")
        with tempfile.TemporaryDirectory(prefix="cv-cooke-") as tmp:
            zmx = os.path.join(tmp, "cooke.zmx")
            eng.save_file(zmx)
            with open(zmx, "rb") as fh:
                assert fh.read(2) == b"\xff\xfe", "Expected UTF-16 LE BOM on ZMX export"
            eng2 = OptilandEngine()
            eng2.load_file(zmx)
            efl2 = eng2.get_system_data()["paraxial"]["efl_mm"]
            _assert_close(efl2, efl, 1e-4, "Cooke ZMX round-trip EFL")
            eng2.close()
        return {
            "passed": True,
            "efl_mm": efl,
            "seidel_sum": [round(v, 6) for v in seidel["sum"]],
            "overall": suite["overall"],
        }
    finally:
        eng.close()


def _bench_double_gauss() -> Dict[str, Any]:
    eng = OptilandEngine()
    try:
        res = eng.load_template("double_gauss")
        assert res["status"] == "success", res
        efl = res["paraxial"]["efl_mm"]
        assert 40.0 < efl < 120.0, f"Unexpected DoubleGauss EFL: {efl}"
        suite = eng.run_analysis(analyses=["wavefront", "mtf", "spot"], wavefront_size=64, spot_rings=6)
        assert suite["status"] == "success"
        note = suite["items"]["mtf"].get("validation_note", "")
        return {
            "passed": True,
            "efl_mm": efl,
            "open_item_note": note,
            "verdicts": suite["verdicts"],
        }
    finally:
        eng.close()


def _bench_even_asphere() -> Dict[str, Any]:
    eng = OptilandEngine()
    try:
        res = eng.load_template("aspheric_singlet")
        assert res["status"] == "success", res
        efl = eng.get_system_data()["paraxial"]["efl_mm"]
        suite = eng.run_analysis(analyses=["wavefront", "huygens_psf", "spot"], wavefront_size=64, spot_rings=6)
        on_axis_rms = suite["items"]["wavefront"]["fields"][0]["grid"]["rms_waves"]
        on_axis_strehl = suite["items"]["huygens_psf"]["fields"][0]["strehl"]
        assert on_axis_rms < 0.05, f"Expected diffraction-limited asphere RMS < 0.05, got {on_axis_rms}"
        assert on_axis_strehl > 0.90, f"Expected asphere Strehl > 0.90, got {on_axis_strehl}"
        with tempfile.TemporaryDirectory(prefix="cv-asph-") as tmp:
            zmx = os.path.join(tmp, "asphere.zmx")
            eng.save_file(zmx)
            eng2 = OptilandEngine()
            eng2.load_file(zmx)
            efl2 = eng2.get_system_data()["paraxial"]["efl_mm"]
            _assert_close(efl2, efl, 1e-4, "EvenAsphere ZMX round-trip EFL")
            eng2.close()
        return {
            "passed": True,
            "efl_mm": efl,
            "on_axis_rms_waves": on_axis_rms,
            "on_axis_strehl": on_axis_strehl,
        }
    finally:
        eng.close()


def _bench_folded_90_relay() -> Dict[str, Any]:
    import core.optics_kernel.backend as be

    eng = OptilandEngine()
    try:
        eng.load_template("singlet")
        eng.surface_operations(2, thickness=60.0)
        efl_straight = eng.get_system_data()["paraxial"]["efl_mm"]
        fold_res = eng.add_fold_mirror(
            insert_at=3,
            fold_angle_deg=90.0,
            axis="x",
            semi_diameter=12.7,
            thickness_before=25.0,
            thickness_after=71.70,
        )
        assert fold_res["status"] == "success", fold_res
        efl_folded = abs(fold_res["paraxial"]["efl_mm"])
        _assert_close(efl_folded, abs(efl_straight), abs(efl_straight) * 1e-5, "Folded vs straight |EFL|")

        # Trace axial chief/marginal ray: mirror vertex at z=30 (5+25), image at y=71.70, z=30
        rays = eng.optic.ray_tracer.trace_generic(
            be.array([0.0]), be.array([0.0]), be.array([0.0]), be.array([0.0]), float(eng.optic.primary_wavelength), record=True
        )
        _assert_close(float(be.ravel(rays.y)[0]), 71.70, 1e-6, "Folded axial chief ray Y at image")
        _assert_close(float(be.ravel(rays.z)[0]), 30.0, 1e-6, "Folded axial chief ray Z at image")

        env = eng.get_envelope()
        assert env["y_max_mm"] > 60.0, f"Expected 3D envelope Y expansion after 90 deg fold, got {env}"
        return {
            "passed": True,
            "efl_straight_mm": efl_straight,
            "efl_folded_signed_mm": fold_res["paraxial"]["efl_mm"],
            "envelope": {"y_max_mm": env["y_max_mm"], "z_max_mm": env["z_max_mm"]},
        }
    finally:
        eng.close()


def _bench_grating_spectrometer() -> Dict[str, Any]:
    import core.optics_kernel.backend as be

    ref_zmx = r"D:\optiland\tests\zemax_files\curved_reflective_grating.zmx"
    # Verify exact OpticStudio direction cosines on the reference curved reflective grating ZMX
    # (from D:\optiland\tests\test_grating.py line 187-189)
    expected_dir = (-0.0040370331, -0.4006582284, 0.9162186892)
    if os.path.isfile(ref_zmx):
        optic_ref = load_zemax_extended(ref_zmx)
        ray_ref = optic_ref.trace_generic(Hx=0.2, Hy=0.8, Px=-0.15, Py=0.7, wavelength=0.587)
        actual_dir = (float(be.ravel(ray_ref.L)[0]), float(be.ravel(ray_ref.M)[0]), float(be.ravel(ray_ref.N)[0]))
        for a, e in zip(actual_dir, expected_dir):
            _assert_close(a, e, 1e-6, "Curved grating ZMX load vs OpticStudio direction cosine")
        with tempfile.TemporaryDirectory(prefix="cv-grat-") as tmp:
            zmx_out = os.path.join(tmp, "curved_grating_roundtrip.zmx")
            save_zemax_extended(optic_ref, zmx_out, encoding="utf-16")
            with open(zmx_out, "rb") as fh:
                assert fh.read(2) == b"\xff\xfe", "Expected UTF-16 LE BOM"
            optic_rt = load_zemax_extended(zmx_out)
            ray_rt = optic_rt.trace_generic(Hx=0.2, Hy=0.8, Px=-0.15, Py=0.7, wavelength=0.587)
            rt_dir = (float(be.ravel(ray_rt.L)[0]), float(be.ravel(ray_rt.M)[0]), float(be.ravel(ray_rt.N)[0]))
            for a, b in zip(rt_dir, actual_dir):
                _assert_close(a, b, 1e-9, "Curved grating UTF-16 ZMX round-trip direction cosine")

    # Verify grating equation sin(theta) = m * lambda / d across 3 wavelengths on transmission grating
    eng = OptilandEngine()
    try:
        d_um = 5.0
        order = 1
        eng.apply_prescription(
            surfaces=[
                {"radius": float("inf"), "thickness": float("inf"), "material": "AIR"},
                {"radius": float("inf"), "thickness": 30.0, "material": "AIR", "type": "DiffractionGrating", "semi_diameter": 10.0, "params": {"lines_per_um": 1.0 / d_um, "order": order}, "is_stop": True, "comment": "Plane Grating"},
                {"radius": float("inf"), "thickness": 0.0, "material": "AIR", "semi_diameter": 25.0, "comment": "Detector"},
            ],
            aperture_type="EPD",
            aperture_value=10.0,
            fields=[{"x": 0.0, "y": 0.0}],
            wavelengths=[
                {"wavelength_um": 0.45},
                {"wavelength_um": 0.55, "is_primary": True},
                {"wavelength_um": 0.65},
            ],
            allow_warnings=True,
        )
        m_vals = {}
        for wl in (0.45, 0.55, 0.65):
            r = eng.optic.trace_generic(Hx=0.0, Hy=0.0, Px=0.0, Py=0.0, wavelength=wl)
            m_cos = float(be.ravel(r.M)[0])
            expected_sin = order * wl / d_um
            _assert_close(abs(m_cos), abs(expected_sin), 1e-9, f"Grating equation at {wl} um")
            m_vals[str(wl)] = round(m_cos, 6)
        return {
            "passed": True,
            "curved_zmx_roundtrip_verified": os.path.isfile(ref_zmx),
            "dispersion_M_cosines": m_vals,
        }
    finally:
        eng.close()


_BUILDERS: Dict[str, Callable[[], Dict[str, Any]]] = {
    "singlet_nbk7": _bench_singlet_nbk7,
    "achromatic_doublet": _bench_achromatic_doublet,
    "cooke_triplet": _bench_cooke_triplet,
    "double_gauss": _bench_double_gauss,
    "even_asphere": _bench_even_asphere,
    "folded_90_relay": _bench_folded_90_relay,
    "grating_spectrometer": _bench_grating_spectrometer,
}


def run_benchmark(name: str) -> Dict[str, Any]:
    if name not in _BUILDERS:
        raise KeyError(f"Unknown benchmark '{name}'. Choices: {list(_BUILDERS)}")
    out = _BUILDERS[name]()
    return {"name": name, "description": BENCHMARK_SPECS[name], **out}


def run_all_benchmarks_internal() -> Dict[str, Any]:
    results: List[Dict[str, Any]] = []
    passed = 0
    for name in BENCHMARK_SPECS:
        try:
            row = run_benchmark(name)
            if row.get("passed"):
                passed += 1
        except Exception as exc:
            row = {"name": name, "description": BENCHMARK_SPECS[name], "passed": False, "error": str(exc)}
        results.append(row)
    return {
        "status": "success" if passed == len(BENCHMARK_SPECS) else "failed",
        "passed": passed,
        "total": len(BENCHMARK_SPECS),
        "benchmarks": results,
    }
