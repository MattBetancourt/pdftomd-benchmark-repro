#!/usr/bin/env python3
"""Clone the benchmark corpus at the pinned commit and verify its integrity.

Fetches ``opendataloader-bench`` at the pinned commit, checks the expected
layout and the exact-200 document selection, then verifies per-file corpus
digests plus the evaluator and reference digests against
``pins/expected.json``. Fails closed on any mismatch: fix the checkout, never
the pins.

Usage:
  python scripts/bootstrap_corpus.py
  python scripts/bootstrap_corpus.py --dest corpus
"""

from __future__ import annotations

import argparse
import hashlib
import json
import subprocess
import sys
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
BENCH_URL = "https://github.com/opendataloader-project/opendataloader-bench"
BENCH_COMMIT = "7af1d8f4d0c09f51ea1a5c6ba5f66e993286d109"
DEFAULT_DEST = REPO_ROOT / "corpus"
DEFAULT_EXPECTED = REPO_ROOT / "pins" / "expected.json"
EXPECTED_DOC_COUNT = 200


def clone_command(url: str, dest: Path) -> list[str]:
    """Clone with CRLF conversion disabled: the runner hashes raw bytes."""
    return ["git", "-c", "core.autocrlf=false", "clone", url, str(dest)]


def verify_layout(root: Path) -> list[str]:
    """Missing layout entries (empty when the root is valid)."""
    required = (
        root / "pdfs",
        root / "ground-truth" / "markdown",
        root / "src" / "evaluator.py",
    )
    return [str(p.relative_to(root)) for p in required if not p.exists()]


def verify_selection(root: Path) -> list[str]:
    """Corpus selection problems (empty when exactly 200 matched PDFs)."""
    pdfs = sorted((root / "pdfs").glob("*.pdf"))
    truth_ids = {p.stem for p in (root / "ground-truth" / "markdown").glob("*.md")}
    pdf_ids = {p.stem for p in pdfs}
    if len(pdfs) != EXPECTED_DOC_COUNT or pdf_ids != truth_ids:
        return [
            f"expected {EXPECTED_DOC_COUNT} PDFs with matching ground truth; "
            f"found {len(pdfs)} PDFs and {len(truth_ids)} ground-truth files"
        ]
    return []


def file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def corpus_digests(root: Path) -> dict[str, dict[str, str]]:
    """Per-file PDF + ground-truth hashes (same method as the runner)."""
    return {
        p.stem: {
            "pdf": file_sha256(p),
            "ground_truth": file_sha256(
                root / "ground-truth" / "markdown" / f"{p.stem}.md"
            ),
        }
        for p in sorted((root / "pdfs").glob("*.pdf"))
    }


def evaluator_sha256(root: Path) -> str:
    """SHA-256 of the path->hash map over every ``src/**/*.py`` file."""
    files = {
        str(p.relative_to(root / "src")): file_sha256(p)
        for p in sorted((root / "src").rglob("*.py"))
    }
    return hashlib.sha256(json.dumps(files, sort_keys=True).encode()).hexdigest()


def verify_digests(root: Path, expected: dict[str, Any]) -> list[str]:
    """Digest mismatches against pins (empty when everything matches)."""
    problems = []
    actual = corpus_digests(root)
    for stem, hashes in sorted(expected.get("corpus", {}).items()):
        if actual.get(stem) != hashes:
            problems.append(f"corpus digest mismatch for {stem}")
    for key, value in (
        ("evaluator_sha256", evaluator_sha256(root)),
        ("reference_sha256", file_sha256(root / "ground-truth" / "reference.json")),
    ):
        if expected.get(key) != value:
            problems.append(f"{key} mismatch: got {value}")
    return problems


def bench_commit(root: Path) -> str | None:
    try:
        out = subprocess.run(
            ["git", "rev-parse", "HEAD"],
            cwd=root,
            capture_output=True,
            text=True,
            check=True,
            timeout=30,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    return out.stdout.strip()


def ensure_checkout(dest: Path) -> str | None:
    """Clone + pin the bench, or reuse an already-pinned checkout. Returns error."""
    if not dest.exists():
        clone = subprocess.run(
            clone_command(BENCH_URL, dest), capture_output=True, text=True, timeout=600
        )
        if clone.returncode != 0:
            return f"clone failed: {clone.stderr.strip()}"
        checkout = subprocess.run(
            ["git", "checkout", BENCH_COMMIT],
            cwd=dest,
            capture_output=True,
            text=True,
            timeout=120,
        )
        if checkout.returncode != 0:
            return f"checkout {BENCH_COMMIT} failed: {checkout.stderr.strip()}"
    commit = bench_commit(dest)
    if commit != BENCH_COMMIT:
        return (
            f"{dest} is at {commit}, not the pinned {BENCH_COMMIT}; "
            "remove it and re-run bootstrap"
        )
    return None


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Clone the benchmark corpus at its pinned commit and verify digests."
    )
    parser.add_argument(
        "--dest", type=Path, default=DEFAULT_DEST, help="Bench checkout dir."
    )
    parser.add_argument(
        "--expected", type=Path, default=DEFAULT_EXPECTED, help="Expected-digests JSON."
    )
    args = parser.parse_args(argv)

    error = ensure_checkout(args.dest)
    if error is not None:
        print(f"bootstrap failed: {error}", file=sys.stderr)
        return 1
    problems = verify_layout(args.dest) + verify_selection(args.dest)
    if problems:
        for problem in problems:
            print(f"bootstrap failed: {problem}", file=sys.stderr)
        return 1
    try:
        expected = json.loads(args.expected.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        print(f"bootstrap failed: cannot read {args.expected}: {exc}", file=sys.stderr)
        return 1
    digest_problems = verify_digests(args.dest, expected)
    if digest_problems:
        for problem in digest_problems[:10]:
            print(f"bootstrap failed: {problem}", file=sys.stderr)
        if len(digest_problems) > 10:
            print(
                f"bootstrap failed: ... and {len(digest_problems) - 10} more",
                file=sys.stderr,
            )
        return 1

    print(f"bench commit: {BENCH_COMMIT}")
    print(f"evaluator_sha256: {expected['evaluator_sha256']}")
    print(f"reference_sha256: {expected['reference_sha256']}")
    print(f"corpus: {EXPECTED_DOC_COUNT} PDFs verified")
    print(f"scored python: {expected.get('python')}")
    print(f"scored extractor deps: {expected.get('extractor', {}).get('runtime_deps')}")
    print(f"scored evaluator deps: {expected.get('evaluator_deps')}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
