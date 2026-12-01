"""BENCH-1/3 through runner CLI, real PDF extraction, and an external evaluator."""

from __future__ import annotations

import json
import statistics
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from tests.benchmark_fixture_sources import EVALUATOR_SOURCE
from tests.pdf_fixtures import write_pdf

_REPO = Path(__file__).resolve().parents[1]
_RUNNER = _REPO / "scripts" / "benchmark_pdftomd.py"
_METRICS = ("overall", "nid", "nid_s", "teds", "teds_s", "mhs", "mhs_s")
# The fixture evaluator's per-document modes: base + slope * document number.
_SPREAD = {
    "spread-a": (0.25, 1 / 1024),
    "spread-b": (0.5, 1 / 2048),
    "spread-c": (0.75, -1 / 1024),
}


def scored(key: str, number: int) -> bool:
    """Whether the fixture evaluator scores ``key`` for this document."""
    if key.startswith("teds"):
        return number < 42
    if key.startswith("mhs"):
        return number < 107
    return True


def spread_score(mode: str, number: int) -> float:
    base, slope = _SPREAD[mode]
    return base + slope * number


class PublicBenchmarkRunnerTests(unittest.TestCase):
    def setUp(self) -> None:
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.bench = self.root / "bench"
        self.output = self.root / "output"
        (self.bench / "pdfs").mkdir(parents=True)
        (self.bench / "ground-truth" / "markdown").mkdir(parents=True)
        (self.bench / "src").mkdir()
        (self.bench / "src" / "evaluator.py").write_text(
            EVALUATOR_SOURCE, encoding="utf-8"
        )
        self.dependencies = self.root / "evaluator-dependencies"
        self.dependencies.mkdir()
        # The fixture evaluator needs neither metrics package. These import-only
        # boundary stubs keep the tests runnable in the normal core/dev CI job.
        for name in ("rapidfuzz", "apted"):
            (self.dependencies / f"{name}.py").write_text(
                '"""No metrics implementation needed by this external fixture."""\n',
                encoding="utf-8",
            )
        seed = write_pdf(
            self.root / "seed.pdf",
            [
                "PUBLICBENCHTOKEN: real readable embedded words for benchmark extraction."
            ],
        ).read_bytes()
        self.pdf_bytes = seed
        for number in range(200):
            (self.bench / "pdfs" / f"{number:03}.pdf").write_bytes(seed)
            (self.bench / "ground-truth" / "markdown" / f"{number:03}.md").write_text(
                "PUBLICBENCHTOKEN\n", encoding="utf-8"
            )
        self.results = self.output / "results.json"
        self.control = self.bench / "scores.json"
        self.set_mode("baseline")

    def set_mode(self, mode: str) -> None:
        self.control.write_text(json.dumps({"mode": mode}), encoding="utf-8")

    def run_cli(self, *arguments: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [
                sys.executable,
                str(_RUNNER),
                "--bench-root",
                str(self.bench),
                "--output-dir",
                str(self.output),
                "--evaluator-deps",
                str(self.dependencies),
                "--no-digest-check",
                *arguments,
            ],
            cwd=_REPO,
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=120,
            check=False,
        )

    def accept_full_run(self) -> dict:
        result = self.run_cli()
        self.assertEqual(result.returncode, 0, result.stderr)
        report = json.loads(self.results.read_text(encoding="utf-8"))
        self.assertEqual(len(report["documents"]), 200)
        return report

    def output_contents(self) -> set[bytes]:
        """Contents of every file under the output directory."""
        return {path.read_bytes() for path in self.output.rglob("*") if path.is_file()}

    def comparison(self, before: set[bytes]) -> dict:
        """Return the one comparison report written since ``before``, wherever it is.

        File names, extensions and archive moves are incidental, so the report
        is found by content: a new file of any name that parses as JSON and
        holds a comparison.
        """
        found = []
        for path in self.output.rglob("*"):
            data = path.read_bytes() if path.is_file() else None
            if data is None or data in before:
                continue
            try:
                report = json.loads(data)
            except ValueError:
                continue
            if isinstance(report, dict) and isinstance(report.get("comparison"), dict):
                found.append(report["comparison"])
        self.assertEqual(len(found), 1)
        return found[0]

    def test_automatic_and_explicit_comparisons_have_independent_seven_metric_deltas(
        self,
    ) -> None:
        baseline = self.accept_full_run()
        self.set_mode("improved")
        before = self.output_contents()
        current = self.accept_full_run()
        comparison = self.comparison(before)
        for key in _METRICS:
            with self.subTest(scope="aggregate", metric=key):
                row = comparison["aggregate"][f"{key}_mean"]
                self.assertEqual(row["previous"], 0.5)
                self.assertEqual(row["current"], 0.75)
                self.assertEqual(row["delta"], 0.25)
            with self.subTest(scope="document", metric=key):
                self.assertEqual(
                    comparison["per_document"]["000"]["metrics"][key]["delta"], 0.25
                )
        for document in current["documents"]:
            number = int(document["document_id"])
            for key in _METRICS:
                row = comparison["per_document"][document["document_id"]]["metrics"][
                    key
                ]
                absent = (
                    key.startswith("teds")
                    and number >= 42
                    or key.startswith("mhs")
                    and number >= 107
                )
                self.assertEqual(row["delta"], None if absent else 0.25)

        # Deliberately distinct from the immediately previous 0.75 run. This
        # authored baseline has a removed ID, an added ID, a missing metric,
        # and a table-score drop despite unchanged overall on document 000.
        explicit = self.root / "explicit-baseline.json"
        previous_documents = [
            document
            for document in baseline["documents"]
            if document["document_id"] != "001"
        ]
        previous_documents.append({"document_id": "retired", "overall": 0.5})
        previous_documents[0].update(nid=0.25, teds=0.875, mhs=None)
        baseline["documents"] = previous_documents
        explicit_bytes = json.dumps(baseline, indent=2).encode()
        explicit.write_bytes(explicit_bytes)
        self.set_mode("flat-overall")
        before = self.output_contents()
        result = self.run_cli("--compare", str(explicit))
        self.assertEqual(result.returncode, 0, result.stderr)
        comparison = self.comparison(before)
        self.assertEqual(explicit.read_bytes(), explicit_bytes)
        expected_means = {
            "overall": 0.5,
            "nid": (0.75 + 199 * 0.5) / 200,
            "nid_s": 0.5,
            "teds": (0.25 + 41 * 0.5) / 42,
            "teds_s": 0.5,
            "mhs": 0.5,
            "mhs_s": (0.875 + 106 * 0.5) / 107,
        }
        for key, mean in expected_means.items():
            with self.subTest(scope="explicit aggregate", metric=key):
                row = comparison["aggregate"][f"{key}_mean"]
                self.assertEqual(row["previous"], 0.5)
                self.assertAlmostEqual(row["current"], mean)
                self.assertAlmostEqual(row["delta"], mean - 0.5)
        expected_document = {
            "overall": 0,
            "nid": 0.5,
            "nid_s": 0,
            "teds": -0.625,
            "teds_s": 0,
            "mhs": None,
            "mhs_s": 0.375,
        }
        for key, delta in expected_document.items():
            with self.subTest(scope="explicit document", metric=key):
                self.assertEqual(
                    comparison["per_document"]["000"]["metrics"][key]["delta"], delta
                )
        self.assertIn("001", comparison["per_document"])
        self.assertIn("retired", comparison["per_document"])
        self.assertEqual(comparison["per_document"]["001"]["metrics"], {})
        self.assertEqual(comparison["per_document"]["retired"]["metrics"], {})

    def test_incomplete_failed_and_smoke_runs_preserve_actual_full_baseline(
        self,
    ) -> None:
        self.accept_full_run()
        original = self.results.read_bytes()
        pdf = self.bench / "pdfs" / "000.pdf"
        truth = self.bench / "ground-truth" / "markdown" / "000.md"

        def assert_refused(*arguments: str) -> None:
            result = self.run_cli(*arguments)
            self.assertNotEqual(result.returncode, 0, result.stdout)
            self.assertTrue(result.stderr)
            self.assertEqual(self.results.read_bytes(), original)

        with self.subTest(case="missing PDF"):
            pdf.unlink()
            assert_refused()
        with self.subTest(case="wrong membership despite 200 PDFs"):
            extra = self.bench / "pdfs" / "replacement.pdf"
            extra.write_bytes(self.pdf_bytes)
            assert_refused()
            extra.unlink()
            pdf.write_bytes(self.pdf_bytes)
        with self.subTest(case="missing ground truth"):
            truth.unlink()
            assert_refused()
            truth.write_text("PUBLICBENCHTOKEN\n", encoding="utf-8")
        with self.subTest(case="wrong scored count"):
            self.set_mode("wrong-count")
            assert_refused()
        with self.subTest(case="evaluator failure"):
            self.set_mode("failure")
            assert_refused()
        with self.subTest(case="real extraction failure"):
            self.set_mode("baseline")
            pdf.write_bytes(b"%PDF-1.7\nnot a readable PDF")
            assert_refused()
            pdf.write_bytes(self.pdf_bytes)
        with self.subTest(case="successful smoke remains separate"):
            result = self.run_cli("--limit", "2")
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(self.results.read_bytes(), original)
        with self.subTest(case="smoke explicitly targets full baseline"):
            assert_refused("--limit", "2", "--results-json", str(self.results))
        for limit in ("0", "-1"):
            with self.subTest(invalid_limit=limit):
                assert_refused("--limit", limit)

    def test_full_size_smoke_run_stays_separate_and_not_complete(self) -> None:
        self.accept_full_run()
        original = self.results.read_bytes()
        # These scores differ from the baseline's 0.5, so accidental acceptance
        # of the smoke run would change the baseline bytes.
        self.set_mode("smoke-scores")
        result = self.run_cli("--limit", "200")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.results.read_bytes(), original)
        # Smoke-run storage and report fields are incidental; the next full run
        # still compares against the accepted baseline's scores, not the smoke's.
        self.set_mode("improved")
        before = self.output_contents()
        self.accept_full_run()
        comparison = self.comparison(before)
        for key in _METRICS:
            with self.subTest(metric=key):
                row = comparison["aggregate"][f"{key}_mean"]
                self.assertEqual(row["previous"], 0.5)
                self.assertEqual(row["delta"], 0.25)
        for number in range(200):
            with self.subTest(document=number):
                row = comparison["per_document"][f"{number:03}"]["metrics"]["overall"]
                self.assertEqual(row["previous"], 0.5)

    def test_empty_corpus_without_baseline_is_refused_and_writes_no_results(
        self,
    ) -> None:
        for path in (self.bench / "pdfs").glob("*.pdf"):
            path.unlink()
        for path in (self.bench / "ground-truth" / "markdown").glob("*.md"):
            path.unlink()
        for arguments in ((), ("--limit", "5")):
            with self.subTest(arguments=arguments):
                result = self.run_cli(*arguments)
                self.assertNotEqual(result.returncode, 0, result.stdout)
                self.assertTrue(result.stderr)
                self.assertEqual(
                    [p for p in self.output.rglob("results.json")], [], result.stdout
                )
                for report in self.output.rglob("*.json"):
                    self.assertNotEqual(
                        json.loads(report.read_text(encoding="utf-8")).get(
                            "full_corpus"
                        ),
                        True,
                        report,
                    )

    def test_evaluator_interruption_exits_nonzero_and_keeps_baseline_bytes(
        self,
    ) -> None:
        self.accept_full_run()
        original = self.results.read_bytes()
        self.set_mode("interrupt")
        result = self.run_cli()
        self.assertNotEqual(result.returncode, 0, result.stdout)
        self.assertEqual(self.results.read_bytes(), original)
        # The interrupted run leaves the output directory usable.
        self.set_mode("baseline")
        self.assertEqual(self.accept_full_run()["full_corpus"], True)

    def test_later_full_runs_compare_against_the_previous_full_run_after_smoke_runs(
        self,
    ) -> None:
        # Every full run scores each document differently, so deltas taken
        # against a smoke run, an older full run or a corpus mean cannot pass.
        self.set_mode("spread-a")
        self.accept_full_run()
        self.set_mode("smoke-scores")
        smoke = self.run_cli("--limit", "5")
        self.assertEqual(smoke.returncode, 0, smoke.stderr)

        def assert_deltas_reference(
            before: set[bytes], previous_mode: str, current_mode: str
        ) -> None:
            comparison = self.comparison(before)
            for key in _METRICS:
                numbers = [number for number in range(200) if scored(key, number)]
                previous = statistics.mean(
                    spread_score(previous_mode, n) for n in numbers
                )
                current = statistics.mean(
                    spread_score(current_mode, n) for n in numbers
                )
                with self.subTest(scope="aggregate", metric=key):
                    row = comparison["aggregate"][f"{key}_mean"]
                    self.assertAlmostEqual(row["previous"], previous)
                    self.assertAlmostEqual(row["current"], current)
                    self.assertAlmostEqual(row["delta"], current - previous)
            self.assertEqual(
                set(comparison["per_document"]), {f"{n:03}" for n in range(200)}
            )
            for number in range(200):
                document_id = f"{number:03}"
                metrics = comparison["per_document"][document_id]["metrics"]
                for key in _METRICS:
                    row = metrics[key]
                    with self.subTest(scope="document", id=document_id, metric=key):
                        if not scored(key, number):
                            self.assertIsNone(row["previous"])
                            self.assertIsNone(row["delta"])
                            continue
                        previous = spread_score(previous_mode, number)
                        current = spread_score(current_mode, number)
                        self.assertEqual(row["previous"], previous)
                        self.assertEqual(row["delta"], current - previous)

        self.set_mode("spread-b")
        before = self.output_contents()
        self.accept_full_run()
        assert_deltas_reference(before, "spread-a", "spread-b")

        self.set_mode("smoke-scores")
        smoke = self.run_cli("--limit", "200")
        self.assertEqual(smoke.returncode, 0, smoke.stderr)
        self.set_mode("spread-c")
        before = self.output_contents()
        self.accept_full_run()
        assert_deltas_reference(before, "spread-b", "spread-c")


if __name__ == "__main__":
    unittest.main()
