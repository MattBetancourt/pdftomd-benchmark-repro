#!/usr/bin/env python3
"""OpenDataLoader 2.5.14 plain peer runner (frozen as-run reproduction).

Extracts the opendataloader-bench corpus with pinned
``opendataloader-pdf==2.5.14`` (commit ``215e80f1...``) in plain rules mode,
scores the predictions with the bench's own ``evaluator`` module (no
reimplemented metrics), and writes a results JSON recording the full
environment (Java-side versions, JRE, threads) next to the scores.

Locked as-run settings (score-matrix + dossier; never CLI-tunable):
``convert(input_path=[...], output_dir=..., format=["markdown"],
table_method="cluster", image_output="off", quiet=True)`` -- Java rules, no
models, default single-threaded pipeline (no ``threads`` flag as-run).

Bench root resolution: ``--bench-root`` > ``OPENDATALOADER_BENCH_ROOT`` >
``corpus/`` (see ``scripts/bootstrap_corpus.py``). Before scoring, corpus,
evaluator, and reference digests are verified against ``pins/expected.json``
unless ``--no-digest-check`` is passed.

Usage:
  python runners/odl_plain.py --bench-root corpus --out out/odl-plain
  python runners/odl_plain.py --bench-root corpus --out out/odl-plain --limit 5
"""

from __future__ import annotations

import argparse
import hashlib
import importlib.metadata
import importlib.resources as resources
import importlib.util
import json
import logging
import subprocess
import sys
import time
import zipfile
from collections.abc import Sequence
from contextlib import ExitStack
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent


def _load_base() -> Any:
    """Load the ported runner's shared helpers (bench-root/provenance/scoring)."""
    path = REPO_ROOT / "scripts" / "benchmark_pdftomd.py"
    spec = importlib.util.spec_from_file_location("benchmark_pdftomd", path)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"shared runner helpers missing: {path}")
    module = importlib.util.module_from_spec(spec)
    sys.modules.setdefault("benchmark_pdftomd", module)
    spec.loader.exec_module(module)
    return module


base = _load_base()

# Frozen as-run pins (plan sec 4; peers/opendataloader.md:12). Never latest.
ENGINE = "opendataloader-pdf"
ENGINE_VERSION = "2.5.14"
ENGINE_COMMIT = "215e80f11b23ac55feb8a91a754244ad78dc3069"
WCAG_ALGORITHMS = "1.31.47"
WCAG_ALGORITHMS_COMMIT = "4bd8797abdf3020497b645312a2c8b2bfd25abcd"
WCAG_VALIDATION = "1.31.206"
VERAPDF_PARSER = "1.31.67"
# Java pipeline default; the as-run call passed no threads flag (dossier:21).
THREADS = "1"
# Plain mode: Java rules, no models (dossier:17).
MODELS: list[str] = []

# Exact as-run convert kwargs (dossier:21; bench pdf_parser_opendataloader.py).
CONVERT_KWARGS: dict[str, Any] = {
    "format": ["markdown"],
    "table_method": "cluster",
    "image_output": "off",
    "quiet": True,
}


def parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    p = argparse.ArgumentParser(
        description="Run pinned opendataloader-pdf 2.5.14 (plain rules mode) "
        "against the opendataloader-bench corpus and score it with the bench "
        "evaluator. Convert settings are locked to the as-run pins."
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
        help="Run output dir (default: <bench-root>/prediction/<name>). "
        "Predictions go in markdown/.",
    )
    p.add_argument(
        "--limit",
        type=int,
        default=None,
        help="Only process the first N documents (smoke test).",
    )
    p.add_argument(
        "--name",
        default="odl_plain",
        help="Prediction/run label (default: odl_plain).",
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


def jre_version() -> str | None:
    """Return `java -version` output (first line), or None when Java is missing."""
    try:
        proc = subprocess.run(
            ["java", "-version"], capture_output=True, text=True, timeout=60
        )
    except (OSError, subprocess.SubprocessError):
        return None
    output = (proc.stderr or proc.stdout or "").strip()
    return output.splitlines()[0] if output else None


def jar_pom_versions() -> dict[str, str]:
    """Read artifact versions from the installed wheel's bundled-jar pom.properties.

    Generic scan (no hardcoded jar-internal paths): every
    ``META-INF/maven/.../pom.properties`` entry contributes its
    ``artifactId -> version`` mapping.
    """
    versions: dict[str, str] = {}
    try:
        jar = resources.files("opendataloader_pdf").joinpath(
            "jar", "opendataloader-pdf-cli.jar"
        )
        with resources.as_file(jar) as jar_path:
            with zipfile.ZipFile(jar_path) as archive:
                for name in archive.namelist():
                    if not name.endswith("pom.properties"):
                        continue
                    props: dict[str, str] = {}
                    for line in archive.read(name).decode("utf-8", "replace").splitlines():
                        line = line.strip()
                        if not line or line.startswith("#") or "=" not in line:
                            continue
                        key, _, value = line.partition("=")
                        props[key.strip()] = value.strip()
                    if "artifactId" in props and "version" in props:
                        versions[props["artifactId"]] = props["version"]
    except Exception:  # noqa: BLE001  (best-effort provenance; pins stay constant)
        return {}
    return versions


def package_sha256(top_level: str) -> str:
    """Fingerprint an installed package's .py files, independent of line endings."""
    spec = importlib.util.find_spec(top_level)
    if spec is None or spec.origin is None:
        raise RuntimeError(f"{top_level} is not installed")
    pkg_dir = Path(spec.origin).resolve().parent
    return hashlib.sha256(
        json.dumps(
            {
                str(p.relative_to(pkg_dir)): base.source_file_sha256(p)
                for p in sorted(pkg_dir.rglob("*.py"))
            },
            sort_keys=True,
        ).encode()
    ).hexdigest()


def engine_provenance() -> dict[str, Any]:
    """Frozen pins plus as-run environment actually observed (JRE, jar poms)."""
    try:
        installed = importlib.metadata.version(ENGINE)
    except importlib.metadata.PackageNotFoundError:
        installed = None
    return {
        "engine": ENGINE,
        "engine_version": installed,
        "engine_version_expected": ENGINE_VERSION,
        "engine_commit": ENGINE_COMMIT,
        "threads": THREADS,
        "models": list(MODELS),
        "java": {
            "wcag_algorithms": WCAG_ALGORITHMS,
            "wcag_algorithms_commit": WCAG_ALGORITHMS_COMMIT,
            "wcag_validation": WCAG_VALIDATION,
            "verapdf_parser": VERAPDF_PARSER,
            "jre": jre_version(),
            "jar_pom_versions": jar_pom_versions(),
        },
    }


def extract_one(pdf: Path, pred_dir: Path) -> str:
    """Convert one PDF with the locked plain settings; return its Markdown."""
    odl = importlib.import_module("opendataloader_pdf")  # runtime-only dependency

    odl.convert(
        input_path=[str(pdf)], output_dir=str(pred_dir), **CONVERT_KWARGS
    )
    pred = pred_dir / f"{pdf.stem}.md"
    if not pred.is_file():
        raise RuntimeError(f"opendataloader-pdf produced no prediction for {pdf.stem}")
    return pred.read_text(encoding="utf-8")


def run_benchmark(args: argparse.Namespace) -> int:
    try:
        bench_root = base.resolve_bench_root(args.bench_root)
        pdf_files = base.select_corpus(bench_root, args.limit)
    except (FileNotFoundError, ValueError) as exc:
        logging.error("%s", exc)
        return 1

    limited = args.limit is not None
    output_dir = (args.out or bench_root / "prediction" / args.name).resolve()
    if limited:
        output_dir = output_dir / "smoke"
    results_path = output_dir / "results.json"
    try:
        with ExitStack() as locks:
            locks.enter_context(base.benchmark_directory_lock(output_dir))
            return _run_locked(args, bench_root, pdf_files, output_dir, results_path)
    except base.BenchmarkLockedError as exc:
        logging.error("%s", exc)
        return 1


def _run_locked(
    args: argparse.Namespace,
    bench_root: Path,
    pdf_files: Sequence[Path],
    output_dir: Path,
    results_path: Path,
) -> int:
    limited = args.limit is not None
    orig_sys_path = list(sys.path)
    try:
        try:
            evaluator = base.import_evaluator(
                bench_root, base.find_evaluator_deps(args.evaluator_deps)
            )
        except (ImportError, RuntimeError) as exc:
            logging.error("%s", exc)
            return 1

        provenance = engine_provenance()
        if provenance["engine_version"] != ENGINE_VERSION:
            logging.error(
                "opendataloader-pdf %s is installed, but this runner reproduces "
                "frozen as-run %s; refusing to substitute another release",
                provenance["engine_version"],
                ENGINE_VERSION,
            )
            return 1
        if provenance["java"]["jre"] is None:
            logging.error("'java' not found; opendataloader-pdf needs a JRE")
            return 1

        inputs = base.input_provenance(bench_root, pdf_files)
        inputs["dependencies"] = {
            name: _installed_version(name)
            for name in (
                ENGINE,
                "rapidfuzz",
                "apted",
                "lxml",
                "beautifulsoup4",
            )
        }
        if not args.no_digest_check:
            problems = base.verify_expected_digests(
                args.expected or base.DEFAULT_EXPECTED_JSON, pdf_files, inputs
            )
            if problems:
                for problem in problems:
                    logging.error("%s", problem)
                return 1

        pred_dir = output_dir / "markdown"
        pred_dir.mkdir(parents=True, exist_ok=True)
        logging.info(
            "Bench root: %s | %d docs | convert: %s",
            bench_root,
            len(pdf_files),
            {"input_path": ["<each-pdf>"], "output_dir": str(pred_dir), **CONVERT_KWARGS},
        )
        gt_dir = bench_root / "ground-truth" / "markdown"
        started = time.monotonic()
        records = []
        for idx, pdf in enumerate(pdf_files, 1):
            gt = gt_dir / f"{pdf.stem}.md"
            if not gt.is_file():
                raise RuntimeError(f"Ground truth file missing: {gt}")
            t0 = time.monotonic()
            extract_one(pdf, pred_dir)
            record = evaluator._evaluate_single_document(pdf.stem, gt, pred_dir / f"{pdf.stem}.md")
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
        elapsed = time.monotonic() - started
        metrics = evaluator._aggregate_document_scores(records)

        gt_tables = base.load_gt_table_docs(bench_root)
        false_tables = (
            None
            if gt_tables is None
            else base.find_false_table_docs(
                pred_dir, gt_tables, {p.stem for p in pdf_files}
            )
        )

        import platform  # noqa: PLC0415  (kept with the other provenance reads)

        config = {
            **{k: (list(v) if isinstance(v, list) else v) for k, v in CONVERT_KWARGS.items()},
            "threads": THREADS,
            "limit": args.limit if limited else None,
            "name": args.name,
        }
        full_provenance = {
            **inputs,
            **provenance,
            "package_sha256": package_sha256("opendataloader_pdf"),
            "bench_root": str(bench_root),
            "python": platform.python_version(),
            "platform": platform.platform(),
        }
        documents = [base.record_to_dict(r) for r in records]
        for doc in documents:
            doc["prediction_sha256"] = base.file_sha256(
                pred_dir / f"{doc['document_id']}.md"
            )
        results = base.build_results(
            config=config,
            metrics=metrics,
            documents=documents,
            false_table_docs=false_tables,
            provenance=full_provenance,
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
        if base.input_provenance(bench_root, pdf_files)["corpus"] != inputs["corpus"]:
            logging.error("Corpus changed during the run; previous baseline preserved")
            return 1

        results_path.parent.mkdir(parents=True, exist_ok=True)
        if results_path.is_file():
            history = results_path.parent / "history"
            history.mkdir(parents=True, exist_ok=True)
            (history / f"{time.time_ns()}.json").write_bytes(results_path.read_bytes())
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
    finally:
        sys.path[:] = orig_sys_path


def _installed_version(distribution: str) -> str | None:
    try:
        return importlib.metadata.version(distribution)
    except importlib.metadata.PackageNotFoundError:
        return None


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
