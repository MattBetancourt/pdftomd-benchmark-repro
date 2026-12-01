#!/usr/bin/env python3
"""Liteparse 2.16.0 peer runner for the benchmark-repro corpus.

Frozen as-run comparison row (NOT current upstream): liteparse 2.16.0, tag
``python-v2.16.0``, commit ``9f17a9d979a82eaeae5ab9e8f23fb160ed5d1b8e``.

As-run extraction settings (dossier ``peers/liteparse.md:23``,
score-matrix ``:60-61``)::

    LiteParse(output_format="markdown", image_mode="off", ocr_enabled=False,
              extract_links=False, quiet=True)
    lp.parse(path).text  ->  <out>/markdown/<id>.md

Text-layer rules on PDFium (``chromium/8058`` bundled in the wheel); OCR off;
no models. All other settings are package defaults. Bench-root resolution,
corpus selection, provenance, and scoring helpers are reused from the ported
``benchmark_pdftomd`` runner; only the extractor and peer env record are
liteparse-specific.

Writes predictions to ``<out>/markdown/<id>.md`` and ``results.json`` to
``<out>/results.json`` (default out: ``<bench-root>/prediction/liteparse``).
"""

from __future__ import annotations

import argparse
import importlib
import importlib.metadata
import importlib.util
import json
import logging
import math
import os
import platform
import sys
import time
from collections.abc import Sequence
from contextlib import ExitStack
from pathlib import Path
from typing import Any

# Reuse the ported runner's bench-root, provenance, and scoring helpers.
# This file lives at benchmark-repro/runners/; the ported runner is the
# sibling benchmark-repro/scripts/benchmark_pdftomd.py in staging.
_RUNNERS_DIR = Path(__file__).resolve().parent
_PORTED_RUNNER = _RUNNERS_DIR.parent / "scripts" / "benchmark_pdftomd.py"
if _PORTED_RUNNER.is_file() and str(_PORTED_RUNNER.parent) not in sys.path:
    sys.path.insert(0, str(_PORTED_RUNNER.parent))
try:
    import benchmark_pdftomd as _port  # type: ignore[import-not-found]
except ImportError as exc:  # pragma: no cover - staging layout guard
    raise SystemExit(
        f"Cannot import the ported runner from {_PORTED_RUNNER.parent}: {exc}"
    ) from exc

ENGINE = "liteparse"
ENGINE_VERSION = "2.16.0"
ENGINE_TAG = "python-v2.16.0"
ENGINE_COMMIT = "9f17a9d979a82eaeae5ab9e8f23fb160ed5d1b8e"
ENGINE_OPTIONS: dict[str, Any] = {
    "output_format": "markdown",
    "image_mode": "off",
    "ocr_enabled": False,
    "extract_links": False,
    "quiet": True,
}
# Dossier peers/liteparse.md: Rust core on PDFium chromium/8058 (crates/pdfium-sys
# build.rs); no parsing models. Optional OCR paths are unused in the bench run.
ENGINE_PDFIUM = "chromium/8058 (bundled in wheel)"
ENGINE_DEVICE = "CPU; OCR disabled; no models"
DEFAULT_NAME = "liteparse"


def parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    p = argparse.ArgumentParser(
        description="Run pinned liteparse 2.16.0 against the opendataloader-bench "
        "corpus and score it with the bench evaluator. Defaults reproduce the "
        "locked as-run settings."
    )
    p.add_argument(
        "--bench-root",
        type=Path,
        default=None,
        help=f"Bench root (default: ${_port.BENCH_ROOT_ENV}, then known repo-relative locations).",
    )
    p.add_argument(
        "--out",
        type=Path,
        default=None,
        help="Run output dir (default: <bench-root>/prediction/liteparse). "
        "Predictions go in markdown/; results.json goes in the dir root.",
    )
    p.add_argument(
        "--limit",
        type=int,
        default=None,
        help="Only process the first N documents (smoke test).",
    )
    p.add_argument(
        "--evaluator-deps",
        type=Path,
        default=None,
        help=f"Dir providing rapidfuzz/apted if not installed (default: ${_port.EVAL_DEPS_ENV}, then known locations).",
    )
    p.add_argument(
        "--skip-existing",
        action="store_true",
        help="Reuse existing non-empty predictions instead of re-extracting (config NOT guaranteed).",
    )
    p.add_argument(
        "--name",
        default=None,
        help="Prediction/run label (default: liteparse).",
    )
    p.add_argument(
        "--expected",
        type=Path,
        default=None,
        help="Expected-digests JSON (default: pins/expected.json).",
    )
    p.add_argument(
        "--no-digest-check",
        action="store_true",
        help="Skip expected-digest verification (synthetic fixtures only).",
    )
    p.add_argument(
        "--compare",
        type=Path,
        default=None,
        help="Explicit baseline (default: the previous successful results.json in this output directory).",
    )
    p.add_argument(
        "--tolerance",
        type=float,
        default=1e-6,
        help="Tolerance for each per-document metric delta (default: 1e-6).",
    )
    p.add_argument("--verbose", "-v", action="store_true", help="Debug logging.")
    return p.parse_args(argv)


def _extract_with_liteparse(pdf: Path, **options: Any) -> str:
    """Extract one PDF via the pinned LiteParse, constructed lazily once."""
    state: dict[str, Any] = _extract_with_liteparse.__dict__.setdefault("_state", {})  # type: ignore[attr-defined]
    parse = state.get("parse")
    if parse is None:
        try:
            liteparse = importlib.import_module("liteparse")
        except ImportError as exc:
            raise RuntimeError(
                "liteparse is not installed; install pins/locks/liteparse.txt "
                f"(liteparse=={ENGINE_VERSION}) to run this peer row"
            ) from exc
        parse = state["parse"] = liteparse.LiteParse(**options).parse
    return str(parse(str(pdf)).text)


def _peer_env() -> dict[str, Any]:
    """Frozen peer env record for results.json (version/commit/deps/models)."""
    try:
        installed = importlib.metadata.version("liteparse")
    except importlib.metadata.PackageNotFoundError:
        installed = None
    return {
        "engine": ENGINE,
        "engine_version": installed,
        "engine_version_pinned": ENGINE_VERSION,
        "engine_tag": ENGINE_TAG,
        "engine_commit": ENGINE_COMMIT,
        "engine_options": dict(ENGINE_OPTIONS),
        "models": [],
        "models_note": "none; text-layer rules on bundled PDFium",
        "pdfium": ENGINE_PDFIUM,
        "device": ENGINE_DEVICE,
    }


def run_benchmark(args: argparse.Namespace) -> int:
    try:
        bench_root = _port.resolve_bench_root(args.bench_root)
        pdf_files = _port.select_corpus(bench_root, args.limit)
        if args.skip_existing and args.limit is None:
            raise ValueError(
                "--skip-existing is only allowed with --limit for smoke runs"
            )
        if not math.isfinite(args.tolerance) or args.tolerance < 0:
            raise ValueError("--tolerance must be finite and nonnegative")
    except (FileNotFoundError, ValueError) as exc:
        logging.error("%s", exc)
        return 1

    limited = args.limit is not None
    name = args.name or DEFAULT_NAME
    output_dir = (args.out or bench_root / "prediction" / name).resolve()
    if limited:
        output_dir = output_dir / "smoke"
    results_path = (output_dir / "results.json").resolve()
    try:
        with ExitStack() as locks:
            for directory in sorted({output_dir, results_path.parent}):
                locks.enter_context(_port.benchmark_directory_lock(directory))
            return _run_locked(args, bench_root, pdf_files, name, output_dir, results_path)
    except _port.BenchmarkLockedError as exc:
        logging.error("%s", exc)
        return 1


def _run_locked(
    args: argparse.Namespace,
    bench_root: Path,
    pdf_files: Sequence[Path],
    name: str,
    output_dir: Path,
    results_path: Path,
) -> int:
    orig_env = dict(os.environ)
    orig_sys_path = list(sys.path)
    try:
        return _run_execution(
            args, bench_root, pdf_files, name, output_dir, results_path
        )
    finally:
        os.environ.clear()
        os.environ.update(orig_env)
        sys.path[:] = orig_sys_path


def _run_execution(
    args: argparse.Namespace,
    bench_root: Path,
    pdf_files: Sequence[Path],
    name: str,
    output_dir: Path,
    results_path: Path,
) -> int:
    limited = args.limit is not None
    baseline_path = args.compare or (results_path if results_path.is_file() else None)
    previous = None
    if baseline_path is not None:
        previous = json.loads(baseline_path.read_text(encoding="utf-8"))
        if (
            limited
            and results_path.is_file()
            and json.loads(results_path.read_text(encoding="utf-8")).get("full_corpus")
        ):
            logging.error("Smoke results must not overwrite a full-corpus results file")
            return 1

    try:
        evaluator = _port.import_evaluator(
            bench_root, _port.find_evaluator_deps(args.evaluator_deps)
        )
    except (ImportError, RuntimeError) as exc:
        logging.error("%s", exc)
        return 1
    if importlib.util.find_spec("liteparse") is None:
        logging.error(
            "liteparse is not installed; install pins/locks/liteparse.txt "
            f"(liteparse=={ENGINE_VERSION}) to run this peer row"
        )
        return 1

    options = dict(ENGINE_OPTIONS)
    inputs = _port.input_provenance(bench_root, list(pdf_files), False)
    if not args.no_digest_check:
        digest_problems = _port.verify_expected_digests(
            args.expected or _port.DEFAULT_EXPECTED_JSON, pdf_files, inputs
        )
        if digest_problems:
            for problem in digest_problems:
                logging.error("%s", problem)
            return 1

    pred_dir = output_dir / "markdown"
    logging.info(
        "Bench root: %s | %d docs | options: %s", bench_root, len(pdf_files), options
    )

    started = time.monotonic()
    try:
        records = _port.run_extract_and_evaluate(
            pdf_files,
            bench_root / "ground-truth" / "markdown",
            pred_dir,
            _extract_with_liteparse,
            options,
            evaluator,
            args.skip_existing,
        )
    except RuntimeError as exc:
        logging.error("%s", exc)
        return 1
    elapsed = time.monotonic() - started
    metrics = evaluator._aggregate_document_scores(records)

    gt_tables = _port.load_gt_table_docs(bench_root)
    false_tables = (
        None
        if gt_tables is None
        else _port.find_false_table_docs(
            pred_dir, gt_tables, {p.stem for p in pdf_files}
        )
    )

    dependencies = dict(inputs.get("dependencies", {}))
    peer_env = _peer_env()
    dependencies["liteparse"] = peer_env["engine_version"]
    config = {
        **options,
        "skip_existing": args.skip_existing,
        "limit": args.limit if limited else None,
        "name": name,
    }
    provenance = {
        **inputs,
        "dependencies": dependencies,
        "peer": peer_env,
        "bench_root": str(bench_root),
        "python": platform.python_version(),
        "platform": platform.platform(),
    }
    documents = [_port.record_to_dict(r) for r in records]
    for doc in documents:
        prediction = pred_dir / f"{doc['document_id']}.md"
        doc["prediction_sha256"] = _port.file_sha256(prediction)
    results = _port.build_results(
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
        incomplete_path = output_dir / "incomplete-results.json"
        incomplete_path.write_text(json.dumps(results, indent=2), encoding="utf-8")
        logging.error(
            "Saved incomplete results to %s; previous baseline preserved",
            incomplete_path,
        )
        return 1
    if _port.input_provenance(bench_root, list(pdf_files), False) != inputs:
        logging.error(
            "Corpus, evaluator, or runtime changed during the run; previous baseline preserved"
        )
        return 1

    comparison = (
        _port.compare_results(previous, results, args.tolerance)
        if previous is not None
        else None
    )
    results_path.parent.mkdir(parents=True, exist_ok=True)
    if results_path.is_file():
        history = results_path.parent / "history"
        history.mkdir(parents=True, exist_ok=True)
        archived_path = history / f"{time.time_ns()}.json"
        archived_path.write_bytes(results_path.read_bytes())
        if baseline_path is not None and baseline_path.resolve() == results_path:
            baseline_path = archived_path
    results_path.write_text(json.dumps(results, indent=2), encoding="utf-8")
    comparison_path = results_path.with_name(f"{results_path.stem}.comparison.json")
    text_path = comparison_path.with_suffix(".txt")
    comparison_path.write_text(
        json.dumps(
            {
                "baseline": str(baseline_path) if baseline_path else None,
                "comparison": comparison,
            },
            indent=2,
        ),
        encoding="utf-8",
    )
    report = (
        _port.format_comparison(comparison)
        if comparison is not None
        else "First run: baseline saved; the next run will compare automatically."
    )
    text_path.write_text(report + "\n", encoding="utf-8")

    print(
        json.dumps(
            {
                "config": config,
                "metrics": metrics,
                "false_tables": (results["false_tables"] or {}).get("count"),
                "results_json": str(results_path),
                "comparison_json": str(comparison_path),
                "comparison_text": str(text_path),
            },
            indent=2,
        )
    )

    print(report)
    return 0


def main(argv: Sequence[str] | None = None) -> None:
    args = parse_args(argv)
    logging.basicConfig(
        level=logging.DEBUG if args.verbose else logging.INFO,
        format="%(levelname)s %(message)s",
    )
    sys.exit(run_benchmark(args))


if __name__ == "__main__":
    main()
