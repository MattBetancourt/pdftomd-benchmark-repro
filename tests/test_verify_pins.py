"""Score-gate edge cases on synthetic fixtures (no network, corpus, or models)."""

import copy
import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import verify_pins as vp

PINS = json.loads((ROOT / "pins" / "expected.json").read_text(encoding="utf-8"))
MEAN_KEYS = ("overall", "nid", "nid_s", "teds", "teds_s", "mhs", "mhs_s")


def synthetic_results(engine: str, pins: dict[str, float]) -> dict:
    score = {
        f"{k}_mean" if k != "overall" else "overall_mean": v for k, v in pins.items()
    }
    results = {
        "full_corpus": True,
        "config": {"name": engine},
        "metrics": {"score": score},
    }
    if engine == vp.HYBRID_ENGINE:
        results["observed_routing"] = {
            "routed_docs": vp.HYBRID_AS_RUN_ROUTED,
            "total_docs": 200,
        }
    return results


def write_out(root: Path, expected: dict, mutate=None) -> Path:
    out = root / "out"
    for engine, pins in expected["scores"].items():
        results = synthetic_results(engine, pins)
        if mutate is not None:
            mutate(engine, results)
        engine_dir = out / engine
        engine_dir.mkdir(parents=True)
        (engine_dir / "results.json").write_text(json.dumps(results))
    return out


class ScoreGateTests(unittest.TestCase):
    def test_pins_have_six_rows_of_seven(self) -> None:
        self.assertEqual(
            sorted(PINS["scores"]),
            [
                "docling",
                "liteparse",
                "odl_hybrid",
                "odl_plain",
                "pdf_inspector",
                "pypdftomd",
            ],
        )
        for pins in PINS["scores"].values():
            self.assertEqual(sorted(pins), sorted(MEAN_KEYS))

    def test_exact_repro_passes(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            out = write_out(Path(tmp), PINS)
            problems, _ = vp.check_scores(out, PINS)
        self.assertEqual(problems, [])

    def test_tampered_aggregate_fails_closed(self) -> None:
        def mutate(engine: str, results: dict) -> None:
            if engine == "docling":
                results["metrics"]["score"]["teds_mean"] += 0.01

        with tempfile.TemporaryDirectory() as tmp:
            out = write_out(Path(tmp), PINS, mutate)
            problems, _ = vp.check_scores(out, PINS)
        self.assertEqual(len(problems), 2)  # tolerance + 3dp rounding
        self.assertTrue(all("docling.teds" in p for p in problems))

    def test_tolerance_boundary(self) -> None:
        pin = 0.842065
        # -0.0005 stays inside the envelope and still rounds to 0.842.
        self.assertEqual(vp.check_primary_metric("e", "m", 0.841565, pin), [])
        self.assertEqual(len(vp.check_primary_metric("e", "m", 0.841564, pin)), 1)

    def test_rounding_mismatch_inside_tolerance_fails(self) -> None:
        # 0.8425649 is within 0.0005 of the pin but rounds to 0.843, not 0.842.
        problems = vp.check_primary_metric("e", "m", 0.8425649, 0.842065)
        self.assertEqual(len(problems), 1)
        self.assertIn("3dp rounding", problems[0])

    def test_non_float_and_missing_scores_fail_closed(self) -> None:
        results = {"full_corpus": True, "metrics": {"score": {"overall_mean": "x"}}}
        problems = vp.check_engine_scores("e", results, {"overall": 0.5}, {})
        self.assertTrue(any("missing score" in p for p in problems))

    def test_smoke_run_fails_closed(self) -> None:
        results = {"full_corpus": False, "metrics": {"score": {}}}
        problems = vp.check_engine_scores("e", results, {"overall": 0.5}, {})
        self.assertEqual(len(problems), 1)
        self.assertIn("full-corpus", problems[0])

    def test_missing_engine_fails_closed(self) -> None:
        expected = copy.deepcopy(PINS)
        del expected["scores"]["liteparse"]
        with tempfile.TemporaryDirectory() as tmp:
            out = write_out(Path(tmp), expected)
            problems, _ = vp.check_scores(out, PINS)
        self.assertEqual(
            problems, [f"missing results for liteparse (expected {out / 'liteparse'})"]
        )

    def test_unexpected_engine_dir_fails_closed(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            out = write_out(root, PINS)
            extra = out / "marker"
            extra.mkdir()
            (extra / "results.json").write_text(
                json.dumps(synthetic_results("marker", PINS["scores"]["pypdftomd"]))
            )
            problems, _ = vp.check_scores(out, PINS)
        self.assertEqual(len(problems), 1)
        self.assertIn("unexpected engine", problems[0])


class HybridGateTests(unittest.TestCase):
    def test_band_boundary(self) -> None:
        self.assertEqual(vp.check_hybrid_metric("teds", 0.676582, 0.675582, 0.001), [])
        self.assertEqual(
            len(vp.check_hybrid_metric("teds", 0.676583, 0.675582, 0.001)), 1
        )

    def test_band_ignores_rounding(self) -> None:
        # Inside the +/-0.001 band but rounds differently: hybrid passes (a).
        self.assertEqual(vp.check_hybrid_metric("overall", 0.877499, 0.8766, 0.001), [])

    def test_routing_window(self) -> None:
        ok = {"observed_routing": {"routed_docs": 92, "total_docs": 200}}
        self.assertEqual(vp.check_hybrid_routing(ok), [])
        bad = {"observed_routing": {"routed_docs": 91, "total_docs": 200}}
        self.assertEqual(len(vp.check_hybrid_routing(bad)), 1)

    def test_unknown_routing_fails_closed(self) -> None:
        results = {"observed_routing": {"routed_docs": None, "total_docs": 200}}
        self.assertEqual(len(vp.check_hybrid_routing(results)), 1)
        self.assertEqual(len(vp.check_hybrid_routing({})), 1)


class EngineIdentityTests(unittest.TestCase):
    def test_alias_and_hyphen_normalization(self) -> None:
        engine, problems = vp.identify_engine(
            {"config": {"name": "pypdftomd_plain"}}, "pypdftomd"
        )
        self.assertEqual((engine, problems), ("pypdftomd", []))
        engine, problems = vp.identify_engine({}, "pdf-inspector")
        self.assertEqual((engine, problems), ("pdf_inspector", []))

    def test_config_dir_mismatch_fails_closed(self) -> None:
        _, problems = vp.identify_engine({"config": {"name": "docling"}}, "liteparse")
        self.assertEqual(len(problems), 1)


class EnvCheckTests(unittest.TestCase):
    def test_python(self) -> None:
        self.assertIsNone(vp.check_python("3.12.10", "3.12.10"))
        self.assertIsNotNone(vp.check_python("3.12.10", "3.13.0"))

    def test_versions(self) -> None:
        pinned = {"lxml": "6.1.3", "missing": "1.0"}
        installed = {"lxml": "6.1.3", "missing": None}
        self.assertEqual(vp.check_versions({"lxml": "6.1.3"}, installed), [])
        problems = vp.check_versions(pinned, installed)
        self.assertEqual(len(problems), 1)
        self.assertIn("not installed", problems[0])
        problems = vp.check_versions({"lxml": "6.1.2"}, installed)
        self.assertIn("expected 6.1.2", problems[0])


if __name__ == "__main__":
    unittest.main()
