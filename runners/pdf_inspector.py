#!/usr/bin/env python3
"""Reproducible OpenDataLoader 200-document benchmark runner for pdf-inspector.

Frozen as-run comparison at the pinned release below -- reproducing this
benchmark means reproducing this exact version, never a newer release.

Pinned engine: pdf-inspector 1.25.2
(v1.25.2, commit ef52f77850b29189048797a48b24862251f54fe7).
Upstream: https://github.com/firecrawl/pdf-inspector (MIT code).

As-run extraction settings (the scored configuration, encoded here):
  process_pdf(str(path)), writing ``result.markdown or ""``.
  Default Full mode, Fidelity Markdown profile: headings, lists, code,
  bold, italic, underline, URL formatting, hyphen repair, page-number
  removal and furniture stripping enabled; image placeholders and page
  markers disabled. Text-layer rules, no models, no OCR call.

Requires the full 200-PDF corpus unless ``--limit`` explicitly selects a
smoke run. Scores predictions with the bench's own ``evaluator`` module
(no reimplemented metrics) and writes a results JSON recording the full
configuration and environment next to the scores.

Bench root resolution: ``--bench-root`` > ``OPENDATALOADER_BENCH_ROOT`` >
``corpus/``. Before scoring, corpus, evaluator, and reference digests are
verified against ``pins/expected.json`` (fail closed).

Usage:
  python benchmark-repro/runners/pdf_inspector.py --bench-root corpus --out out/pdf-inspector
  python benchmark-repro/runners/pdf_inspector.py --bench-root corpus --out out/pdf-inspector --limit 5
"""

from __future__ import annotations

import argparse
import dataclasses
import hashlib
import importlib
import importlib.metadata
import json
import logging
import math
import os
import platform
import re
import sys
import time
from collections.abc import Sequence
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent

ENGINE = "pdf-inspector"
ENGINE_VERSION = "1.25.2"
ENGINE_COMMIT = "ef52f77850b29189048797a48b24862251f54fe7"
ENGINE_CALL = "process_pdf(str(path)).markdown"

BENCH_ROOT_ENV = "OPENDATALOADER_BENCH_ROOT"
EVAL_DEPS_ENV = "OPENDATALOADER_EVALUATOR_DEPS"

# Repo-relative candidates, tried in order after the arg and env var.
# ``corpus/`` is the clone-by-commit bench checkout.
KNOWN_BENCH_ROOTS = ("corpus",)
EXPECTED_DOC_COUNT = 200
# Locked-corpus scored-document counts (NID, TEDS, MHS); mismatch fails full runs.
EXPECTED_SCORED_COUNTS = (200, 42, 107)

SEP_PATTERN = re.compile(r"^\s*\|[\s:]*-+[\s:]*\|", re.MULTILINE)


# --------------------------------------------------------------------------- #
# Path resolution / validation
# --------------------------------------------------------------------------- #


def validate_bench_root(root: Path) -> list[str]:
    """Return a list of missing layout entries (empty when the root is valid)."""
    required = (
        root / "pdfs",
        root / "ground-truth" / "markdown",
        root / "src" / "evaluator.py",
    )
    return [str(p.relative_to(root)) for p in required if not p.exists()]


def select_corpus(root: Path, limit: int | None) -> list[Path]:
    """Select smoke inputs or require all 200 PDFs and matching ground truth.

    Raises:
        ValueError: If the selection is empty, incomplete, or has a nonpositive limit.
    """
    if limit is not None and limit <= 0:
        raise ValueError("--limit must be positive; omit it for a full benchmark")
    pdfs = sorted((root / "pdfs").glob("*.pdf"))
    truth_ids = {p.stem for p in (root / "ground-truth" / "markdown").glob("*.md")}
    pdf_ids = {p.stem for p in pdfs}
    if limit is None and (len(pdfs) != EXPECTED_DOC_COUNT or pdf_ids != truth_ids):
        raise ValueError(
            f"Full benchmark requires {EXPECTED_DOC_COUNT} PDFs and matching ground truth; "
            f"found {len(pdfs)} PDFs and {len(truth_ids)} ground-truth files. "
            f"Missing PDFs: {sorted(truth_ids - pdf_ids)}; "
            f"missing ground truth: {sorted(pdf_ids - truth_ids)}. "
            "Use --limit N only for an explicit smoke run."
        )
    selected = pdfs if limit is None else pdfs[:limit]
    if not selected or any(p.stem not in truth_ids for p in selected):
        raise ValueError("No PDFs selected or selected PDFs lack ground truth")
    return selected


def file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def resolve_bench_root(arg: Path | None) -> Path:
    """Resolve the bench root or raise ``FileNotFoundError`` listing what was tried."""
    candidates: list[tuple[str, Path]] = []
    if arg is not None:
        candidates.append(("--bench-root", Path(arg)))
    if os.environ.get(BENCH_ROOT_ENV):
        candidates.append((f"${BENCH_ROOT_ENV}", Path(os.environ[BENCH_ROOT_ENV])))
    for rel in KNOWN_BENCH_ROOTS:
        candidates.append(("known location", REPO_ROOT / rel))

    tried: list[str] = []
    for label, path in candidates:
        missing = validate_bench_root(path)
        if not missing:
            return path.resolve()
        detail = "not found" if not path.exists() else "missing " + ", ".join(missing)
        tried.append(f"  - {label}: {path} ({detail})")
        if label in ("--bench-root", f"${BENCH_ROOT_ENV}"):
            break  # An explicit choice must not silently fall through to a default.
    raise FileNotFoundError(
        "No valid opendataloader-bench root found. Expected layout: pdfs/, "
        "ground-truth/markdown/, src/evaluator.py. Tried:\n" + "\n".join(tried)
    )


# --------------------------------------------------------------------------- #
# Provenance / verification
# --------------------------------------------------------------------------- #


def input_provenance(root: Path, pdfs: Sequence[Path]) -> dict[str, Any]:
    """Fingerprint actual corpus and evaluator files, including uncommitted edits."""
    inputs = {
        p.stem: {
            "pdf": file_sha256(p),
            "ground_truth": file_sha256(
                root / "ground-truth" / "markdown" / f"{p.stem}.md"
            ),
        }
        for p in pdfs
    }
    reference = root / "ground-truth" / "reference.json"
    evaluator_files = {
        str(p.relative_to(root / "src")): file_sha256(p)
        for p in sorted((root / "src").rglob("*.py"))
    }
    dependencies: dict[str, str | None] = {}
    for name in (
        "pdf-inspector",
        "rapidfuzz",
        "apted",
        "lxml",
        "beautifulsoup4",
    ):
        try:
            dependencies[name] = importlib.metadata.version(name)
        except importlib.metadata.PackageNotFoundError:
            dependencies[name] = None
    return {
        "corpus": inputs,
        "reference_sha256": file_sha256(reference) if reference.is_file() else None,
        "evaluator_sha256": hashlib.sha256(
            json.dumps(evaluator_files, sort_keys=True).encode()
        ).hexdigest(),
        "dependencies": dependencies,
    }


DEFAULT_EXPECTED_JSON = REPO_ROOT / "pins" / "expected.json"


def verify_expected_digests(
    expected_path: Path,
    pdf_files: Sequence[Path],
    inputs: dict[str, Any],
) -> list[str]:
    """Compare run inputs against pinned digests; mismatches, empty when clean."""
    try:
        expected = json.loads(expected_path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        return [f"cannot read expected digests from {expected_path}: {exc}"]
    problems: list[str] = []
    for key in ("evaluator_sha256", "reference_sha256"):
        if inputs.get(key) != expected.get(key):
            problems.append(
                f"{key} mismatch: corpus has {inputs.get(key)}, "
                f"expected {expected.get(key)}"
            )
    pinned_corpus = expected.get("corpus", {})
    for pdf in pdf_files:
        if pinned_corpus.get(pdf.stem) != inputs["corpus"].get(pdf.stem):
            problems.append(f"corpus digest mismatch for {pdf.stem}")
    return problems


# --------------------------------------------------------------------------- #
# Extraction / evaluation
# --------------------------------------------------------------------------- #


def extract_markdown(pdf: Path) -> str:
    """Extract one PDF with the pinned as-run call; every output-affecting setting."""
    pdf_inspector = importlib.import_module("pdf_inspector")
    result = pdf_inspector.process_pdf(str(pdf))
    return result.markdown or ""


def check_engine() -> str | None:
    """Return an error message unless the pinned engine is installed, else None."""
    try:
        installed = importlib.metadata.version(ENGINE)
    except importlib.metadata.PackageNotFoundError:
        return (
            f"{ENGINE}=={ENGINE_VERSION} is not installed; "
            f"install the pinned release (commit {ENGINE_COMMIT}), "
            "e.g. pip install -r pins/locks/pdf_inspector.txt"
        )
    if installed != ENGINE_VERSION:
        return (
            f"{ENGINE} version mismatch: installed {installed}, "
            f"required {ENGINE_VERSION} (commit {ENGINE_COMMIT}); "
            "this runner reproduces the frozen as-run version only"
        )
    try:
        module = importlib.import_module("pdf_inspector")
    except ImportError as exc:
        return f"cannot import pdf_inspector despite installed {ENGINE}: {exc}"
    if not hasattr(module, "process_pdf"):
        return (
            f"installed {ENGINE} {installed} has no process_pdf API; "
            f"expected the {ENGINE_VERSION} release (commit {ENGINE_COMMIT})"
        )
    return None


def find_false_table_docs(
    markdown_dir: Path, gt_table_docs: set[str], document_ids: set[str] | None = None
) -> set[str]:
    """Docs whose prediction has a Markdown table separator but no GT table."""
    false_tables: set[str] = set()
    for md_path in sorted(markdown_dir.glob("*.md")):
        if document_ids is not None and md_path.stem not in document_ids:
            continue
        if md_path.stem in gt_table_docs:
            continue
        if SEP_PATTERN.search(md_path.read_text(encoding="utf-8")):
            false_tables.add(md_path.stem)
    return false_tables


def load_gt_table_docs(bench_root: Path) -> set[str] | None:
    ref = bench_root / "ground-truth" / "reference.json"
    if not ref.is_file():
        return None
    data = json.loads(ref.read_text(encoding="utf-8"))
    return {
        name.removesuffix(".pdf")
        for name, doc in data.items()
        if any(el.get("category") == "Table" for el in doc.get("elements", []))
    }


def import_evaluator(bench_root: Path) -> Any:
    """Import the bench's own ``evaluator`` module."""
    paths = [str(bench_root / "src")]
    try:
        importlib.import_module("rapidfuzz")
        importlib.import_module("apted")
    except ImportError:
        deps = os.environ.get(EVAL_DEPS_ENV)
        if not deps:
            raise RuntimeError(
                "rapidfuzz/apted not importable and no evaluator deps dir found; "
                f"install them or set {EVAL_DEPS_ENV}."
            ) from None
        paths.insert(0, deps)
    added_paths: list[str] = []
    for p in reversed(paths):
        if p not in sys.path:
            sys.path.insert(0, p)
            added_paths.append(p)
    try:
        return importlib.import_module("evaluator")
    except Exception:
        for p in added_paths:
            if p in sys.path:
                sys.path.remove(p)
        raise


def run_extract_and_evaluate(
    pdf_files: Sequence[Path],
    gt_dir: Path,
    pred_dir: Path,
    evaluator: Any,
) -> list[Any]:
    """Extract each PDF, write its prediction, and score it with the bench evaluator."""
    pred_dir.mkdir(parents=True, exist_ok=True)
    records = []
    for idx, pdf in enumerate(pdf_files, 1):
        pred = pred_dir / f"{pdf.stem}.md"
        gt = gt_dir / pred.name
        if not gt.is_file():
            raise RuntimeError(f"Ground truth file missing: {gt}")
        t0 = time.monotonic()
        pred.write_text(extract_markdown(pdf), encoding="utf-8")
        record = evaluator._evaluate_single_document(pdf.stem, gt, pred)
        records.append(record)
        if idx % 25 == 0 or idx == len(pdf_files):
            logging.info(
                "[%d/%d] %s (%.2fs) overall=%s",
                idx,
                len(pdf_files),
                pdf.stem,
                time.monotonic() - t0,
                record.overall,
            )
    return records


def record_to_dict(record: Any) -> dict[str, Any]:
    if dataclasses.is_dataclass(record) and not isinstance(record, type):
        return dataclasses.asdict(record)
    return dict(vars(record))


def build_results(
    *,
    config: dict[str, Any],
    metrics: dict[str, Any],
    documents: list[dict[str, Any]],
    false_table_docs: set[str] | None,
    provenance: dict[str, Any],
    elapsed: float,
    limited: bool,
) -> dict[str, Any]:
    counts = (
        metrics.get("nid_count"),
        metrics.get("teds_count"),
        metrics.get("mhs_count"),
    )
    complete = (
        not limited
        and len(documents) == EXPECTED_DOC_COUNT
        and len({d["document_id"] for d in documents}) == EXPECTED_DOC_COUNT
        and all(
            isinstance(d.get("overall"), (int, float))
            and math.isfinite(d["overall"])
            and d.get("prediction_available", True)
            for d in documents
        )
        and counts == EXPECTED_SCORED_COUNTS
        and metrics.get("missing_predictions") == 0
    )
    return {
        "schema_version": 1,
        "timestamp": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        **provenance,
        "config": config,
        "elapsed_seconds": elapsed,
        "full_corpus": complete,
        "metrics": metrics,
        "false_tables": (
            None
            if false_table_docs is None
            else {"count": len(false_table_docs), "documents": sorted(false_table_docs)}
        ),
        "documents": documents,
    }


# --------------------------------------------------------------------------- #
# CLI
# --------------------------------------------------------------------------- #


def parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    p = argparse.ArgumentParser(
        description=f"Run {ENGINE} {ENGINE_VERSION} against the opendataloader-bench "
        "corpus and score it with the bench evaluator. Defaults reproduce the "
        "locked as-run config (default Full mode, Fidelity Markdown profile, "
        "no models, no OCR)."
    )
    p.add_argument(
        "--bench-root",
        type=Path,
        default=None,
        help=f"Bench root (default: ${BENCH_ROOT_ENV}, then known repo-relative locations).",
    )
    p.add_argument(
        "--out",
        type=Path,
        default=None,
        help="Run output dir (default: <bench-root>/prediction/pdf-inspector). "
        "Predictions go in markdown/.",
    )
    p.add_argument(
        "--limit",
        type=int,
        default=None,
        help="Only process the first N documents (smoke test).",
    )
    p.add_argument(
        "--expected",
        type=Path,
        default=None,
        help="Expected-digests JSON (default: pins/expected.json).",
    )
    return p.parse_args(argv)


def run_benchmark(args: argparse.Namespace) -> int:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    try:
        bench_root = resolve_bench_root(args.bench_root)
    except FileNotFoundError as exc:
        logging.error("%s", exc)
        return 1
    try:
        pdf_files = select_corpus(bench_root, args.limit)
    except ValueError as exc:
        logging.error("%s", exc)
        return 1

    limited = args.limit is not None
    output_dir = args.out or (bench_root / "prediction" / ENGINE)
    results_path = output_dir / "results.json"
    if (
        limited
        and results_path.is_file()
        and json.loads(results_path.read_text(encoding="utf-8")).get("full_corpus")
    ):
        logging.error("Smoke results must not overwrite a full-corpus results file")
        return 1

    engine_problem = check_engine()
    if engine_problem is not None:
        logging.error("%s", engine_problem)
        return 1
    try:
        evaluator = import_evaluator(bench_root)
    except (ImportError, RuntimeError) as exc:
        logging.error("%s", exc)
        return 1

    inputs = input_provenance(bench_root, pdf_files)
    digest_problems = verify_expected_digests(
        args.expected or DEFAULT_EXPECTED_JSON, pdf_files, inputs
    )
    if digest_problems:
        for problem in digest_problems:
            logging.error("%s", problem)
        return 1

    pred_dir = output_dir / "markdown"
    logging.info(
        "Bench root: %s | %d docs | engine: %s %s (%s)",
        bench_root,
        len(pdf_files),
        ENGINE,
        ENGINE_VERSION,
        ENGINE_CALL,
    )

    started = time.monotonic()
    try:
        records = run_extract_and_evaluate(
            pdf_files,
            bench_root / "ground-truth" / "markdown",
            pred_dir,
            evaluator,
        )
    except (RuntimeError, AttributeError) as exc:
        logging.error("%s", exc)
        return 1
    elapsed = time.monotonic() - started
    metrics = evaluator._aggregate_document_scores(records)

    gt_tables = load_gt_table_docs(bench_root)
    false_tables = (
        None
        if gt_tables is None
        else find_false_table_docs(pred_dir, gt_tables, {p.stem for p in pdf_files})
    )

    config = {
        "engine": ENGINE,
        "engine_version": ENGINE_VERSION,
        "engine_commit": ENGINE_COMMIT,
        "call": ENGINE_CALL,
        "mode": "Full (default)",
        "profile": "Fidelity Markdown (default)",
        "models": "none",
        "ocr": False,
        "limit": args.limit if limited else None,
    }
    provenance = {
        **inputs,
        "engine_version": ENGINE_VERSION,
        "engine_commit": ENGINE_COMMIT,
        "bench_root": str(bench_root),
        "python": platform.python_version(),
        "platform": platform.platform(),
    }
    documents = [record_to_dict(r) for r in records]
    for doc in documents:
        prediction = pred_dir / f"{doc['document_id']}.md"
        doc["prediction_sha256"] = file_sha256(prediction)
    results = build_results(
        config=config,
        metrics=metrics,
        documents=documents,
        false_table_docs=false_tables,
        provenance=provenance,
        elapsed=elapsed,
        limited=limited,
    )
    if not limited and not results["full_corpus"]:
        logging.error(
            "Corpus counts differ from the locked corpus (docs=%d, nid/teds/mhs=%s/%s/%s, missing=%s)",
            len(records),
            metrics.get("nid_count"),
            metrics.get("teds_count"),
            metrics.get("mhs_count"),
            metrics.get("missing_predictions"),
        )
        return 1
    if input_provenance(bench_root, pdf_files) != inputs:
        logging.error("Corpus or evaluator changed during the run; results discarded")
        return 1

    results_path.parent.mkdir(parents=True, exist_ok=True)
    results_path.write_text(json.dumps(results, indent=2), encoding="utf-8")

    print(
        json.dumps(
            {
                "config": config,
                "metrics": metrics,
                "false_tables": (results["false_tables"] or {}).get("count"),
                "results_json": str(results_path),
            },
            indent=2,
        )
    )
    return 0


def main(argv: Sequence[str] | None = None) -> None:
    args = parse_args(argv)
    sys.exit(run_benchmark(args))


if __name__ == "__main__":
    main()
