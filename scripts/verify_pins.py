#!/usr/bin/env python3
"""Fail-fast pin verification for the benchmark reproduction (plan secs. 4-5).

Default mode verifies the installed environment against ``pins/expected.json``
(Python version, ``pypdftomd`` release, runtime + evaluator dependency versions,
release-wheel bytes when a local wheel file is present) and the bench checkout
against the pinned digests (bench commit, per-file corpus hashes, evaluator and
reference SHA-256). ``--check-env`` runs the environment checks only, so CI can
run it with no corpus checkout, models, or Java. ``--check-scores out/`` runs
the section 5.2 tolerance gate over per-engine ``results.json`` files.

Score gate (plan sec. 5.2): every reproduced aggregate must satisfy
``|repro - expected (6dp)| <= 0.0005`` and its 3dp rounding must match the
pinned 3dp rounding. ODL hybrid instead passes if all aggregates fall inside
the observed band (seeded at +/-0.001 per metric until the section 5.3
verification run pins it; per-metric overrides via an optional ``hybrid_band``
map in ``expected.json``) and the routed-doc count is within +/-5 of the
as-run 97/200. Hybrid clause (c) -- per-doc diffs confined to routed documents
-- is not checked: it needs the section 8.4 pinned-predictions fallback
artifact, which does not exist yet, and current runner output records only the
routed count, not routed doc ids.
"""

from __future__ import annotations

import argparse
import hashlib
import importlib.metadata
import json
import os
import platform
import sys
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT / "scripts"))

import bootstrap_corpus as bc

DEFAULT_EXPECTED = REPO_ROOT / "pins" / "expected.json"
DEFAULT_BENCH_ROOT = REPO_ROOT / "corpus"
BENCH_ROOT_ENV = "OPENDATALOADER_BENCH_ROOT"

#: Section 5.2 primary gate: |repro - expected 6dp| envelope.
PRIMARY_TOLERANCE = 0.0005
#: Section 5.2 hybrid clause (a): seeded band until the 5.3 run pins it.
HYBRID_SEED_BAND = 0.001
#: Section 5.2 hybrid clause (b): as-run routed docs and tolerance.
HYBRID_AS_RUN_ROUTED = 97
HYBRID_ROUTED_TOLERANCE = 5
HYBRID_ENGINE = "odl_hybrid"
#: Float-noise slack on the envelopes (1e-9: far below the 1e-6 pin resolution,
#: far above double rounding error at these magnitudes).
_ABS_EPS = 1e-9

#: results.json ``metrics.score`` key -> pins/expected.json ``scores`` key.
METRIC_MAP = {
    "overall_mean": "overall",
    "nid_mean": "nid",
    "nid_s_mean": "nid_s",
    "teds_mean": "teds",
    "teds_s_mean": "teds_s",
    "mhs_mean": "mhs",
    "mhs_s_mean": "mhs_s",
}

#: Runner output-name normalizations (-> expected.json scores keys).
ENGINE_ALIASES = {
    "pypdftomd_plain": "pypdftomd",  # locked config runs with page_breaks=False
}


def normalize_engine(name: str) -> str:
    """Runner output name -> ``scores`` key (hyphens, known aliases)."""
    key = name.replace("-", "_")
    return ENGINE_ALIASES.get(key, key)


def identify_engine(results: dict[str, Any], dirname: str) -> tuple[str, list[str]]:
    """Engine key for a results.json; a config/dir mismatch fails closed."""
    engine = normalize_engine(dirname)
    problems: list[str] = []
    config = results.get("config")
    claimed = config.get("name") if isinstance(config, dict) else None
    if claimed:
        claimed_engine = normalize_engine(str(claimed))
        if claimed_engine != engine:
            problems.append(
                f"{dirname}/results.json claims engine {claimed_engine!r} "
                f"but lives in {engine!r}"
            )
        engine = claimed_engine
    return engine, problems


def round3(value: float) -> str:
    """3dp rounding as printed (string compare avoids float equality quirks)."""
    return f"{value:.3f}"


def check_primary_metric(
    engine: str, metric: str, repro: float, pinned: float
) -> list[str]:
    """Section 5.2 primary gate for one aggregate (empty when it passes)."""
    problems = []
    if abs(repro - pinned) > PRIMARY_TOLERANCE + _ABS_EPS:
        problems.append(
            f"{engine}.{metric}: {repro!r} differs from pin {pinned!r} "
            f"by {abs(repro - pinned):.6f} (> {PRIMARY_TOLERANCE})"
        )
    if round3(repro) != round3(pinned):
        problems.append(
            f"{engine}.{metric}: 3dp rounding {round3(repro)} != "
            f"pinned {round3(pinned)}"
        )
    return problems


def check_hybrid_metric(
    metric: str, repro: float, pinned: float, band: float
) -> list[str]:
    """Section 5.2 hybrid clause (a) for one aggregate (empty when it passes)."""
    if abs(repro - pinned) > band + _ABS_EPS:
        return [
            f"{HYBRID_ENGINE}.{metric}: {repro!r} outside band {pinned!r} +/- {band}"
        ]
    return []


def check_hybrid_routing(results: dict[str, Any]) -> list[str]:
    """Section 5.2 hybrid clause (b): routed count within +/-5 of 97."""
    observed = results.get("observed_routing")
    if not isinstance(observed, dict):
        return [f"{HYBRID_ENGINE}: missing observed_routing (fail closed)"]
    routed = observed.get("routed_docs")
    if routed is None:
        return [
            f"{HYBRID_ENGINE}: routed_docs unknown "
            f"({observed.get('method', 'no method recorded')})"
        ]
    if abs(int(routed) - HYBRID_AS_RUN_ROUTED) > HYBRID_ROUTED_TOLERANCE:
        return [
            f"{HYBRID_ENGINE}: routed {routed}/200, expected "
            f"{HYBRID_AS_RUN_ROUTED} +/- {HYBRID_ROUTED_TOLERANCE}"
        ]
    return []


def check_engine_scores(
    engine: str,
    results: dict[str, Any],
    pinned: dict[str, float],
    hybrid_band: Mapping[str, float],
) -> list[str]:
    """Full section 5.2 gate for one engine's results.json."""
    problems: list[str] = []
    if not results.get("full_corpus"):
        return [f"{engine}: not a full-corpus run (fail closed)"]
    metrics = results.get("metrics")
    score = metrics.get("score") if isinstance(metrics, dict) else None
    if not isinstance(score, dict):
        return [f"{engine}: results.json has no metrics.score"]
    for results_key, metric in METRIC_MAP.items():
        repro = score.get(results_key)
        pin = pinned.get(metric)
        if not isinstance(repro, (int, float)) or not isinstance(pin, (int, float)):
            problems.append(f"{engine}.{metric}: missing score (fail closed)")
            continue
        if engine == HYBRID_ENGINE:
            band = hybrid_band.get(metric, HYBRID_SEED_BAND)
            problems.extend(check_hybrid_metric(metric, float(repro), float(pin), band))
        else:
            problems.extend(
                check_primary_metric(engine, metric, float(repro), float(pin))
            )
    if engine == HYBRID_ENGINE:
        problems.extend(check_hybrid_routing(results))
    return problems


def check_scores(
    out_dir: Path, expected: dict[str, Any]
) -> tuple[list[str], list[str]]:
    """Gate every pinned engine's ``out/<engine>/results.json``.

    Returns (problems, notices). Missing engines and unrecognized result dirs
    fail closed; only immediate subdirs are scanned (nested ``smoke/`` runs are
    ignored).
    """
    problems: list[str] = []
    notices: list[str] = []
    pinned_scores = expected.get("scores", {})
    hybrid_band = expected.get("hybrid_band", {})
    seen: dict[str, Path] = {}
    if not out_dir.is_dir():
        return [f"no such results dir: {out_dir}"], notices
    for child in sorted(out_dir.iterdir()):
        results_path = child / "results.json"
        if not results_path.is_file():
            continue
        try:
            results = json.loads(results_path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            problems.append(f"cannot read {results_path}: {exc}")
            continue
        if not isinstance(results, dict):
            problems.append(f"{results_path} is not a JSON object")
            continue
        engine, id_problems = identify_engine(results, child.name)
        problems.extend(id_problems)
        if engine not in pinned_scores:
            problems.append(f"unexpected engine results: {results_path}")
            continue
        if engine in seen:
            problems.append(
                f"duplicate results for {engine}: {seen[engine]} and {results_path}"
            )
            continue
        seen[engine] = results_path
        problems.extend(
            check_engine_scores(engine, results, pinned_scores[engine], hybrid_band)
        )
    for engine in pinned_scores:
        if engine not in seen:
            problems.append(
                f"missing results for {engine} (expected {out_dir / engine})"
            )
    if HYBRID_ENGINE in seen:
        notices.append(
            f"{HYBRID_ENGINE} clause (c) per-doc confinement: not checked "
            "(needs the sec. 8.4 pinned-predictions artifact)"
        )
    return problems, notices


def check_python(pinned: str, actual: str) -> str | None:
    """Pinned interpreter check (None when it matches)."""
    if actual != pinned:
        return f"python {actual}, expected {pinned}"
    return None


def installed_versions(names: Sequence[str]) -> dict[str, str | None]:
    """Installed dist versions (None when the dist is missing)."""
    versions: dict[str, str | None] = {}
    for name in names:
        try:
            versions[name] = importlib.metadata.version(name)
        except importlib.metadata.PackageNotFoundError:
            versions[name] = None
    return versions


def check_versions(
    pinned: Mapping[str, str], installed: Mapping[str, str | None]
) -> list[str]:
    """Exact-version checks (empty when every pin matches)."""
    problems = []
    for name, want in pinned.items():
        got = installed.get(name)
        if got is None:
            problems.append(f"{name} not installed (expected {want})")
        elif got != want:
            problems.append(f"{name}=={got}, expected {want}")
    return problems


def find_wheel(repo_root: Path, filename: str) -> Path | None:
    """Local release-wheel file, if kept (explicit --wheel wins in main)."""
    for candidate in (
        Path.cwd() / filename,
        repo_root / "dist" / filename,
        repo_root / filename,
    ):
        if candidate.is_file():
            return candidate
    return None


def check_release(
    expected: dict[str, Any], wheel_path: Path | None
) -> tuple[list[str], list[str]]:
    """Release checks: installed ``pypdftomd`` version + wheel bytes if present."""
    problems: list[str] = []
    notices: list[str] = []
    extractor = expected.get("extractor", {})
    release = str(extractor.get("release", ""))
    want_version = release[1:] if release.startswith("v") else release
    installed = installed_versions(["pypdftomd"])["pypdftomd"]
    if installed is None:
        problems.append(f"pypdftomd not installed (expected release {release})")
    elif want_version and installed != want_version:
        problems.append(f"pypdftomd=={installed}, expected {want_version}")
    wheel = extractor.get("wheel", {})
    if wheel_path is not None:
        digest = hashlib.sha256()
        try:
            with wheel_path.open("rb") as stream:
                for chunk in iter(lambda: stream.read(1 << 20), b""):
                    digest.update(chunk)
        except OSError as exc:
            problems.append(f"cannot read wheel {wheel_path}: {exc}")
            return problems, notices
        if digest.hexdigest() != wheel.get("sha256"):
            problems.append(
                f"wheel {wheel_path.name} SHA-256 mismatch (got {digest.hexdigest()})"
            )
    else:
        notices.append(
            f"wheel bytes not verified (no local {wheel.get('file', 'wheel')}; "
            "keeping the pinned wheel file enables the SHA-256 check)"
        )
    return problems, notices


def check_env(
    expected: dict[str, Any], wheel_path: Path | None
) -> tuple[list[str], list[str]]:
    """Environment checks only: no corpus, models, or Java needed."""
    problems: list[str] = []
    notices: list[str] = []
    python_problem = check_python(
        str(expected.get("python", "")), platform.python_version()
    )
    if python_problem is not None:
        problems.append(python_problem)
    release_problems, release_notices = check_release(expected, wheel_path)
    problems.extend(release_problems)
    notices.extend(release_notices)
    pinned_deps = {
        **expected.get("extractor", {}).get("runtime_deps", {}),
        **expected.get("evaluator_deps", {}),
    }
    installed = installed_versions(tuple(pinned_deps))
    problems.extend(check_versions(pinned_deps, installed))
    return problems, notices


def resolve_bench_root(arg: Path | None) -> Path:
    """Bench root: CLI arg, env var, then the bootstrap ``corpus/`` checkout."""
    if arg is not None:
        return arg
    env = os.environ.get(BENCH_ROOT_ENV)
    if env:
        return Path(env)
    return DEFAULT_BENCH_ROOT


def check_digests(bench_root: Path, expected: dict[str, Any]) -> list[str]:
    """Bench-checkout digest checks (layout + commit + corpus/evaluator digests)."""
    missing = bc.verify_layout(bench_root)
    if missing:
        return [f"bench layout missing: {', '.join(missing)}"]
    problems: list[str] = []
    commit = bc.bench_commit(bench_root)
    if commit != expected.get("bench_commit"):
        problems.append(
            f"bench commit {commit}, expected {expected.get('bench_commit')}"
        )
    problems.extend(bc.verify_digests(bench_root, expected))
    return problems


def parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    p = argparse.ArgumentParser(
        description="Verify repro pins: digests + environment, or score gate."
    )
    p.add_argument(
        "--expected",
        type=Path,
        default=DEFAULT_EXPECTED,
        help="Expected-pins JSON.",
    )
    p.add_argument(
        "--bench-root",
        type=Path,
        default=None,
        help=f"Bench root (default: ${BENCH_ROOT_ENV}, then corpus/).",
    )
    p.add_argument(
        "--wheel",
        type=Path,
        default=None,
        help="Local release-wheel file for the SHA-256 check.",
    )
    mode = p.add_mutually_exclusive_group()
    mode.add_argument(
        "--check-env",
        action="store_true",
        help="Environment checks only (no corpus checkout needed).",
    )
    mode.add_argument(
        "--check-scores",
        type=Path,
        default=None,
        metavar="OUT_DIR",
        help="Section 5.2 score gate over OUT_DIR/<engine>/results.json.",
    )
    return p.parse_args(argv)


def report(label: str, problems: list[str], notices: list[str]) -> int:
    for notice in notices:
        print(f"verify_pins: note: {notice}")
    if problems:
        for problem in problems:
            print(f"verify_pins failed: {problem}", file=sys.stderr)
        return 1
    print(f"verify_pins: {label} OK")
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    args = parse_args(argv)
    try:
        expected = json.loads(args.expected.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        print(
            f"verify_pins failed: cannot read {args.expected}: {exc}", file=sys.stderr
        )
        return 1
    if args.check_scores is not None:
        problems, notices = check_scores(args.check_scores, expected)
        return report(f"scores in {args.check_scores}", problems, notices)
    wheel_path = args.wheel
    if wheel_path is None:
        filename = expected.get("extractor", {}).get("wheel", {}).get("file")
        if filename:
            wheel_path = find_wheel(REPO_ROOT, str(filename))
    env_problems, notices = check_env(expected, wheel_path)
    if args.check_env:
        return report("environment", env_problems, notices)
    digest_problems = check_digests(resolve_bench_root(args.bench_root), expected)
    return report("digests + environment", digest_problems + env_problems, notices)


if __name__ == "__main__":
    sys.exit(main())
