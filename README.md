# pypdftomd-bench

[![CI](https://github.com/MattBetancourt/pypdftomd-bench/actions/workflows/ci.yml/badge.svg)](https://github.com/MattBetancourt/pypdftomd-bench/actions/workflows/ci.yml)
[![License: AGPL-3.0-or-later](https://img.shields.io/badge/license-AGPL--3.0--or--later-blue.svg)](LICENSE)
[![PyPI: pypdftomd](https://img.shields.io/pypi/v/pypdftomd)](https://pypi.org/project/pypdftomd/)
[![Corpus: opendataloader-bench@7af1d8f](https://img.shields.io/badge/corpus-opendataloader--bench%407af1d8f-informational)](https://github.com/opendataloader-project/opendataloader-bench/tree/7af1d8f4d0c09f51ea1a5c6ba5f66e993286d109)

Pinned, reproducible benchmark suite for [pypdftomd](https://github.com/MattBetancourt/pypdftomd)
and five peer PDF-to-Markdown extractors on the 200-PDF
[opendataloader-bench](https://github.com/opendataloader-project/opendataloader-bench)
corpus (`7af1d8f`).

This repository contains no corpus PDFs. The 200-document corpus is fetched by
clone-by-commit at reproduction time and verified by SHA-256 digest before any
scoring run.

## Headline comparison (200 PDFs)

Higher is better, 0–1. All six full-corpus rows cover the same 200 PDFs with
zero missing predictions: NID and NID-S score 200 documents, TEDS and TEDS-S
score 42 reference-table documents, and MHS and MHS-S score 107 documents.
Scores print at 3dp; the 6dp gate values live in
[`pins/expected.json`](pins/expected.json). **pypdftomd** leads Docling
**0.902** to **0.892** overall with zero ML model dependencies — no weights, no
GPU, just the text layer done carefully.

| Extractor | Version pin | Commit | Models / Runtime | Overall | NID | NID-S | TEDS | TEDS-S | MHS | MHS-S |
|---|---|---|---|---:|---:|---:|---:|---:|---:|---:|
| **pypdftomd** | **0.4.0** | `55389a2` | None (text-layer, PyMuPDF) | **0.902** | **0.926** | **0.928** | 0.845 | 0.861 | **0.850** | **0.913** |
| Docling | 2.155.0 | `4335cd3` | Heron + TableFormer + RapidOCR (CPU) | 0.892 | 0.906 | 0.859 | **0.925** | **0.944** | 0.830 | 0.905 |
| Liteparse | 2.21.5 | `0c42cb4` | None (text-layer, PDFium) | 0.891 | 0.918 | 0.922 | 0.823 | 0.841 | 0.838 | 0.901 |
| OpenDataLoader hybrid | 2.5.24 | `3f3e614` | JRE + Docling + EasyOCR (CPU) | 0.880 | 0.920 | 0.910 | 0.676 | 0.911 | 0.823 | 0.888 |
| pdf-inspector | 1.27.0 | `2e49004` | None (text-layer, Rust) | 0.870 | 0.911 | 0.901 | 0.800 | 0.842 | 0.777 | 0.859 |
| OpenDataLoader plain | 2.5.24 | `3f3e614` | None (JRE rules) | 0.843 | 0.913 | 0.917 | 0.483 | 0.506 | 0.757 | 0.837 |

> [!NOTE]
> **Frozen as-run comparison:** These scores are a frozen comparison at the
> pinned versions above, not a ranking of arbitrary newer releases. Reproducing
> this benchmark means reproducing **these exact versions** (see [Pins](#pins)).
> Engines keep their recorded as-run settings (including model and OCR
> differences).

- **Metrics:** **Overall** is the per-document mean of available NID, TEDS,
  and MHS scores averaged across all 200 documents (not the mean of the three
  column means). **NID** is normalized text sequence similarity across the
  full Markdown output; **NID-S** is the same comparison after removing
  tables. **TEDS** is table structure and cell-text similarity; **TEDS-S** is
  table structure without cell text. **MHS** is heading and content-grouping
  similarity, and **MHS-S** is that grouping structure without text; the
  evaluator treats all heading levels (`#`, `##`, and so on) as equivalent.
- **pypdftomd 6dp values** (rounding-check aid): Overall `0.901592`, NID
  `0.926264`, NID-S `0.927932`, TEDS `0.844525`, TEDS-S `0.861494`, MHS
  `0.850215`, MHS-S `0.912820`.
- **Out of scope (notes only):** Marker 2.0.0 ran on a 68-document hard subset
  and cannot be ranked against full-corpus rows. PyMuPDF4LLM 2.1 ran in a
  separate pairwise comparison against an earlier baseline and was not rerun
  here.

## Quickstart: reproduce from a fresh clone

Prerequisites: `git`, Python `3.12.10` (for example via `uv`), and — only for
the peer rows that need them — a pinned JRE (OpenDataLoader rows) and model
downloads (Docling and hybrid rows; see [Venue](#venue)).

### Single-runner reproduction (`pypdftomd v0.4.0`, ~40s on CPU)

```bash
git clone https://github.com/MattBetancourt/pypdftomd-bench.git
cd pypdftomd-bench

# 1. Create the scored Python 3.12.10 environment and install pinned packages
uv venv --python 3.12.10 .venv
uv pip install --python .venv/bin/python \
  https://github.com/MattBetancourt/pypdftomd/releases/download/v0.4.0/pypdftomd-0.4.0-py3-none-any.whl \
  -r pins/locks/pypdftomd.txt \
  -r pins/locks/evaluator.txt

# 2. Fetch the 200-PDF corpus at commit 7af1d8f and verify all SHA-256 digests
.venv/bin/python scripts/bootstrap_corpus.py
.venv/bin/python scripts/verify_pins.py

# 3. Run the full 200-PDF pypdftomd benchmark (locked config)
.venv/bin/python runners/pypdftomd.py --output-dir out/pypdftomd
```

### Full 6-row reproduction (isolated venv per peer)

Each peer runner has its own lockfile in `pins/locks/` to prevent dependency or
auto-OCR cross-contamination (for example, Docling standalone requires EasyOCR
to be absent). Run each peer in its own venv, writing to `out/<engine>`:

```bash
python runners/pypdftomd.py     --output-dir out/pypdftomd
python runners/docling.py       --out out/docling
python runners/liteparse.py     --out out/liteparse
python runners/odl_plain.py     --out out/odl_plain
python runners/odl_hybrid.py    --out out/odl_hybrid
python runners/pdf_inspector.py --out out/pdf_inspector

# Enforce the 42-aggregate tolerance gate across all 6 rows
python scripts/verify_pins.py --check-scores out/
```

- `bootstrap_corpus.py` clones with `git -c core.autocrlf=false`, checks out
  `7af1d8f`, and requires exactly 200 PDFs with matching ground-truth stems
  plus matching corpus, evaluator, and reference digests. The
  `core.autocrlf=false` is normative: line-ending conversion changes raw file
  bytes and fails the digest check closed.
- `--limit N` smoke runs stay explicit-only; a limited run never claims a
  verification verdict.

## Verification provenance & tolerance gate

`scripts/verify_pins.py --check-scores out/` enforces three gates:

- **Primary gate (all six rows, 42 aggregates):** each reproduced aggregate
  must satisfy `|repro − expected.json (6dp)| ≤ 0.0005`, and its 3dp rounding
  must additionally match the printed README value.
- **Determinism gate (all runners except ODL hybrid):** a same-environment
  rerun must reproduce byte-identical per-doc predictions (config is
  single-worker with cache and OCR off); any diff fails.
- **ODL hybrid handling:** hybrid routes a subset of documents to a Docling
  CPU backend server, so routing and model output may vary by platform. Hybrid
  passes if (a) all aggregates fall inside the observed band (`±0.001`), (b)
  the routed-document count is within **±5** of the as-run `97/200`, and (c)
  per-doc diffs versus pinned predictions are confined to routed documents.

### Recorded verifications

- **`2026-12-02` — `pypdftomd v0.4.0` release wheel verification (local CPU, Python `3.12.10`):**
  Verified directly from `pypdftomd-0.4.0-py3-none-any.whl` (SHA-256
  `b1310fd6…`) with `pymupdf==2.2`, `Pillow==13.0.0`, `pypdf==6.21.4`,
  `pdfminer.six==20251230`, and `pins/locks/evaluator.txt`:
  - `verify_pins.py --wheel ...` passed (`digests + environment OK`).
  - Two independent full-200 runs of `runners/pypdftomd.py` passed the primary
    6dp/3dp gate (`max |delta| = 4.78e-07`, all 7 metrics match
    `pins/expected.json` to 6dp and 3dp) and the determinism gate
    (`200/200` Markdown predictions byte-identical, `0` diffs).
- **`2026-12-01` — Full 6-row peer verification (Kaggle CPU, kernels `mattbetancourt/pte-verify-*`):**
  All six rows `verify-pass` (`pdftomd v0.3.51` + Docling `2.155.0`, Liteparse
  `2.21.5`, OpenDataLoader plain/hybrid `2.5.24`, pdf-inspector `1.27.0`).
  Hybrid routed **97/200** (method: `hybrid_server.log` `POST /v1/convert/file`
  count, zero unknown-routing docs); per-metric repro deltas vs pins: overall
  `3.9e-07`, all seven aggregates inside `±0.001`, establishing the observed
  band **±0.001**.

## Pins

[`pins/expected.json`](pins/expected.json) is the machine-checked source of
truth for every digest and all 42 expected 6dp aggregates (seven metrics × six
rows); [`pins/locks/`](pins/locks/) carries one lockfile per runner plus the
evaluator lockfile.

<details>
<summary><strong>Corpus, evaluator, and <code>pypdftomd v0.4.0</code> release pins (SHA-256)</strong></summary>

- **Bench commit:** `7af1d8f4d0c09f51ea1a5c6ba5f66e993286d109`
  ([opendataloader-bench](https://github.com/opendataloader-project/opendataloader-bench)).
- **Evaluator digest (`evaluator_sha256`):**
  `99c22bd79c2fe4ada21c86c57f4ddc174a8c862f59a41f7d6635d31ce7a22942` (SHA-256 of
  a sorted JSON path→SHA-256 map over every `<bench>/src/**/*.py`, verified
  fail-closed before scoring; evaluator code is cloned, never vendored).
- **Reference hash (`reference_sha256`):**
  `5f914d7d139df3c7a3f0cc626526c300232476edcfe952073eac368909c8fb9a`.
- **pypdftomd release:** `v0.4.0`, tag commit
  `55389a227b10d2f5f09dff1a7db35bdd1b1959ce`.
  - Wheel: `pypdftomd-0.4.0-py3-none-any.whl`, SHA-256
    `b1310fd688deb31307d3ecf252301627edc26ed00d0c243b60b3b3fb705c0031`.
  - Sdist: `pypdftomd-0.4.0.tar.gz`, SHA-256
    `5636c7b8e1b5fc26a14e8ba3c7a9ccd33f3b4d957315fc0fcf1966b9c6db7e01`.
  - Scored runtime deps: `pymupdf==2.2`, `Pillow==13.0.0`, `pypdf==6.21.4`,
    `pdfminer.six==20251230` ([`pins/locks/pypdftomd.txt`](pins/locks/pypdftomd.txt)).
  - Locked config: `ocr_fallback=False`, `cache_dir=None` /
    `cache_enabled=False`, `page_breaks=False`, `workers=1`.
- **Evaluator deps (scored):** `rapidfuzz==3.14.6`, `apted==1.0.3`,
  `lxml==6.1.3`, `beautifulsoup4==4.15.0`
  ([`pins/locks/evaluator.txt`](pins/locks/evaluator.txt)).
- **Python (scored):** `3.12.10`. Upstream `opendataloader-bench` declares
  Python ≥3.13, so the evaluator is consumed by cloning its `src/`, never by
  `pip install`.

</details>

<details>
<summary><strong>Peer engine commits, models, and as-run settings</strong></summary>

- **Docling 2.155.0** (`4335cd36b13d927a3d3bc71d6b08e351251e6ff4`):
  `docling-core 2.108.0`, `docling-ibm-models 4.0.5`, `docling-parse 7.28.0`;
  Heron (`8f39ad3c`) + TableFormer-accurate (`docling-models` snapshot
  `21993208`); `torch==2.14.1+cpu`, 4 threads, CPU. Bare
  `DocumentConverter().convert(...).document.export_to_markdown()`, native text
  plus conditional RapidOCR (EasyOCR absent).
- **Liteparse 2.21.5** (tag `python-v2.21.5`,
  `0c42cb4c658aecc11ebc3070478702cc1d4779c7`): Markdown output, text-layer rules
  on bundled PDFium `chromium/8172`, `image_mode='off'`, OCR off,
  `extract_links=False`.
- **OpenDataLoader plain 2.5.24** (`3f3e6144cebb563732a5aee4432e98563390ef8d`):
  `wcag-algorithms 1.31.49`, `wcag-validation 1.31.229`, veraPDF parser
  `1.31.73`. `convert(..., format=['markdown'], table_method='cluster',
  image_output='off')`, Java rules, no models.
- **OpenDataLoader hybrid 2.5.24** (`3f3e6144cebb563732a5aee4432e98563390ef8d`):
  `hybrid='docling-fast'` with Docling `2.155.0` CPU backend + EasyOCR `1.7.2`,
  `image_output='off'`; as-run routing `97/200`, all `ok`.
- **pdf-inspector 1.27.0** (`2e490045545f842167f2af52331ef55ab77b9819`):
  `process_pdf(str(path)).markdown`, text-layer rules, no models.

Peer as-runs executed against bench-harness snapshot `340f25d`, which records
evaluator and PDF digests identical to `7af1d8f`.

</details>

## Venue & CI scope

CI runs syntax compilation, `ruff check`, CLI `--help` validation across every
runner and script, `verify_pins.py --check-env` against the released
`pypdftomd v0.4.0` wheel, and the full synthetic unit test suite (`tests/`),
without cloning the 200-PDF corpus or downloading ML models.

For full 6-row verification (model downloads + Java toolchain + hours of CPU),
use a **Kaggle CPU notebook** pinned to [Pins](#pins) with Python `3.12.10`
provisioned via `uv`. Local laptops cover rule-based smoke and full runs
(`pypdftomd`, `liteparse`, `pdf-inspector`, `odl_plain`).

## Corpus & licensing

The 200 PDFs derive from Upstage DP-Bench (90 Library of Congress + 90 OER + 20
Upstage-internal documents; datacard `license: mit`), fetched through the
Apache-2.0 `opendataloader-bench` clone. This repository ships no PDFs, and CI
refuses any tracked `*.pdf` or `corpus/` checkout via `tests/test_no_pdfs.py`.

The reproduction tooling in this repository is licensed under
AGPL-3.0-or-later (see [LICENSE](LICENSE)). The benchmark, corpus, engines, and
model weights are separate works fetched at reproduction time under their own
licenses; see [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).

## Repository layout

```text
pypdftomd-bench/
├── .github/workflows/ci.yml    # compile, ruff, CLI checks, env pins, unit tests
├── .gitattributes              # LF normalization
├── .gitignore                  # excludes corpus/, out/, .venv*, __pycache__/
├── LICENSE                     # AGPL-3.0-or-later (repro tooling)
├── THIRD_PARTY_NOTICES.md      # bench/corpus/engine/weight attribution
├── pyproject.toml              # ruff / Python tooling metadata (not a PyPI pkg)
├── README.md                   # this file
├── pins/
│   ├── expected.json           # every digest + 42 expected aggregates
│   └── locks/                  # evaluator.txt, pypdftomd.txt, peer lockfiles
├── runners/                    # all 6 engine runners
│   ├── pypdftomd.py
│   ├── docling.py
│   ├── liteparse.py
│   ├── odl_plain.py
│   ├── odl_hybrid.py
│   └── pdf_inspector.py
├── scripts/
│   ├── bootstrap_corpus.py     # clone-by-commit + integrity checks
│   └── verify_pins.py          # digest + dependency + score verification
└── tests/                      # synthetic-fixture unit tests + no-PDF guard
```
