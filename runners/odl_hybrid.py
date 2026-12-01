#!/usr/bin/env python3
"""OpenDataLoader 2.5.24 hybrid peer runner (ODL + Docling CPU backend).

Frozen as-run comparison at the pinned versions below, not a ranking of
current releases. Reproducing this row means reproducing these exact versions;
do not substitute newer releases and expect the same numbers.

Re-pinned settings 2026-12-01 (ODL 2.5.24 + Docling 2.155.0 CPU backend):
  ODL ``convert(..., format=['markdown'], image_output='off',
  hybrid='docling-fast', quiet=True)`` with ``table_method`` omitted (Java
  pages get ruled tables only), ``hybrid_mode=auto``, fallback off, no wrapper
  timeout, chunk size 50, per-document invocation. Backend server
  ``python -m opendataloader_pdf.hybrid_server --device cpu`` (Docling CPU
  backend; Heron layout, TableFormer accurate, default EasyOCR 1.7.2 with OCR
  on, full-page off, formula/picture enrichment and heading hierarchy off).
  Prior-pin routing ``97/200`` documents reached the backend, all ``ok``.

This runner spawns and manages ``hybrid_server`` itself (plan section 8,
resolution 3): a single command from a fresh clone, unlike the manual
two-terminal setup. Pass ``--no-manage-server`` only to attach to a server you
started yourself with the same pinned stack and ``--device cpu``.

EasyOCR 1.7.2 backend terms: detection/recognition weights per their model
cards; recorded in ``THIRD_PARTY_NOTICES.md`` alongside the Docling/Heron
(Apache-2.0) and TableFormer (CDLA-Permissive-2.0/Apache-2.0, quoted per card)
terms. This runner downloads nothing; install the pinned stack first.

Writes predictions to ``<out>/markdown/<id>.md`` for the 200-document corpus
selection (or the first N with ``--limit``) and scores them with the bench's
own evaluator, recording env + routing inputs in ``results.json``.

Usage:
  python benchmark-repro/runners/odl_hybrid.py --bench-root corpus --out out/odl-hybrid
  python benchmark-repro/runners/odl_hybrid.py --bench-root corpus --out out/smoke --limit 2
"""

from __future__ import annotations

import argparse
import dataclasses
import hashlib
import importlib
import importlib.metadata
import inspect
import json
import logging
import math
import os
import platform
import re
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
from collections.abc import Generator, Mapping, Sequence
from contextlib import contextmanager
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent

BENCH_ROOT_ENV = "OPENDATALOADER_BENCH_ROOT"
EVAL_DEPS_ENV = "OPENDATALOADER_EVALUATOR_DEPS"
KNOWN_BENCH_ROOTS = ("corpus",)
KNOWN_EVAL_DEPS: tuple[str, ...] = ()
EXPECTED_DOC_COUNT = 200
EXPECTED_SCORED_COUNTS = (200, 42, 107)
DEFAULT_EXPECTED_JSON = REPO_ROOT / "pins" / "expected.json"

# Re-pinned 2026-12-01 (never latest). Sources: peers/opendataloader.md:12,16-17,22;
# peers/docling.md:12,20,143,186-191; score-matrix.md:62-63; plan section 4.
ODL_VERSION = "2.5.24"
ODL_COMMIT = "3f3e6144cebb563732a5aee4432e98563390ef8d"
DOCLING_VERSION = "2.155.0"
DOCLING_COMMIT = "4335cd36b13d927a3d3bc71d6b08e351251e6ff4"
DOCLING_CORE_VERSION = "2.108.0"
DOCLING_CORE_COMMIT = "5b767924cced614163e893d87612f4f674fc99d6"
DOCLING_IBM_MODELS_VERSION = "4.0.5"
DOCLING_IBM_MODELS_COMMIT = "57007cf73aee7b0f923889bc8ab208aef74c66e7"
DOCLING_PARSE_VERSION = "7.28.0"
DOCLING_PARSE_COMMIT = "2c1d10652dc294a3028aedc45c96b92c7265dd9d"
EASYOCR_VERSION = "1.7.2"
TORCH_VERSION = "2.14.1+cpu"
PYTHON_SCORED = "3.12.10"
THREADS_SCORED = 4
DEVICE_SCORED = "cpu"
HERON_REVISION = "8f39ad3c0b4c58e9c2d2c84a38465abf757272d8"
TABLEFORMER_ASSETS_REVISION = "2199320848bb9a8a519d22e4b528185a4f9a6f64"
TABLEFORMER_VARIANT = "accurate"
TABLEFORMER_ASSETS_TAG = "docling-models main (v2.3.0 tag still points at fc0f2d45)"

# Prior-pin routing reference (re-pinned 2026-12-01; update if the rerun shifts):
# inputs for results.json and the section 5.2 hybrid gate (routed count within
# +-5 of 97; diffs confined to routed docs). Observed routing is recorded
# separately at runtime.
AS_RUN_ROUTED_DOCS = 97
AS_RUN_TOTAL_DOCS = 200
AS_RUN_ROUTING_STATUS = "ok"

# Exact explicit convert kwargs from the as-run (table_method deliberately
# omitted; hybrid_mode/fallback/timeout/chunk-size are pinned defaults below).
ODL_CONVERT_KWARGS: dict[str, Any] = {
    "format": ["markdown"],
    "image_output": "off",
    "hybrid": "docling-fast",
    "quiet": True,
}
ODL_PINNED_DEFAULTS: dict[str, Any] = {
    "table_method": None,  # omitted: Java pages get ruled tables only
    "hybrid_mode": "auto",
    "fallback": False,
    # No wrapper timeout (None waits indefinitely; 2.5.18+ raises on 0).
    "timeout": None,
    "chunk_size": 50,
}

DEFAULT_SERVER_HOST = "127.0.0.1"
DEFAULT_SERVER_PORT = 8000
DEFAULT_STARTUP_TIMEOUT = 600.0

METRIC_KEYS = ("overall", "nid", "nid_s", "teds", "teds_s", "mhs", "mhs_s")
SEP_PATTERN = re.compile(r"^\s*\|[\s:]*-+[\s:]*\|", re.MULTILINE)


# --------------------------------------------------------------------------- #
# Bench-root / corpus / digests (same rules as the ported pdftomd runner)
# --------------------------------------------------------------------------- #


def validate_bench_root(root: Path) -> list[str]:
    """Missing layout entries (empty when the root is valid)."""
    required = (
        root / "pdfs",
        root / "ground-truth" / "markdown",
        root / "src" / "evaluator.py",
    )
    return [str(p.relative_to(root)) for p in required if not p.exists()]


def select_corpus(root: Path, limit: int | None) -> list[Path]:
    """Select smoke inputs or require all 200 PDFs and matching ground truth."""
    if limit is not None and limit <= 0:
        raise ValueError("--limit must be positive; omit it for a full benchmark")
    pdfs = sorted((root / "pdfs").glob("*.pdf"))
    truth_ids = {p.stem for p in (root / "ground-truth" / "markdown").glob("*.md")}
    pdf_ids = {p.stem for p in pdfs}
    if limit is None and (len(pdfs) != EXPECTED_DOC_COUNT or pdf_ids != truth_ids):
        raise ValueError(
            f"Full benchmark requires {EXPECTED_DOC_COUNT} PDFs and matching ground truth; "
            f"found {len(pdfs)} PDFs and {len(truth_ids)} ground-truth files. "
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


def resolve_bench_root(
    arg: Path | None,
    env: Mapping[str, str] | None = None,
    repo_root: Path = REPO_ROOT,
) -> Path:
    """Resolve the bench root or raise FileNotFoundError listing what was tried."""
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
            break
    raise FileNotFoundError(
        "No valid opendataloader-bench root found. Expected layout: pdfs/, "
        "ground-truth/markdown/, src/evaluator.py. Tried:\n" + "\n".join(tried)
    )


def find_evaluator_deps(
    arg: Path | None,
    env: Mapping[str, str] | None = None,
    repo_root: Path = REPO_ROOT,
) -> Path | None:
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


def import_evaluator(bench_root: Path, deps: Path | None) -> Any:
    """Import the bench's own evaluator module (no reimplemented metrics)."""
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


def record_to_dict(record: Any) -> dict[str, Any]:
    if dataclasses.is_dataclass(record) and not isinstance(record, type):
        return dataclasses.asdict(record)
    return dict(vars(record))


# --------------------------------------------------------------------------- #
# Peer environment (versions, models, threads, Java, routing inputs)
# --------------------------------------------------------------------------- #


def installed_version(dist: str) -> str | None:
    try:
        return importlib.metadata.version(dist)
    except importlib.metadata.PackageNotFoundError:
        return None


def java_runtime() -> dict[str, Any]:
    """Probe `java -version` for the run log; never runs the ODL pipeline."""
    try:
        proc = subprocess.run(
            ["java", "-version"],
            capture_output=True,
            text=True,
            timeout=30,
        )
    except (FileNotFoundError, subprocess.TimeoutExpired):
        return {"available": False, "version_line": None, "full_output": None}
    output = (proc.stderr or proc.stdout or "").strip()
    line = output.splitlines()[0].strip() if output else None
    return {
        "available": proc.returncode == 0,
        "version_line": line,
        "full_output": output or None,
    }


def peer_environment() -> dict[str, Any]:
    """Frozen pins plus best-effort installed versions for results.json."""
    return {
        "runner": "odl_hybrid",
        "odl_version": ODL_VERSION,
        "odl_commit": ODL_COMMIT,
        "backend": {
            "docling_version": DOCLING_VERSION,
            "docling_commit": DOCLING_COMMIT,
            "docling_core_version": DOCLING_CORE_VERSION,
            "docling_core_commit": DOCLING_CORE_COMMIT,
            "docling_ibm_models_version": DOCLING_IBM_MODELS_VERSION,
            "docling_ibm_models_commit": DOCLING_IBM_MODELS_COMMIT,
            "docling_parse_version": DOCLING_PARSE_VERSION,
            "docling_parse_commit": DOCLING_PARSE_COMMIT,
            "easyocr_version": EASYOCR_VERSION,
            "easyocr_weights_terms": "per model cards; see THIRD_PARTY_NOTICES.md",
            "torch_version": TORCH_VERSION,
            "threads": THREADS_SCORED,
            "device": DEVICE_SCORED,
            "python_scored": PYTHON_SCORED,
        },
        "models": {
            "layout": "Heron",
            "layout_revision": HERON_REVISION,
            "table_structure": f"TableFormer-{TABLEFORMER_VARIANT}",
            "table_assets": TABLEFORMER_ASSETS_TAG,
            "table_assets_revision": TABLEFORMER_ASSETS_REVISION,
            "ocr": f"EasyOCR {EASYOCR_VERSION} (default backend selection)",
            "formula_enrichment": False,
            "picture_enrichment": False,
            "heading_hierarchy": False,
        },
        "as_run_routing": {
            "routed_docs": AS_RUN_ROUTED_DOCS,
            "total_docs": AS_RUN_TOTAL_DOCS,
            "status": AS_RUN_ROUTING_STATUS,
        },
        "installed": {
            name: installed_version(name)
            for name in (
                "opendataloader-pdf",
                "docling",
                "docling-core",
                "docling-ibm-models",
                "docling-parse",
                "easyocr",
                "torch",
                "rapidfuzz",
                "apted",
                "lxml",
            )
        },
        "java": java_runtime(),
        "python": platform.python_version(),
        "platform": platform.platform(),
    }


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
    dependencies: dict[str, str | None] = {
        name: installed_version(name)
        for name in (
            "opendataloader-pdf",
            "docling",
            "docling-core",
            "docling-ibm-models",
            "docling-parse",
            "easyocr",
            "torch",
            "rapidfuzz",
            "apted",
            "lxml",
        )
    }
    return {
        "corpus": inputs,
        "reference_sha256": file_sha256(reference) if reference.is_file() else None,
        "evaluator_sha256": hashlib.sha256(
            json.dumps(evaluator_files, sort_keys=True).encode()
        ).hexdigest(),
        "dependencies": dependencies,
    }


# --------------------------------------------------------------------------- #
# hybrid_server lifecycle (spawn + manage; plan section 8 resolution 3)
# --------------------------------------------------------------------------- #


def build_hybrid_server_command(
    device: str, host: str | None = None, port: int | None = None
) -> list[str]:
    """Server argv. Only --device is as-run; host/port forward when explicit."""
    cmd = [sys.executable, "-m", "opendataloader_pdf.hybrid_server", "--device", device]
    if host is not None:
        cmd += ["--host", host]
    if port is not None:
        cmd += ["--port", str(port)]
    return cmd


def wait_for_hybrid_server(
    host: str,
    port: int,
    timeout: float,
    process: subprocess.Popen[str],
    log_path: Path | None = None,
) -> None:
    """Poll TCP until the server accepts, or fail if it exits first."""
    deadline = time.monotonic() + timeout
    last_error: OSError | None = None
    while time.monotonic() < deadline:
        if process.poll() is not None:
            detail = "server log was not captured (log_path=None)"
            if log_path is not None:
                try:
                    lines = log_path.read_text(
                        encoding="utf-8", errors="replace"
                    ).splitlines()
                except OSError as exc:
                    detail = f"could not read server log {log_path}: {exc}"
                else:
                    detail = (
                        f"last {min(20, len(lines))} lines of "
                        f"{log_path}:\n" + "\n".join(lines[-20:])
                    )
            raise RuntimeError(
                f"hybrid_server exited with code {process.returncode} "
                f"before becoming ready; {detail}"
            )
        try:
            with socket.create_connection((host, port), timeout=2):
                return
        except OSError as exc:
            last_error = exc
            time.sleep(1.0)
    raise TimeoutError(
        f"hybrid_server not reachable at {host}:{port} after {timeout:.0f}s: "
        f"{last_error}"
    )


def stop_hybrid_server(process: subprocess.Popen[str], grace: float = 30.0) -> None:
    """Terminate the server, escalating to kill after a grace period."""
    if process.poll() is not None:
        return
    process.terminate()
    try:
        process.wait(timeout=grace)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait(timeout=grace)


@contextmanager
def managed_hybrid_server(
    device: str,
    host: str,
    port: int,
    startup_timeout: float,
    log_path: Path | None,
    manage: bool,
) -> Generator[subprocess.Popen[str] | None]:
    """Spawn hybrid_server and guarantee teardown; attach when not managing."""
    if not manage:
        logging.info(
            "Attaching to an externally managed hybrid_server at %s:%d "
            "(must be the pinned stack with --device %s)",
            host,
            port,
            device,
        )
        yield None
        return
    cmd = build_hybrid_server_command(device, host, port)
    logging.info("Starting hybrid_server: %s", " ".join(cmd))
    log_handle = None
    if log_path is not None:
        log_path.parent.mkdir(parents=True, exist_ok=True)
        log_handle = log_path.open("w", encoding="utf-8")
    try:
        process = subprocess.Popen(
            cmd,
            stdout=log_handle or subprocess.DEVNULL,
            stderr=subprocess.STDOUT if log_handle else subprocess.DEVNULL,
            text=True,
        )
    except Exception:
        if log_handle is not None:
            log_handle.close()
        raise
    try:
        wait_for_hybrid_server(host, port, startup_timeout, process, log_path)
        logging.info("hybrid_server ready at %s:%d", host, port)
        yield process
    finally:
        stop_hybrid_server(process)
        if log_handle is not None:
            log_handle.close()
        logging.info("hybrid_server stopped")


# --------------------------------------------------------------------------- #
# Extraction (per-document ODL convert with the frozen hybrid kwargs)
# --------------------------------------------------------------------------- #


def _convert_kwargs_for_signature(
    convert_fn: Any, host: str, port: int
) -> dict[str, Any]:
    """Exact as-run kwargs; forward the hybrid server URL under the accepted name."""
    kwargs = dict(ODL_CONVERT_KWARGS)
    try:
        params = inspect.signature(convert_fn).parameters
    except (TypeError, ValueError):
        return kwargs
    url = f"http://{host}:{port}"
    if "hybrid_url" in params:
        kwargs["hybrid_url"] = url
    elif "server_url" in params:
        kwargs["server_url"] = url
    elif "base_url" in params:
        kwargs["base_url"] = url
    elif "host" in params and "port" in params:
        kwargs["host"] = host
        kwargs["port"] = port
    return kwargs


def _markdown_from_emitted_file(pdf_path: Path, out_dir: Path) -> str:
    """Read the jar-emitted .md for a file-writing convert() call.

    Upstream convert() returns the CLI stdout (convert_generated.py: ``def
    convert(...) -> str``) while the jar writes ``<stem>.md`` into output_dir
    for ``--format markdown`` (verified against the pinned 2.5.24 wheel); the
    emitted file is the prediction. Used when convert() returns None (older
    return shape) or when stdout carries no Markdown (current shape).
    """
    expected = out_dir / f"{pdf_path.stem}.md"
    if not expected.is_file():
        raise RuntimeError(
            "opendataloader convert() returned None and emitted no Markdown "
            f"file: expected {expected}"
        )
    return expected.read_text(encoding="utf-8")


def _markdown_from_result(result: Any) -> str:
    """Normalize the ODL convert return shape to a Markdown string."""
    if isinstance(result, str):
        return result
    if isinstance(result, Mapping):
        for key in ("markdown", "md", "text"):
            value = result.get(key)
            if isinstance(value, str):
                return value
        docs = result.get("documents")
        if isinstance(docs, Sequence) and docs:
            return _markdown_from_result(docs[0])
    if (
        isinstance(result, Sequence)
        and result
        and not isinstance(result, (bytes, bytearray))
    ):
        return _markdown_from_result(result[0])
    for attr in ("markdown", "md", "text"):
        value = getattr(result, attr, None)
        if isinstance(value, str):
            return value
    raise RuntimeError(
        "Unrecognized opendataloader convert() return shape "
        f"({type(result).__name__}); expected a Markdown string, a mapping "
        "with a 'markdown' key, or an object with a .markdown attribute"
    )


def _backend_routed(result: Any) -> bool | None:
    """Best-effort per-doc routing signal; None when the API exposes none."""
    candidates: list[Any] = [result]
    if isinstance(result, Mapping):
        for key in ("metadata", "info", "provenance", "hybrid"):
            if key in result:
                candidates.append(result[key])
        docs = result.get("documents")
        if isinstance(docs, Sequence) and docs:
            candidates.append(docs[0])
    for cand in candidates:
        items: Mapping[str, Any] | None = None
        if isinstance(cand, Mapping):
            items = cand
        else:
            attrs = {
                key: getattr(cand, key, None)
                for key in (
                    "backend_pages",
                    "backend_page_count",
                    "routed",
                    "used_backend",
                    "hybrid_pages",
                    "backend_requests",
                )
            }
            if any(v is not None for v in attrs.values()):
                items = attrs
        if not items:
            continue
        for key in (
            "backend_pages",
            "hybrid_pages",
            "backend_page_count",
            "backend_requests",
            "backend_request_count",
        ):
            value = items.get(key)
            if isinstance(value, (list, tuple, set)):
                return len(value) > 0
            if isinstance(value, (int, float)):
                return value > 0
        for key in ("routed", "used_backend", "backend_used", "hybrid_used"):
            value = items.get(key)
            if isinstance(value, bool):
                return value
            if isinstance(value, str) and value.lower() in (
                "ok",
                "backend",
                "true",
                "yes",
            ):
                return True
    return None


def count_routed_docs_from_server_log(log_path: Path) -> int:
    """Count routed docs from the saved hybrid_server.log.

    Clause-(b) signal: one ``POST /v1/convert/file`` line per doc the hybrid
    server routed to the Docling backend. Raises FileNotFoundError when the
    log is missing (the caller fails closed). Per-doc ids (clause c) remain
    future work: the log lines carry no document ids, so callers record an
    empty unknown list rather than per-doc provenance.
    """
    routed = 0
    with open(log_path, encoding="utf-8", errors="replace") as fh:
        for line in fh:
            if "POST /v1/convert/file" in line:
                routed += 1
    return routed


def _maybe_log_jar_argv(args: Any) -> None:
    """Log the argv of any java -jar spawn at INFO; ignore anything else."""
    if not isinstance(args, (list, tuple)):
        return
    strs = [str(a) for a in args]
    if "-jar" in strs or any(s.endswith(".jar") for s in strs):
        logging.info("jar argv: %s", list(args))


def probe_hybrid_server(host: str, port: int, timeout: float = 10.0) -> None:
    """GET /health before doc 1; only a dead connection fails (names the URL).

    Any HTTP response -- even 4xx/5xx -- proves the server is reachable at
    this URL, so only connection-level failures raise.
    """
    url = f"http://{host}:{port}/health"
    request = urllib.request.Request(url, method="GET")
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            logging.info(
                "hybrid_server health probe %s -> HTTP %s", url, response.status
            )
            return
    except urllib.error.HTTPError as exc:
        logging.warning(
            "hybrid_server health probe %s -> HTTP %s; reachable, continuing",
            url,
            exc.code,
        )
        return
    except Exception as exc:
        raise RuntimeError(
            f"hybrid_server health probe failed at {url}: {exc}"
        ) from exc


def extract_markdown(
    pdf_path: Path, host: str, port: int, out_dir: Path
) -> tuple[str, Any]:
    """Convert one PDF via the pinned hybrid call; return (markdown, raw).

    convert() returns the CLI stdout (a folder summary line, not Markdown)
    and the jar emits ``<stem>.md`` into output_dir, so pass output_dir
    explicitly (as odl_plain does) and prefer the emitted file back.
    """
    try:
        odl = importlib.import_module("opendataloader_pdf")
    except ImportError as exc:
        raise RuntimeError(
            f"opendataloader-pdf {ODL_VERSION} (commit {ODL_COMMIT[:9]}) is not "
            f"installed: {exc}"
        ) from exc
    convert_fn = getattr(odl, "convert", None)
    if convert_fn is None:
        raise RuntimeError("opendataloader_pdf has no convert() entry point")
    kwargs = _convert_kwargs_for_signature(convert_fn, host, port)
    kwargs["output_dir"] = str(out_dir)
    logging.info(
        "ODL convert kwargs for %s: %s",
        pdf_path.name,
        {k: kwargs[k] for k in sorted(kwargs)},
    )
    # Upstream run_jar() builds the java argv internally (runner.py) and, in
    # quiet mode, swallows it on failure; intercept the spawn so the true jar
    # argv (including --hybrid-url) lands in our log at INFO.
    real_run = subprocess.run
    real_popen = subprocess.Popen

    def _logging_run(args: Any, *a: Any, **k: Any) -> Any:
        _maybe_log_jar_argv(args)
        return real_run(args, *a, **k)

    class _LoggingPopen(real_popen):  # type: ignore[misc, valid-type]
        def __init__(self, args: Any, *a: Any, **k: Any) -> None:
            _maybe_log_jar_argv(args)
            super().__init__(args, *a, **k)

    subprocess.run = _logging_run  # type: ignore[assignment]
    subprocess.Popen = _LoggingPopen  # type: ignore[assignment]
    try:
        result = convert_fn(str(pdf_path), **kwargs)
    finally:
        subprocess.run = real_run
        subprocess.Popen = real_popen
    if result is None:
        return _markdown_from_emitted_file(pdf_path, out_dir), result
    expected = out_dir / f"{pdf_path.stem}.md"
    if expected.is_file():
        # 2.5.21+: convert() returns the CLI stdout while the jar still emits
        # the prediction file; the file is authoritative, stdout is not Markdown.
        return expected.read_text(encoding="utf-8"), result
    return _markdown_from_result(result), result


def run_extract_and_evaluate(
    pdf_files: Sequence[Path],
    gt_dir: Path,
    pred_dir: Path,
    evaluator: Any,
    host: str,
    port: int,
) -> tuple[list[Any], dict[str, Any]]:
    """Extract each PDF, write its prediction, and score it with the evaluator."""
    pred_dir.mkdir(parents=True, exist_ok=True)
    probe_hybrid_server(host, port)  # fail fast (naming the URL) before doc 1
    records = []
    routed = 0
    unknown_routing: list[str] = []
    for idx, pdf in enumerate(pdf_files, 1):
        pred = pred_dir / f"{pdf.stem}.md"
        gt = gt_dir / pred.name
        if not gt.is_file():
            raise RuntimeError(f"Ground truth file missing: {gt}")
        t0 = time.monotonic()
        markdown, raw = extract_markdown(pdf, host, port, pred_dir)
        pred.write_text(markdown, encoding="utf-8")
        signal = _backend_routed(raw)
        if signal is True:
            routed += 1
        elif signal is None:
            unknown_routing.append(pdf.stem)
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
    routing = {
        "routed_docs": routed if not unknown_routing else None,
        "unknown_routing_docs": unknown_routing,
        "total_docs": len(pdf_files),
        "method": (
            "convert() result metadata"
            if not unknown_routing
            else "unavailable: convert() return exposes no per-doc routing signal"
        ),
    }
    return records, routing


def build_results(
    *,
    config: dict[str, Any],
    metrics: dict[str, Any],
    documents: list[dict[str, Any]],
    false_table_docs: set[str] | None,
    provenance: dict[str, Any],
    peer: dict[str, Any],
    observed_routing: dict[str, Any],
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
        "peer": peer,
        "observed_routing": observed_routing,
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
        description="Run OpenDataLoader 2.5.24 hybrid (Docling 2.155.0 CPU backend) "
        "against the opendataloader-bench corpus. Spawns and manages hybrid_server; "
        "defaults reproduce the frozen as-run config.",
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
        required=True,
        help="Run output dir. Predictions go in <out>/markdown/; results in results.json.",
    )
    p.add_argument(
        "--limit",
        type=int,
        default=None,
        help="Only process the first N documents (smoke test).",
    )
    p.add_argument(
        "--device",
        default=DEVICE_SCORED,
        help=f"hybrid_server device (default: {DEVICE_SCORED}; the as-run value).",
    )
    p.add_argument(
        "--server-host",
        default=DEFAULT_SERVER_HOST,
        help=f"hybrid_server host (default: {DEFAULT_SERVER_HOST}).",
    )
    p.add_argument(
        "--server-port",
        type=int,
        default=DEFAULT_SERVER_PORT,
        help=f"hybrid_server port (default: {DEFAULT_SERVER_PORT}).",
    )
    p.add_argument(
        "--startup-timeout",
        type=float,
        default=DEFAULT_STARTUP_TIMEOUT,
        help="Seconds to wait for hybrid_server readiness (default: 600).",
    )
    p.add_argument(
        "--no-manage-server",
        action="store_true",
        help="Attach to an externally managed hybrid_server instead of spawning one.",
    )
    p.add_argument(
        "--server-log",
        type=Path,
        default=None,
        help="hybrid_server log path (default: <out>/hybrid_server.log).",
    )
    p.add_argument(
        "--evaluator-deps",
        type=Path,
        default=None,
        help=f"Dir providing rapidfuzz/apted if not installed (default: ${EVAL_DEPS_ENV}).",
    )
    p.add_argument(
        "--results-json",
        type=Path,
        default=None,
        help="Results JSON path (default: <out>/results.json).",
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


def run_benchmark(args: argparse.Namespace) -> int:
    try:
        bench_root = resolve_bench_root(args.bench_root)
        pdf_files = select_corpus(bench_root, args.limit)
    except (FileNotFoundError, ValueError) as exc:
        logging.error("%s", exc)
        return 1

    limited = args.limit is not None
    out_dir = args.out.resolve()
    pred_dir = out_dir / "markdown"
    results_path = (args.results_json or out_dir / "results.json").resolve()
    server_log = args.server_log or out_dir / "hybrid_server.log"

    orig_sys_path = list(sys.path)
    try:
        evaluator = import_evaluator(
            bench_root, find_evaluator_deps(args.evaluator_deps)
        )
    except (ImportError, RuntimeError) as exc:
        logging.error("%s", exc)
        return 1
    finally:
        pass  # evaluator stays importable for scoring below

    inputs = input_provenance(bench_root, pdf_files)
    if not args.no_digest_check:
        problems = verify_expected_digests(
            args.expected or DEFAULT_EXPECTED_JSON, pdf_files, inputs
        )
        if problems:
            for problem in problems:
                logging.error("%s", problem)
            sys.path[:] = orig_sys_path
            return 1

    peer = peer_environment()
    config = {
        "runner": "odl_hybrid",
        "odl_version": ODL_VERSION,
        "odl_commit": ODL_COMMIT,
        "convert": dict(ODL_CONVERT_KWARGS),
        "pinned_defaults": dict(ODL_PINNED_DEFAULTS),
        "backend": {
            "docling_version": DOCLING_VERSION,
            "easyocr_version": EASYOCR_VERSION,
            "torch_version": TORCH_VERSION,
            "threads": THREADS_SCORED,
            "device": args.device,
        },
        "server": {
            "managed": not args.no_manage_server,
            "host": args.server_host,
            "port": args.server_port,
            "startup_timeout": args.startup_timeout,
        },
        "limit": args.limit if limited else None,
    }
    logging.info(
        "Bench root: %s | %d docs | hybrid=%s device=%s managed_server=%s",
        bench_root,
        len(pdf_files),
        ODL_CONVERT_KWARGS["hybrid"],
        args.device,
        not args.no_manage_server,
    )

    try:
        with managed_hybrid_server(
            device=args.device,
            host=args.server_host,
            port=args.server_port,
            startup_timeout=args.startup_timeout,
            log_path=None if args.no_manage_server else server_log,
            manage=not args.no_manage_server,
        ):
            started = time.monotonic()
            records, observed_routing = run_extract_and_evaluate(
                pdf_files,
                bench_root / "ground-truth" / "markdown",
                pred_dir,
                evaluator,
                args.server_host,
                args.server_port,
            )
            elapsed = time.monotonic() - started
    except (RuntimeError, TimeoutError) as exc:
        logging.error("%s", exc)
        sys.path[:] = orig_sys_path
        return 1
    if not args.no_manage_server:
        # Clause-(b) routing count from the managed server's log. The
        # _backend_routed per-doc probe above stays as-is (unknown); the
        # count is the clause-(b) signal. Per-doc ids (clause c) remain
        # future work.
        try:
            routed_count = count_routed_docs_from_server_log(server_log)
        except FileNotFoundError:
            logging.error("hybrid_server log missing: %s (fail closed)", server_log)
            sys.path[:] = orig_sys_path
            return 1
        if routed_count > EXPECTED_DOC_COUNT:
            logging.error(
                "hybrid_server log reports %d routed docs (> %d); results discarded",
                routed_count,
                EXPECTED_DOC_COUNT,
            )
            sys.path[:] = orig_sys_path
            return 1
        observed_routing = {
            "routed_docs": routed_count,
            "unknown_routing_docs": [],
            "total_docs": len(pdf_files),
            "method": "hybrid_server.log POST /v1/convert/file count",
        }

    try:
        metrics = evaluator._aggregate_document_scores(records)
    finally:
        sys.path[:] = orig_sys_path

    gt_tables = load_gt_table_docs(bench_root)
    false_tables = (
        None
        if gt_tables is None
        else find_false_table_docs(pred_dir, gt_tables, {p.stem for p in pdf_files})
    )

    documents = [record_to_dict(r) for r in records]
    for doc in documents:
        doc["prediction_sha256"] = file_sha256(pred_dir / f"{doc['document_id']}.md")
    results = build_results(
        config=config,
        metrics=metrics,
        documents=documents,
        false_table_docs=false_tables,
        provenance=inputs,
        peer=peer,
        observed_routing=observed_routing,
        elapsed=elapsed,
        limited=limited,
    )
    if not limited and not results["full_corpus"]:
        logging.error(
            "Corpus counts differ from the locked corpus (docs=%d, nid/teds/mhs=%s/%s/%s)",
            len(records),
            metrics.get("nid_count"),
            metrics.get("teds_count"),
            metrics.get("mhs_count"),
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
                "observed_routing": observed_routing,
                "as_run_routing": peer["as_run_routing"],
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
        format="%(asctime)s [%(levelname)s] %(message)s",
        datefmt="%H:%M:%S",
    )
    sys.exit(run_benchmark(args))


if __name__ == "__main__":
    main()
