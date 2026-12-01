"""Guard: no corpus PDFs or bench checkout ever lands in this tree."""

import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


class NoPdfsTests(unittest.TestCase):
    def test_no_pdfs_or_corpus_checkout(self) -> None:
        pdfs = sorted(p for p in ROOT.rglob("*.pdf") if p.is_file())
        self.assertEqual(pdfs, [])
        self.assertFalse((ROOT / "corpus").exists())


if __name__ == "__main__":
    unittest.main()
