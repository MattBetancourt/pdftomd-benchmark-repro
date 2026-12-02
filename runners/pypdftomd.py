#!/usr/bin/env python3
"""Reproducible OpenDataLoader 200-document quality benchmark runner.

Requires the full 200-PDF corpus unless ``--limit`` explicitly selects a smoke run.
Extracts the corpus with the installed ``pypdftomd`` release wheel,
scores the predictions with the bench's own ``evaluator`` module (no
reimplemented metrics) and writes a results JSON that records the full
configuration next to the scores, so runs are comparable.
Each successful run automatically compares against the previous results in its
output directory, archives that baseline, and saves JSON and text delta reports.

Locked benchmark config (the defaults): page_breaks=False, workers=1,
ocr_fallback=False, cache disabled (cache_dir=None, cache env vars cleared).

Bench root resolution: ``--bench-root`` > ``OPENDATALOADER_BENCH_ROOT`` >
``corpus/`` (see ``scripts/bootstrap_corpus.py``). Evaluator dependencies
(rapidfuzz, apted) are taken from the active environment, else
``--evaluator-deps`` > ``OPENDATALOADER_EVALUATOR_DEPS``.

Before scoring, corpus, evaluator, and reference digests are verified against
``pins/expected.json`` unless ``--no-digest-check`` is passed.

Usage:
  python scripts/bootstrap_corpus.py
  python runners/pypdftomd.py
  python runners/pypdftomd.py --limit 5
  python runners/pypdftomd.py --compare previous/results.json
"""

from __future__ import annotations

import argparse
import dataclasses
import hashlib
import importlib
import importlib.metadata
import importlib.util
import inspect
import json
import logging
import math
import os
import platform
import re
import sys
import time
from collections.abc import Callable, Iterator, Mapping, Sequence
from contextlib import ExitStack, contextmanager
from pathlib import Path
from typing import Any, TypedDict

_SCRIPT_DIR = Path(__file__).resolve().parent
REPO_ROOT = _SCRIPT_DIR.parent

BENCH_ROOT_ENV = "OPENDATALOADER_BENCH_ROOT"
EVAL_DEPS_ENV = "OPENDATALOADER_EVALUATOR_DEPS"
# Every cache env var the extractor reads (only the cache dir). Recorded in
# results.json as ``cache_env_vars_cleared`` but excluded from config
# comparability (see NON_MATERIAL_CONFIG_KEYS).
CACHE_ENV_VARS = ("PYPDFTOMD_CACHE_DIR",)
# Config keys that describe the run, not extraction behaviour. Runs that differ
# only in these stay comparable: ``name`` labels the output directory, and the
# cleared-env-var list is runner hygiene whose effect (cache on/off) is
# already compared through ``cache_dir`` and ``cache_enabled``.
NON_MATERIAL_CONFIG_KEYS = frozenset({"name", "cache_env_vars_cleared"})

# Repo-relative candidates, tried in order after the arg and env var.
# ``corpus/`` is the clone-by-commit checkout from bootstrap_corpus.py.
KNOWN_BENCH_ROOTS = ("corpus",)
KNOWN_EVAL_DEPS: tuple[str, ...] = ()
EXPECTED_DOC_COUNT = 200
# Locked-corpus scored-document counts (NID, TEDS, MHS); mismatch fails full runs.
EXPECTED_SCORED_COUNTS = (200, 42, 107)

METRIC_KEYS = ("overall", "nid", "nid_s", "teds", "teds_s", "mhs", "mhs_s")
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


def source_file_sha256(path: Path) -> str:
    """Hash a source file with CRLF normalized to LF, so CRLF and LF hash the same."""
    return hashlib.sha256(path.read_bytes().replace(b"\r\n", b"\n")).hexdigest()


@contextmanager
def _without_script_dir_on_sys_path() -> Iterator[None]:
    """Prevent runners/pypdftomd.py from shadowing the installed pypdftomd package."""
    orig = list(sys.path)
    sys.path[:] = [
        p for p in sys.path if Path(p or ".").resolve() != _SCRIPT_DIR
    ]
    try:
        yield
    finally:
        sys.path[:] = orig


def extractor_sha256() -> str:
    """Fingerprint the installed pypdftomd package, independent of line endings."""
    with _without_script_dir_on_sys_path():
        spec = importlib.util.find_spec("pypdftomd")
    if spec is None or spec.origin is None:
        raise RuntimeError("pypdftomd is not installed")
    pkg_dir = Path(spec.origin).resolve().parent
    return hashlib.sha256(
        json.dumps(
            {
                str(p.relative_to(pkg_dir)): source_file_sha256(p)
                for p in sorted(pkg_dir.rglob("*.py"))
            },
            sort_keys=True,
        ).encode()
    ).hexdigest()


class OCRRuntimeProvenance(TypedDict):
    engine: str
    available: bool
    wrapper_version: str | None
    configured_command: str | None
    binary_path: str | None
    binary_sha256: str | None
    binary_version: str


def ocr_runtime_provenance() -> OCRRuntimeProvenance:
    """Inspect the default Tesseract backend using the loaded extractor's resolver."""
    with _without_script_dir_on_sys_path():
        tesseract = importlib.import_module("pypdftomd.tesseract")
    available, _ = tesseract.probe_ocr_backend("tesseract")
    try:
        wrapper_version = importlib.metadata.version("pytesseract")
    except importlib.metadata.PackageNotFoundError:
        wrapper_version = None
    try:
        binary = Path(tesseract.resolve_tesseract_command()).resolve()
    except tesseract.TesseractBinaryNotFound:
        binary = None
    return {
        "engine": "tesseract",
        "available": available,
        "wrapper_version": wrapper_version,
        "configured_command": os.environ.get("TESSERACT_CMD"),
        "binary_path": str(binary) if binary is not None else None,
        "binary_sha256": file_sha256(binary) if binary is not None else None,
        "binary_version": tesseract.tesseract_binary_version(),
    }


def input_provenance(
    root: Path, pdfs: Sequence[Path], ocr_fallback: bool = False
) -> dict[str, Any]:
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
        "pymupdf",
        "Pillow",
        "pypdf",
        "pdfminer.six",
        "rapidfuzz",
        "apted",
        "lxml",
        "beautifulsoup4",
    ):
        try:
            dependencies[name] = importlib.metadata.version(name)
        except importlib.metadata.PackageNotFoundError:
            dependencies[name] = None
    provenance = {
        "corpus": inputs,
        "reference_sha256": file_sha256(reference) if reference.is_file() else None,
        "evaluator_sha256": hashlib.sha256(
            json.dumps(evaluator_files, sort_keys=True).encode()
        ).hexdigest(),
        "dependencies": dependencies,
    }
    if ocr_fallback:
        provenance["ocr_runtime"] = ocr_runtime_provenance()
    return provenance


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


def resolve_bench_root(
    arg: Path | None,
    env: Mapping[str, str] | None = None,
    repo_root: Path = REPO_ROOT,
) -> Path:
    """Resolve the bench root or raise ``FileNotFoundError`` listing what was tried."""
    env = os.environ if env is None else env
    candidates: list[tuple[str, Path]] = []
    if arg is not None:
        candidates.append(("--bench-root", Path(arg)))
    if env.get(BENCH_ROOT_ENV):
        candidates.append((f"${BENCH_ROOT_ENV}", Path(env[BENCH_ROOT_ENV])))
    for rel in KNOWN_BENCH_ROOTS:
        candidates.append(("known location", repo_root / rel))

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


def find_evaluator_deps(
    arg: Path | None,
    env: Mapping[str, str] | None = None,
    repo_root: Path = REPO_ROOT,
) -> Path | None:
    """Return a directory providing rapidfuzz/apted, or None to use the environment."""
    env = os.environ if env is None else env
    if arg is not None:
        return Path(arg).resolve()
    if env.get(EVAL_DEPS_ENV):
        return Path(env[EVAL_DEPS_ENV]).resolve()
    for rel in KNOWN_EVAL_DEPS:
        path = repo_root / rel
        if path.is_dir():
            return path.resolve()
    return None


# --------------------------------------------------------------------------- #
# Extraction / evaluation
# --------------------------------------------------------------------------- #


def build_extract_options(
    args: argparse.Namespace, extract_fn: Callable[..., Any]
) -> dict[str, Any]:
    """Options passed to ``extract_text_from_pdf``; every output-affecting setting."""
    options: dict[str, Any] = {
        "page_breaks": args.page_breaks,
        "workers": args.workers,
        "ocr_fallback": args.ocr_fallback,
        "cache_dir": str(args.cache_dir) if args.cache_dir else None,
    }
    params = inspect.signature(extract_fn).parameters
    for key in list(options):
        if key not in params:
            if key == "cache_dir" and options[key] is None:
                del options[key]  # Older extractors have no cache to disable.
                continue
            raise RuntimeError(
                f"extract_text_from_pdf has no parameter {key!r}: {params}"
            )
    return options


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


def import_evaluator(bench_root: Path, deps: Path | None) -> Any:
    """Import the bench's own ``evaluator`` module."""
    paths = [str(bench_root / "src")]
    try:
        importlib.import_module("rapidfuzz")
        importlib.import_module("apted")
    except ImportError:
        if deps is None:
            raise RuntimeError(
                "rapidfuzz/apted not importable and no evaluator deps dir found; "
                f"pass --evaluator-deps or set {EVAL_DEPS_ENV}."
            ) from None
        paths.insert(0, str(deps))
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
    extract_fn: Callable[..., str],
    options: dict[str, Any],
    evaluator: Any,
    skip_existing: bool = False,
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
        if skip_existing and pred.is_file() and pred.stat().st_size > 0:
            pass
        else:
            pred.write_text(extract_fn(pdf, **options), encoding="utf-8")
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
# Comparison
# --------------------------------------------------------------------------- #


def compare_results(
    previous: dict[str, Any], current: dict[str, Any], tolerance: float = 1e-6
) -> dict[str, Any]:
    """Compare every document and metric; missing evidence is never unchanged.

    Raises:
        ValueError: If tolerance is invalid or document IDs are duplicated.
    """
    if not math.isfinite(tolerance) or tolerance < 0:
        raise ValueError("Comparison tolerance must be finite and nonnegative")
    prev_score = previous.get("metrics", {}).get("score", {})
    cur_score = current.get("metrics", {}).get("score", {})
    deltas: dict[str, dict[str, float | None]] = {}
    for key in sorted(set(prev_score) | set(cur_score)):
        a, b = prev_score.get(key), cur_score.get(key)
        deltas[key] = {
            "previous": a,
            "current": b,
            "delta": None if a is None or b is None else b - a,
        }
    pf, cf = previous.get("false_tables"), current.get("false_tables")
    false_delta = None
    if pf and cf:
        false_delta = {
            "previous": pf["count"],
            "current": cf["count"],
            "delta": cf["count"] - pf["count"],
            "added_ids": sorted(
                set(cf.get("documents", [])) - set(pf.get("documents", []))
            ),
            "removed_ids": sorted(
                set(pf.get("documents", [])) - set(cf.get("documents", []))
            ),
        }

    prev_docs = {d["document_id"]: d for d in previous.get("documents", [])}
    cur_docs = {d["document_id"]: d for d in current.get("documents", [])}
    if len(prev_docs) != len(previous.get("documents", [])) or len(cur_docs) != len(
        current.get("documents", [])
    ):
        raise ValueError("Duplicate document IDs in comparison input")
    groups: dict[str, list[str]] = {
        key: []
        for key in (
            "improved",
            "regressed",
            "unchanged",
            "unscored",
            "added",
            "removed",
        )
    }
    details: dict[str, dict[str, Any]] = {}
    text_changed: list[str] = []
    text_unverified: list[str] = []
    for doc_id in sorted(prev_docs.keys() | cur_docs.keys()):
        if doc_id not in prev_docs or doc_id not in cur_docs:
            status = "added" if doc_id in cur_docs else "removed"
            groups[status].append(doc_id)
            details[doc_id] = {"status": status, "metrics": {}}
            continue
        old, doc = prev_docs[doc_id], cur_docs[doc_id]
        rows: dict[str, Any] = {}
        for key in METRIC_KEYS:
            a, b = old.get(key), doc.get(key)
            numeric = (
                isinstance(a, (int, float))
                and math.isfinite(a)
                and isinstance(b, (int, float))
                and math.isfinite(b)
            )
            delta = b - a if numeric else None
            if delta is not None:
                status = (
                    "improved"
                    if delta > tolerance
                    else "regressed"
                    if delta < -tolerance
                    else "unchanged"
                )
            elif a is None and b is None and key != "overall":
                status = "not_applicable"
            else:
                status = "unscored"
            rows[key] = {"previous": a, "current": b, "delta": delta, "status": status}
        statuses = {row["status"] for row in rows.values()}
        if (
            old.get("prediction_available") is False
            or doc.get("prediction_available") is False
        ):
            statuses.add("unscored")
        status = next(
            (s for s in ("unscored", "regressed", "improved") if s in statuses),
            "unchanged",
        )
        groups[status].append(doc_id)
        details[doc_id] = {"status": status, "metrics": rows}
        if not old.get("prediction_sha256") or not doc.get("prediction_sha256"):
            text_unverified.append(doc_id)
        elif old["prediction_sha256"] != doc["prediction_sha256"]:
            text_changed.append(doc_id)

    config_differences = {
        key: {
            "previous": previous.get("config", {}).get(key),
            "current": current.get("config", {}).get(key),
        }
        for key in sorted(
            previous.get("config", {}).keys() | current.get("config", {}).keys()
        )
        if key not in NON_MATERIAL_CONFIG_KEYS
        and previous.get("config", {}).get(key) != current.get("config", {}).get(key)
    }
    provenance_differences = {
        key: {"previous": previous.get(key), "current": current.get(key)}
        for key in (
            "corpus",
            "reference_sha256",
            "evaluator_sha256",
            "dependencies",
            "ocr_runtime",
        )
        if previous.get(key) != current.get(key)
    }
    unverified = [
        key
        for key in ("corpus", "evaluator_sha256", "dependencies")
        if not previous.get(key) or not current.get(key)
    ]
    if any(run.get("config", {}).get("ocr_fallback") for run in (previous, current)):
        if not previous.get("ocr_runtime") or not current.get("ocr_runtime"):
            unverified.append("ocr_runtime")
    return {
        "tolerance": tolerance,
        "aggregate": deltas,
        "false_tables": false_delta,
        "documents": {
            **{key: len(ids) for key, ids in groups.items()},
            **{f"{key}_ids": ids for key, ids in groups.items()},
        },
        "per_document": details,
        "markdown_changed_ids": text_changed,
        "markdown_unverified_ids": text_unverified,
        "config_differences": config_differences,
        "provenance_differences": provenance_differences,
        "unverified_provenance": unverified,
        "comparable": not (
            config_differences
            or provenance_differences
            or unverified
            or groups["added"]
            or groups["removed"]
            or groups["unscored"]
        ),
    }


def format_comparison(cmp: dict[str, Any]) -> str:
    lines = ["Comparison vs previous results:"]
    for key, row in cmp["aggregate"].items():
        if row["delta"] is None:
            lines.append(f"  {key:<14} n/a")
        else:
            lines.append(
                f"  {key:<14} {row['previous']:.6f} -> {row['current']:.6f} ({row['delta']:+.6f})"
            )
    if cmp["false_tables"]:
        ft = cmp["false_tables"]
        lines.append(
            f"  false_tables   {ft['previous']} -> {ft['current']} ({ft['delta']:+d})"
        )
        if ft["added_ids"]:
            lines.append("    newly false-table: " + ", ".join(ft["added_ids"]))
        if ft["removed_ids"]:
            lines.append("    no longer false-table: " + ", ".join(ft["removed_ids"]))
    d = cmp["documents"]
    lines.append(
        f"  documents      improved={d['improved']} regressed={d['regressed']} "
        f"unchanged={d['unchanged']} unscored={d['unscored']} added={d['added']} "
        f"removed={d['removed']} (tolerance {cmp['tolerance']:g})"
    )
    for status in ("added", "removed", "unscored"):
        if d[f"{status}_ids"]:
            lines.append(f"  {status}: {', '.join(d[f'{status}_ids'])}")
    for doc_id, doc in cmp["per_document"].items():
        changes = [
            f"{key}: {row['previous']} -> {row['current']} ({row['delta']:+.6f})"
            if row["delta"] is not None
            else f"{key}: {row['previous']} -> {row['current']} (unscored)"
            for key, row in doc["metrics"].items()
            if row["status"] not in ("unchanged", "not_applicable")
        ]
        if changes:
            lines.append(f"  {doc_id}: " + "; ".join(changes))
    lines.append(f"  Markdown changed: {len(cmp['markdown_changed_ids'])} documents")
    if cmp["markdown_changed_ids"]:
        lines.append("    " + ", ".join(cmp["markdown_changed_ids"]))
    if cmp["markdown_unverified_ids"]:
        lines.append(
            f"  Markdown hashes unavailable: {len(cmp['markdown_unverified_ids'])} documents"
        )
    if cmp["config_differences"]:
        lines.append("  WARNING: configs differ, results may not be comparable:")
        for k, v in cmp["config_differences"].items():
            lines.append(f"    {k}: {v['previous']!r} -> {v['current']!r}")
    if cmp["provenance_differences"]:
        lines.append(
            "  WARNING: input/evaluator/dependency/OCR runtime provenance differs: "
            + ", ".join(cmp["provenance_differences"])
        )
    if cmp["unverified_provenance"]:
        lines.append(
            "  WARNING: legacy or missing provenance: "
            + ", ".join(cmp["unverified_provenance"])
        )
    lines.append(f"  Comparable: {cmp['comparable']}")
    return "\n".join(lines)


# --------------------------------------------------------------------------- #
# CLI
# --------------------------------------------------------------------------- #


def parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    p = argparse.ArgumentParser(
        description="Run pypdftomd against the opendataloader-bench corpus and score it "
        "with the bench evaluator. Defaults reproduce the locked benchmark config."
    )
    p.add_argument(
        "--bench-root",
        type=Path,
        default=None,
        help=f"Bench root (default: ${BENCH_ROOT_ENV}, then known repo-relative locations).",
    )
    p.add_argument(
        "--evaluator-deps",
        type=Path,
        default=None,
        help=f"Dir providing rapidfuzz/apted if not installed (default: ${EVAL_DEPS_ENV}, then known locations).",
    )
    p.add_argument(
        "--page-breaks",
        action=argparse.BooleanOptionalAction,
        default=False,
        help="Emit '# Page N' headers (default: off).",
    )
    p.add_argument(
        "--ocr-fallback",
        action=argparse.BooleanOptionalAction,
        default=False,
        help="Enable OCR fallback (default: off).",
    )
    p.add_argument(
        "--workers", type=int, default=1, help="Extractor worker count (default: 1)."
    )
    p.add_argument(
        "--cache-dir",
        type=Path,
        default=None,
        help="Enable on-disk result cache at this dir (default: disabled; cache env vars are cleared).",
    )
    p.add_argument(
        "--limit",
        type=int,
        default=None,
        help="Only process the first N documents (smoke test).",
    )
    p.add_argument(
        "--skip-existing",
        action="store_true",
        help="Reuse existing non-empty predictions instead of re-extracting (config NOT guaranteed).",
    )
    p.add_argument(
        "--name",
        default=None,
        help="Prediction/run label (default: pypdftomd[_plain]).",
    )
    p.add_argument(
        "--output-dir",
        type=Path,
        default=None,
        help="Run output dir (default: <bench-root>/prediction/<name>). Predictions go in markdown/.",
    )
    p.add_argument(
        "--results-json",
        type=Path,
        default=None,
        help="Results JSON path (default: <output-dir>/results.json).",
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


class BenchmarkLockedError(RuntimeError):
    """Another process owns a benchmark output or results directory."""


@contextmanager
def benchmark_directory_lock(directory: Path) -> Iterator[None]:
    """Hold an OS lock released on exit or process termination.

    Raises:
        BenchmarkLockedError: If another run holds the directory lock.
    """
    directory.mkdir(parents=True, exist_ok=True)
    # Keep the inode: unlinking a released lock can let waiters lock different files.
    with (directory / ".benchmark.lock").open("a+b") as stream:
        if stream.seek(0, os.SEEK_END) == 0:
            stream.write(b"\0")
            stream.flush()
        stream.seek(0)
        try:
            if os.name == "nt":
                import msvcrt

                msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                fcntl.flock(stream.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            raise BenchmarkLockedError(
                f"Benchmark directory is locked: {directory}; "
                "wait for the active run or choose a different --output-dir/--results-json"
            ) from exc
        try:
            yield
        finally:
            stream.seek(0)
            if os.name == "nt":
                msvcrt.locking(stream.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                fcntl.flock(stream.fileno(), fcntl.LOCK_UN)


def run_benchmark(args: argparse.Namespace) -> int:
    try:
        bench_root = resolve_bench_root(args.bench_root)
        pdf_files = select_corpus(bench_root, args.limit)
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
    name = args.name or (
        "pypdftomd" if args.page_breaks else "pypdftomd_plain"
    )
    output_dir = (args.output_dir or bench_root / "prediction" / name).resolve()
    if limited:
        output_dir = output_dir / "smoke"
    results_path = (args.results_json or output_dir / "results.json").resolve()
    try:
        with ExitStack() as locks:
            for directory in sorted({output_dir, results_path.parent}):
                locks.enter_context(benchmark_directory_lock(directory))
            return _run_benchmark_locked(
                args, bench_root, pdf_files, name, output_dir, results_path
            )
    except BenchmarkLockedError as exc:
        logging.error("%s", exc)
        return 1


def _run_benchmark_locked(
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
        return _run_benchmark_execution(
            args, bench_root, pdf_files, name, output_dir, results_path
        )
    finally:
        os.environ.clear()
        os.environ.update(orig_env)
        sys.path[:] = orig_sys_path


def _run_benchmark_execution(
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

    for key in CACHE_ENV_VARS:
        os.environ.pop(key, None)

    try:
        with _without_script_dir_on_sys_path():
            extractor = importlib.import_module("pypdftomd")
            core = importlib.import_module("pypdftomd.core")
        evaluator = import_evaluator(
            bench_root, find_evaluator_deps(args.evaluator_deps)
        )
    except (ImportError, RuntimeError) as exc:
        logging.error("%s", exc)
        return 1
    extractor_path = Path(str(extractor.__file__)).resolve().parent

    extract_fn = core.extract_text_from_pdf
    options = build_extract_options(args, extract_fn)
    inputs = input_provenance(bench_root, pdf_files, args.ocr_fallback)
    if not args.no_digest_check:
        digest_problems = verify_expected_digests(
            args.expected or DEFAULT_EXPECTED_JSON, pdf_files, inputs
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
    records = run_extract_and_evaluate(
        pdf_files,
        bench_root / "ground-truth" / "markdown",
        pred_dir,
        extract_fn,
        options,
        evaluator,
        args.skip_existing,
    )
    elapsed = time.monotonic() - started
    metrics = evaluator._aggregate_document_scores(records)

    gt_tables = load_gt_table_docs(bench_root)
    false_tables = (
        None
        if gt_tables is None
        else find_false_table_docs(pred_dir, gt_tables, {p.stem for p in pdf_files})
    )

    config = {
        **options,
        "cache_enabled": bool(options.get("cache_dir")),
        "cache_env_vars_cleared": list(CACHE_ENV_VARS),
        "skip_existing": args.skip_existing,
        "limit": args.limit if limited else None,
        "name": name,
    }
    provenance = {
        **inputs,
        "extractor_version": getattr(extractor, "__version__", None),
        "extractor_path": str(extractor_path),
        "bench_root": str(bench_root),
        "python": platform.python_version(),
        "platform": platform.platform(),
        "extractor_sha256": extractor_sha256(),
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
        incomplete_path = output_dir / "incomplete-results.json"
        incomplete_path.write_text(json.dumps(results, indent=2), encoding="utf-8")
        logging.error(
            "Saved incomplete results to %s; previous baseline preserved",
            incomplete_path,
        )
        return 1
    if input_provenance(bench_root, pdf_files, args.ocr_fallback) != inputs:
        logging.error(
            "Corpus, evaluator, or OCR runtime changed during the run; previous baseline preserved"
        )
        return 1

    comparison = (
        compare_results(previous, results, args.tolerance)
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
        format_comparison(comparison)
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
        format="%(asctime)s [%(levelname)s] %(message)s",
        datefmt="%H:%M:%S",
    )
    sys.exit(run_benchmark(args))


if __name__ == "__main__":
    main()
