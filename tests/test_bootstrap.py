"""Bootstrap helper tests on synthetic fixtures (no network, no real corpus)."""

import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

import bootstrap_corpus as bc


class BootstrapTests(unittest.TestCase):
    def setUp(self) -> None:
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        (self.root / "pdfs").mkdir(parents=True)
        (self.root / "ground-truth" / "markdown").mkdir(parents=True)
        (self.root / "src").mkdir()
        (self.root / "src" / "evaluator.py").write_text("# fixture\n")

    def write_doc(self, stem: str, body: bytes = b"%PDF-fixture") -> None:
        (self.root / "pdfs" / f"{stem}.pdf").write_bytes(body)
        (self.root / "ground-truth" / "markdown" / f"{stem}.md").write_text(
            f"# {stem}\n"
        )

    def test_clone_disables_autocrlf(self) -> None:
        self.assertEqual(
            bc.clone_command("https://example.invalid/bench", Path("corpus")),
            [
                "git",
                "-c",
                "core.autocrlf=false",
                "clone",
                "https://example.invalid/bench",
                "corpus",
            ],
        )

    def test_verify_layout(self) -> None:
        (self.root / "ground-truth" / "reference.json").write_text("{}\n")
        self.assertEqual(bc.verify_layout(self.root), [])
        (self.root / "src" / "evaluator.py").unlink()
        self.assertEqual(
            bc.verify_layout(self.root), [str(Path("src/evaluator.py"))]
        )

    def test_verify_selection_requires_200_matched(self) -> None:
        self.write_doc("a")
        self.write_doc("b")
        self.assertTrue(bc.verify_selection(self.root))
        for number in range(200):
            self.write_doc(f"{number:03}")
        (self.root / "pdfs" / "a.pdf").unlink()
        (self.root / "pdfs" / "b.pdf").unlink()
        (self.root / "ground-truth" / "markdown" / "a.md").unlink()
        (self.root / "ground-truth" / "markdown" / "b.md").unlink()
        self.assertEqual(bc.verify_selection(self.root), [])
        (self.root / "pdfs" / "000.pdf").unlink()
        self.assertTrue(bc.verify_selection(self.root))

    def test_verify_digests_roundtrip_and_fail_closed(self) -> None:
        self.write_doc("a")
        self.write_doc("b")
        (self.root / "ground-truth" / "reference.json").write_text("{}\n")
        expected = {
            "corpus": bc.corpus_digests(self.root),
            "evaluator_sha256": bc.evaluator_sha256(self.root),
            "reference_sha256": bc.file_sha256(
                self.root / "ground-truth" / "reference.json"
            ),
        }
        # JSON round-trip, as pins/expected.json is consumed.
        expected = json.loads(json.dumps(expected))
        self.assertEqual(bc.verify_digests(self.root, expected), [])
        (self.root / "pdfs" / "a.pdf").write_bytes(b"%PDF-tampered")
        problems = bc.verify_digests(self.root, expected)
        self.assertEqual(len(problems), 1)
        self.assertIn("a", problems[0])
        (self.root / "src" / "extra.py").write_text("# new module\n")
        problems = bc.verify_digests(self.root, expected)
        self.assertTrue(any("evaluator_sha256" in p for p in problems))


if __name__ == "__main__":
    unittest.main()
