#!/usr/bin/env python3
"""Docling 2.155.0 standalone benchmark runner (frozen as-run reproduction).

Converts the 200-PDF opendataloader-bench corpus with bare
``DocumentConverter().convert(...).document.export_to_markdown()`` defaults,
scores the predictions with the bench's own evaluator, and writes a results
JSON recording the full frozen environment next to the scores.

Frozen as-run pins (never latest; re-pinned 2026-12-01): docling 2.155.0
(commit ``4335cd36...``), docling-core 2.108.0, docling-ibm-models 4.0.5,
docling-parse 7.28.0, torch 2.14.1+cpu, RapidOCR 3.10.0 present, EasyOCR
absent, CPU, 4 threads, Python 3.12.10. Model weights: Heron snapshot
``8f39ad3c...`` plus docling-models ``21993208...`` (TableFormer-accurate;
file bytes identical to fc0f2d45).
Full dependency freeze: ``pins/locks/docling.txt``; weight hashes:
``pins/locks/docling-models.json``.

Auto-OCR guard: the executed freeze ships RapidOCR and no EasyOCR. A shared
environment that also installs EasyOCR (e.g. for the ODL hybrid row) can flip
Docling's auto OCR selection, so this runner fails closed when EasyOCR is
importable. Run standalone Docling in its own venv from
``pins/locks/docling.txt``.

Model weights are resolved from the local HuggingFace cache and never
downloaded by this runner's own checks: when the cache holds a pinned repo
without the pinned snapshot (definite drift) or a cached file's SHA-256
mismatches, the runner fails closed. When the cache is empty it warns and
records ``models_verified: false``; prefetch the pinned revisions first::

  huggingface-cli download docling-project/docling-layout-heron \\
      --revision 8f39ad3c0b4c58e9c2d2c84a38465abf757272d8
  huggingface-cli download docling-project/docling-models \\
      --revision 2199320848bb9a8a519d22e4b528185a4f9a6f64

Usage:
  python runners/docling.py --bench-root corpus --out out/docling
  python runners/docling.py --limit 5   # explicit smoke run only
"""

from __future__ import annotations

import argparse
import importlib.metadata
import importlib.util
import json
import logging
import os
import platform
import sys
import time
from collections.abc import Sequence
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent


def _load_base() -> Any:
    """Load shared bench-root, provenance, and scoring helpers."""
    path = REPO_ROOT / "runners" / "pypdftomd.py"
    spec = importlib.util.spec_from_file_location("_pypdftomd_runner", path)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"shared runner helpers missing: {path}")
    module = importlib.util.module_from_spec(spec)
    sys.modules.setdefault("_pypdftomd_runner", module)
    spec.loader.exec_module(module)
    return module


base = _load_base()

RUNNER_NAME = "docling"

DOCLING_VERSION = "2.155.0"
DOCLING_COMMIT = "4335cd36b13d927a3d3bc71d6b08e351251e6ff4"
DOCLING_CORE_VERSION = "2.108.0"
DOCLING_CORE_COMMIT = "5b767924cced614163e893d87612f4f674fc99d6"
DOCLING_IBM_MODELS_VERSION = "4.0.5"
DOCLING_IBM_MODELS_COMMIT = "57007cf73aee7b0f923889bc8ab208aef74c66e7"
DOCLING_PARSE_VERSION = "7.28.0"
DOCLING_PARSE_COMMIT = "2c1d10652dc294a3028aedc45c96b92c7265dd9d"
TORCH_VERSION = "2.14.1+cpu"
RAPIDOCR_VERSION = "3.10.0"
THREADS = 4
DEVICE = "cpu"

MODEL_PINS = REPO_ROOT / "pins" / "locks" / "docling-models.json"


def apply_environment() -> None:
    """Set the as-run device/thread environment (mirrors the scored run)."""
    os.environ["DOCLING_DEVICE"] = DEVICE
    os.environ["CUDA_VISIBLE_DEVICES"] = "-1"
    os.environ.setdefault("OMP_NUM_THREADS", str(THREADS))
    os.environ.setdefault("DOCLING_NUM_THREADS", str(THREADS))


def _installed_version(dist: str) -> str | None:
    try:
        return importlib.metadata.version(dist)
    except importlib.metadata.PackageNotFoundError:
        return None


def check_environment() -> dict[str, Any]:
    """Fail closed unless the frozen Docling stack is installed.

    Returns the env record stored in results.json.
    """
    stack = {
        "docling": (DOCLING_VERSION, DOCLING_COMMIT),
        "docling-core": (DOCLING_CORE_VERSION, DOCLING_CORE_COMMIT),
        "docling-ibm-models": (DOCLING_IBM_MODELS_VERSION, DOCLING_IBM_MODELS_COMMIT),
        "docling-parse": (DOCLING_PARSE_VERSION, DOCLING_PARSE_COMMIT),
        "torch": (TORCH_VERSION, None),
        "rapidocr": (RAPIDOCR_VERSION, None),
    }
    packages: dict[str, Any] = {}
    for dist, (pinned, commit) in stack.items():
        installed = _installed_version(dist)
        if installed != pinned:
            raise RuntimeError(
                f"{dist}=={pinned} required (frozen as-run), found {installed}; "
                f"install pins/locks/docling.txt in a dedicated venv"
            )
        entry: dict[str, Any] = {"version": installed}
        if commit is not None:
            entry["commit"] = commit
        packages[dist] = entry
    if importlib.util.find_spec("easyocr") is not None:
        raise RuntimeError(
            "EasyOCR is importable, but the frozen Docling row ran with EasyOCR "
            "absent; its presence can flip Docling's auto OCR selection away "
            "from RapidOCR. Re-run in a venv without EasyOCR "
            "(pins/locks/docling.txt)."
        )
    return {
        "engine": RUNNER_NAME,
        "engine_version": DOCLING_VERSION,
        "engine_commit": DOCLING_COMMIT,
        "device": DEVICE,
        "threads": THREADS,
        "ocr": {"mode": "auto", "rapidocr": RAPIDOCR_VERSION, "easyocr": "absent"},
        "packages": packages,
    }


def _hf_hub_dir() -> Path:
    if os.environ.get("HF_HOME"):
        return Path(os.environ["HF_HOME"]) / "hub"
    return Path.home() / ".cache" / "huggingface" / "hub"


def verify_model_cache() -> dict[str, Any]:
    """Verify pinned weight snapshots in the local HF cache; never downloads.

    Fails closed on definite drift (repo cached without the pinned snapshot,
    or a cached file hash mismatch). An empty cache only warns: prefetch the
    pinned revisions (see module docstring) before the run.
    """
    try:
        pins = json.loads(MODEL_PINS.read_text(encoding="utf-8"))
    except OSError as exc:
        raise RuntimeError(f"cannot read model pins from {MODEL_PINS}: {exc}")
    hub = _hf_hub_dir()
    checked = 0
    for entry in pins.get("huggingface", []):
        repo_dir = hub / entry["cache_dir"]
        snap_dir = repo_dir / "snapshots" / entry["snapshot"]
        if not repo_dir.is_dir():
            continue  # Nothing cached: warn once below, do not fail.
        if not snap_dir.is_dir():
            raise RuntimeError(
                f"HF cache has {entry['repo']} but not pinned snapshot "
                f"{entry['snapshot']}; prefetch the pinned revision "
                "(see runners/docling.py docstring) to avoid drifted weights"
            )
        path = snap_dir / entry["file"].replace("\\", "/")
        if not path.is_file():
            raise RuntimeError(f"pinned weight file missing from cache: {path}")
        digest = base.file_sha256(path)
        if digest != entry["sha256"]:
            raise RuntimeError(
                f"weight hash mismatch for {entry['repo']}:{entry['file']}: "
                f"cache has {digest}, pinned {entry['sha256']}"
            )
        checked += 1
    rapidocr_files = _verify_rapidocr_weights(pins.get("rapidocr", {}).get("files", []))
    verified = checked == len(pins.get("huggingface", [])) and checked > 0
    if not verified:
        logging.warning(
            "Pinned Docling weights not found in the HF cache (%s); the run "
            "will fetch library defaults, which may drift from the frozen "
            "revisions. Prefetch the pinned snapshots first (see docstring).",
            hub,
        )
    return {
        "pins_file": str(MODEL_PINS.relative_to(REPO_ROOT)),
        "snapshots": {
            e["repo"]: e["snapshot"] for e in pins.get("huggingface", [])
        },
        "files_checked": checked,
        "rapidocr_files_checked": rapidocr_files,
        "verified": verified,
    }


def _verify_rapidocr_weights(files: list[dict[str, Any]]) -> int:
    """Best-effort hash check of RapidOCR ONNX weights; fails on mismatch."""
    spec = importlib.util.find_spec("rapidocr")
    if spec is None or spec.origin is None:
        return 0
    checked = 0
    for entry in files:
        name = entry["file"].replace("\\", "/").rsplit("/", 1)[-1]
        hits = sorted(Path(spec.origin).parent.rglob(name))
        if not hits:
            continue
        digest = base.file_sha256(hits[0])
        if digest != entry["sha256"]:
            raise RuntimeError(
                f"RapidOCR weight hash mismatch for {name}: cache has {digest}, "
                f"pinned {entry['sha256']}"
            )
        checked += 1
    return checked


def run_convert_and_evaluate(
    pdf_files: Sequence[Path],
    gt_dir: Path,
    out_dir: Path,
    evaluator: Any,
) -> list[Any]:
    """Convert each PDF with bare DocumentConverter defaults and score it."""
    from docling.datamodel.base_models import InputFormat
    from docling.document_converter import DocumentConverter

    pred_dir = out_dir / "markdown"
    pred_dir.mkdir(parents=True, exist_ok=True)
    converter = DocumentConverter()
    effective = (
        converter.format_to_options[InputFormat.PDF].pipeline_options.model_dump(
            mode="python"
        )
    )
    (out_dir / "effective-pdf-options.json").write_text(
        json.dumps(effective, indent=2, default=str), encoding="utf-8"
    )
    docs_path = out_dir / "documents.jsonl"
    if docs_path.exists():
        docs_path.unlink()
    records = []
    with docs_path.open("a", encoding="utf-8") as handle:
        for idx, pdf in enumerate(pdf_files, 1):
            pred = pred_dir / f"{pdf.stem}.md"
            gt = gt_dir / pred.name
            if not gt.is_file():
                raise RuntimeError(f"Ground truth file missing: {gt}")
            if pred.exists():
                pred.unlink()
            record: dict[str, Any] = {
                "doc_id": pdf.stem,
                "source_sha256": base.file_sha256(pdf),
            }
            started = time.monotonic()
            try:
                result = converter.convert(pdf)
                record["conversion_status"] = str(result.status)
                if record["conversion_status"] != "ConversionStatus.SUCCESS":
                    raise RuntimeError(
                        f"non-success Docling conversion: {result.status}; "
                        f"errors={result.errors}"
                    )
                pred.write_text(
                    result.document.export_to_markdown(), encoding="utf-8"
                )
                record.update(
                    status="ok",
                    markdown_bytes=pred.stat().st_size,
                    markdown_sha256=base.file_sha256(pred),
                )
            except Exception as exc:
                record.update(status="failed", error=repr(exc))
                record["seconds"] = time.monotonic() - started
                handle.write(json.dumps(record) + "\n")
                raise
            record["seconds"] = time.monotonic() - started
            handle.write(json.dumps(record) + "\n")
            scored = evaluator._evaluate_single_document(pdf.stem, gt, pred)
            records.append(scored)
            if idx % 25 == 0 or idx == len(pdf_files):
                logging.info(
                    "[%d/%d] %s (%.2fs) overall=%s",
                    idx,
                    len(pdf_files),
                    pdf.stem,
                    record["seconds"],
                    scored.overall,
                )
    return records


def parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    p = argparse.ArgumentParser(
        description="Run frozen Docling 2.155.0 against the opendataloader-bench "
        "corpus and score it with the bench evaluator."
    )
    p.add_argument(
        "--bench-root",
        type=Path,
        default=None,
        help=f"Bench root (default: ${base.BENCH_ROOT_ENV}, then known repo-relative locations).",
    )
    p.add_argument(
        "--out",
        type=Path,
        default=None,
        help="Run output dir (default: <bench-root>/prediction/docling). Predictions go in markdown/.",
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
        help=f"Dir providing rapidfuzz/apted if not installed (default: ${base.EVAL_DEPS_ENV}, then known locations).",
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
    p.add_argument("--verbose", "-v", action="store_true", help="Debug logging.")
    return p.parse_args(argv)


def _fingerprint(
    bench_root: Path, pdf_files: Sequence[Path], env: dict[str, Any]
) -> dict[str, Any]:
    inputs = base.input_provenance(bench_root, pdf_files)
    inputs["dependencies"] = {
        name: info["version"] for name, info in env["packages"].items()
    }
    return inputs


def run(args: argparse.Namespace) -> int:
    try:
        bench_root = base.resolve_bench_root(args.bench_root)
        pdf_files = base.select_corpus(bench_root, args.limit)
    except (FileNotFoundError, ValueError) as exc:
        logging.error("%s", exc)
        return 1

    limited = args.limit is not None
    out_dir = (args.out or bench_root / "prediction" / RUNNER_NAME).resolve()
    if limited:
        out_dir = out_dir / "smoke"
    results_path = out_dir / "results.json"
    try:
        with base.benchmark_directory_lock(out_dir):
            return _run_locked(args, bench_root, pdf_files, out_dir, results_path)
    except base.BenchmarkLockedError as exc:
        logging.error("%s", exc)
        return 1


def _run_locked(
    args: argparse.Namespace,
    bench_root: Path,
    pdf_files: Sequence[Path],
    out_dir: Path,
    results_path: Path,
) -> int:
    if limited := args.limit is not None:
        if results_path.is_file() and json.loads(
            results_path.read_text(encoding="utf-8")
        ).get("full_corpus"):
            logging.error("Smoke results must not overwrite a full-corpus results file")
            return 1

    apply_environment()
    try:
        env = check_environment()
        models = verify_model_cache()
        evaluator = base.import_evaluator(
            bench_root, base.find_evaluator_deps(args.evaluator_deps)
        )
    except (ImportError, RuntimeError) as exc:
        logging.error("%s", exc)
        return 1

    inputs = _fingerprint(bench_root, pdf_files, env)
    if not args.no_digest_check:
        digest_problems = base.verify_expected_digests(
            args.expected or base.DEFAULT_EXPECTED_JSON, pdf_files, inputs
        )
        if digest_problems:
            for problem in digest_problems:
                logging.error("%s", problem)
            return 1

    logging.info(
        "Bench root: %s | %d docs | docling %s (%s) | device=%s threads=%s",
        bench_root,
        len(pdf_files),
        DOCLING_VERSION,
        DOCLING_COMMIT[:9],
        DEVICE,
        THREADS,
    )
    started = time.monotonic()
    try:
        records = run_convert_and_evaluate(
            pdf_files,
            bench_root / "ground-truth" / "markdown",
            out_dir,
            evaluator,
        )
    except Exception as exc:
        logging.error("Conversion failed: %s", exc)
        return 1
    elapsed = time.monotonic() - started
    metrics = evaluator._aggregate_document_scores(records)

    gt_tables = base.load_gt_table_docs(bench_root)
    false_tables = (
        None
        if gt_tables is None
        else base.find_false_table_docs(
            out_dir / "markdown", gt_tables, {p.stem for p in pdf_files}
        )
    )

    config = {
        "engine": RUNNER_NAME,
        "engine_version": DOCLING_VERSION,
        "engine_commit": DOCLING_COMMIT,
        "converter": "DocumentConverter() defaults",
        "options": {"DocumentConverter": "defaults"},
        "device": DEVICE,
        "threads": THREADS,
        "ocr": env["ocr"],
        "limit": args.limit if limited else None,
        "name": RUNNER_NAME,
    }
    provenance = {
        **inputs,
        **env,
        "models": models,
        "bench_root": str(bench_root),
        "python": platform.python_version(),
        "platform": platform.platform(),
    }
    documents = [base.record_to_dict(r) for r in records]
    for doc in documents:
        prediction = out_dir / "markdown" / f"{doc['document_id']}.md"
        doc["prediction_sha256"] = base.file_sha256(prediction)
    results = base.build_results(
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
        incomplete_path = out_dir / "incomplete-results.json"
        incomplete_path.write_text(json.dumps(results, indent=2), encoding="utf-8")
        logging.error("Saved incomplete results to %s", incomplete_path)
        return 1
    if _fingerprint(bench_root, pdf_files, env) != inputs:
        logging.error("Corpus or evaluator changed during the run")
        return 1

    results_path.write_text(json.dumps(results, indent=2), encoding="utf-8")
    print(
        json.dumps(
            {
                "config": config,
                "metrics": metrics,
                "false_tables": (results["false_tables"] or {}).get("count"),
                "models_verified": models["verified"],
                "results_json": str(results_path),
            },
            indent=2,
        )
    )
    return 0


def main(argv: Sequence[str] | None = None) -> None:
    args = parse_args(argv)
    logging.basicConfig(
        level=logging.DEBUG if args.verbose else logging.INFO,
        format="%(levelname)s %(message)s",
    )
    sys.exit(run(args))


if __name__ == "__main__":
    main()
