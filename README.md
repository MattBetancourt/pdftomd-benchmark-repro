# PDFtoMD benchmark reproduction

Rerun the six full-corpus benchmark rows behind the PDFtoMD README scores —
PDFtoMD plus five peer engines — from pinned versions against the same 200
PDFs, ground truth, and evaluator sources. Every score below names its pin:
reproducing this benchmark means reproducing these exact versions, not newer
releases.

This repository contains no corpus PDFs. The 200-document corpus is fetched by
clone-by-commit at reproduction time and verified by digest before any scoring
run.

## Scores with pins

Higher is better, 0–1. All full-corpus rows cover the same 200 PDFs with zero
missing predictions: NID and NID-S score 200 documents, TEDS and TEDS-S score
42 reference-table documents, and MHS and MHS-S score 107 documents. Scores
print at 3dp; the 6dp gate values live in `pins/expected.json`. PDFtoMD leads
Docling 0.902 to 0.892 overall with zero model dependencies — no weights,
no GPU, just the text layer done carefully.

| Extractor | Version pin | Commit | Overall | NID | NID-S | TEDS | TEDS-S | MHS | MHS-S |
|---|---|---|---:|---:|---:|---:|---:|---:|---:|
| **PDFtoMD** | **0.3.51** | `27a683e` | **0.902** | **0.926** | **0.928** | 0.845 | 0.861 | **0.850** | **0.913** |
| Docling | 2.155.0 | `4335cd3` | 0.892 | 0.906 | 0.859 | **0.925** | **0.944** | 0.830 | 0.905 |
| Liteparse | 2.21.5 | `0c42cb4` | 0.891 | 0.918 | 0.922 | 0.823 | 0.841 | 0.838 | 0.901 |
| OpenDataLoader hybrid | 2.5.24 | `3f3e614` | 0.880 | 0.920 | 0.910 | 0.676 | 0.911 | 0.823 | 0.888 |
| pdf-inspector | 1.27.0 | `2e49004` | 0.870 | 0.911 | 0.901 | 0.800 | 0.842 | 0.777 | 0.859 |
| OpenDataLoader plain | 2.5.24 | `3f3e614` | 0.843 | 0.913 | 0.917 | 0.483 | 0.506 | 0.757 | 0.837 |

Short commits above; full SHAs are in [Pins](#pins).

- **Metrics:** **Overall** is the per-document mean of available NID, TEDS,
  and MHS scores averaged across all 200 documents (not the mean of the three
  column means). **NID** is normalized text sequence similarity across the
  full Markdown output; **NID-S** is the same comparison after removing
  tables. **TEDS** is table structure and cell-text similarity; **TEDS-S** is
  table structure without cell text. **MHS** is heading and content-grouping
  similarity, and **MHS-S** is that grouping structure without text; the
  evaluator treats all heading levels (`#`, `##`, and so on) as equivalent.
- **As-run settings:** engines keep their recorded extraction settings,
  including model and OCR differences, so this is an as-run quality
  comparison rather than a single-mechanism ablation:
  - PDFtoMD 0.3.51: `ocr_fallback=False`, `cache_dir=None`,
    `page_breaks=False`, `workers=1`, PyMuPDF 2.2.
  - Docling 2.155.0: bare
    `DocumentConverter().convert(...).document.export_to_markdown()`, native
    text plus conditional OCR, layout + TableFormer models, CPU.
  - Liteparse 2.21.5: Markdown output, text-layer rules, `image_mode` off,
    OCR off, `extract_links` false.
  - OpenDataLoader hybrid 2.5.24: `hybrid='docling-fast'` with a Docling
    2.155.0 CPU backend (`97/200` documents routed to the backend, all `ok`),
    `image_output='off'`.
  - pdf-inspector 1.27.0: `process_pdf(str(path)).markdown`, text-layer rules,
    no models.
  - OpenDataLoader plain 2.5.24: `convert(..., format=['markdown'],
    table_method='cluster', image_output='off')`, Java rules, no models.
- **PDFtoMD 6dp values** (rounding-check aid): Overall `0.901592`, NID
  `0.926264`, NID-S `0.927932`, TEDS `0.844525`, TEDS-S `0.861494`, MHS
  `0.850215`, MHS-S `0.912820`.
- **Out of scope (notes only):** Marker 2.0.0 ran on a 68-document hard subset
  and cannot be ranked against full-corpus rows. PyMuPDF4LLM 2.1 ran in a
  separate pairwise comparison against an earlier baseline and was not rerun
  here.

## Pins

`pins/expected.json` carries every digest below plus the 42 expected 6dp
aggregates (seven metrics × six rows); `pins/locks/` carries one lockfile per
runner plus the evaluator lockfile.

- **Bench commit:** `7af1d8f4d0c09f51ea1a5c6ba5f66e993286d109`
  ([opendataloader-bench](https://github.com/opendataloader-project/opendataloader-bench),
  still upstream HEAD as of 2026-11-30).
- **Evaluator digest:** `99c22bd79c2fe4ada21c86c57f4ddc174a8c862f59a41f7d6635d31ce7a22942`
  (method in [Evaluator digest](#evaluator-digest)).
- **Reference hash:** `5f914d7d139df3c7a3f0cc626526c300232476edcfe952073eac368909c8fb9a`.
- **PDFtoMD release:** `v0.3.51`, tag commit
  `27a683ef2fd36b02964a8eab49d5b757d3fd90a3`.
  - Wheel `pdftomd-0.3.51-py3-none-any.whl`, SHA-256
    `04a0c79b50dde3e4359d1099298136142dc2f7aaf193cb1cdca1d115430765fc`.
  - Sdist `pdftomd-0.3.51.tar.gz`, SHA-256
    `efe7a0b449c64b8670f43cad26c3dda800b8a6093304f1620235aeb51df51ce8`.
  - Scored runtime deps: `pymupdf==2.2`, `Pillow==12.2.0`, `pypdf==6.12.1`,
    `pdfminer.six==20251230`.
  - Locked config: `ocr_fallback=False`, `cache_dir=None` /
    `cache_enabled=False`, `page_breaks=False`, `workers=1`.
- **Evaluator deps (scored):** `rapidfuzz==3.14.6`, `apted==1.0.3`,
  `lxml==6.1.3`, plus the `beautifulsoup4` exact pin recorded in
  `pins/expected.json` and `pins/locks/evaluator.txt`.
- **Python (scored):** `3.12.10`. The bench declares Python ≥3.13, so the
  evaluator is consumed by cloning its `src/`, never by `pip install`.
- **Docling:** 2.155.0, commit
  `4335cd36b13d927a3d3bc71d6b08e351251e6ff4` (docling-core 2.108.0,
  docling-ibm-models 4.0.5, docling-parse 7.28.0; Heron + TableFormer-accurate
  via `docling-models` snapshot `21993208`; `torch==2.14.1+cpu`, 4 threads, CPU).
- **Liteparse:** 2.21.5 (Python), tag `python-v2.21.5`, commit
  `0c42cb4c658aecc11ebc3070478702cc1d4779c7` (PDFium chromium/8172 bundled).
- **OpenDataLoader (plain + hybrid):** 2.5.24, commit
  `3f3e6144cebb563732a5aee4432e98563390ef8d` (`wcag-algorithms` 1.31.49,
  `wcag-validation` 1.31.229, veraPDF parser 1.31.73; the JRE is pinned at
  verification time and recorded in the run log).
- **ODL hybrid backend:** Docling 2.155.0 stack (above) + EasyOCR 1.7.2;
  as-run routing `97/200`, all `ok`.
- **pdf-inspector:** 1.27.0, commit
  `2e490045545f842167f2af52331ef55ab77b9819`.

Peer as-runs executed against bench-harness snapshot `340f25d`, which records
evaluator and PDF digests identical to `7af1d8f`.

## Evaluator digest

The README "evaluator digest" is the runner's `evaluator_sha256`: the SHA-256
of a JSON path→SHA-256 map over **every** `<bench>/src/**/*.py`, not
`evaluator.py` alone. Its pinned value is
`99c22bd79c2fe4ada21c86c57f4ddc174a8c862f59a41f7d6635d31ce7a22942`, verified
before scoring (fail closed). Scoring uses the bench clone's own modules
(`evaluator.py`, `evaluator_heading_level.py`, `evaluator_reading_order.py`,
`evaluator_table.py`, `evaluator_table_detection.py`, `evaluator_triage.py`,
`converter_markdown_table.py`); no metrics are reimplemented. The bench is
Apache-2.0 with no NOTICE file at the pin; evaluator code is cloned, never
vendored (see [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md)).

## Reproduce from a fresh clone

Prerequisites: `git`, Python `3.12.10`, and — for the rows that need them — a
pinned JRE (OpenDataLoader rows) and model downloads (Docling and hybrid
rows; see [Venue](#venue)).

```text
git clone <repro-repo> && cd benchmark-repro
python scripts/bootstrap_corpus.py        # clone 7af1d8f + verify digests (fail closed)
python scripts/verify_pins.py             # installed wheel/SHA, Python, dep versions (fail closed)
python scripts/benchmark_pdftomd.py       # full 200, locked config
python runners/docling.py                 # ... one per peer row
python runners/liteparse.py
python runners/odl_plain.py
python runners/odl_hybrid.py
python runners/pdf_inspector.py
python scripts/verify_pins.py --check-scores out/   # tolerance gate
```

- `bootstrap_corpus.py` clones with `git -c core.autocrlf=false`, checks out
  `7af1d8f`, and requires exactly 200 PDFs with matching ground-truth stems
  plus matching corpus, evaluator, and reference digests. The
  `core.autocrlf=false` is normative: line-ending conversion changes raw file
  bytes and fails the digest check closed.
- `--limit N` smoke runs stay explicit-only; a limited run never claims a
  verification verdict.

## Corpus (clone-by-commit, never redistributed)

The 200 PDFs derive from Upstage DP-Bench (90 Library of Congress + 90 OER +
20 Upstage-internal documents; datacard `license: mit`), fetched through the
opendataloader-bench clone, which is Apache-2.0. Both notices apply (see
[THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md)). This repository ships no
PDFs, and CI refuses any tracked `*.pdf` or `corpus/` checkout via
`tests/test_no_pdfs.py`.

## Tolerance gate

`verify_pins.py --check-scores out/` enforces three gates:

- **Primary gate (all six rows, 42 aggregates):** each reproduced aggregate
  must satisfy `|repro − expected.json (6dp)| ≤ 0.0005`, and its 3dp rounding
  must additionally match the printed README value.
- **Determinism gate (all runners except ODL hybrid):** a same-container rerun
  must reproduce byte-identical per-doc predictions (config is single-worker
  with cache and OCR off); any diff fails.
- **ODL hybrid handling:** hybrid routes a subset of documents to a Docling
  CPU backend server, so routing and model output may vary by platform. Hybrid
  passes if (a) all aggregates fall inside the observed band pinned by the
  verification run below, (b) the routed-document count is within **±5** of
  the as-run `97/200`, and (c) per-doc diffs versus pinned predictions are
  confined to routed documents.

> **Observed band (verification 2026-12-01, Kaggle CPU, kernels
> `mattbetancourt/pte-verify-*`):** all six rows `verify-pass`; hybrid routed
> **97/200** (method: `hybrid_server.log` `POST /v1/convert/file` count, zero
> unknown-routing docs). Per-metric repro deltas vs pins: overall `3.9e-07`,
> all seven aggregates inside ±0.001, so the observed band is **±0.001**.

The first verification run from the installed release wheel doubles as the
public-port check: the PDFtoMD row must pass the primary gate from that wheel.

## Venue

CI cannot do the full verification run (model downloads + Java toolchain +
hours of CPU): it runs lint, unit tests on synthetic fixtures, runner `--help`
validation, and `verify_pins.py --check-env` without models. The recommended
venue for the authoritative six-row verification (all 42 aggregates plus the
hybrid routing count) is a **Kaggle CPU notebook** pinned to [Pins](#pins):
the model-backed rows already ran there. Provision the scored Python 3.12.10
explicitly (for example a uv-managed interpreter at the top of the notebook)
rather than relying on the image's fixed interpreter; if 3.12.10 proves
unavailable, record the substitute interpreter in the run log and treat any
gate failure as blocking. Laptops cover rule-based smoke and full runs
(`--limit`, plus full pdftomd/liteparse/pdf-inspector/ODL-plain). The
verification notebook and its `evaluation.json` outputs are published
alongside this repo; corpus PDFs in the notebook come from the same
clone-by-commit step, never from a checked-in copy.

## Frozen as-run comparison

> These scores are a **frozen as-run comparison** at the pinned versions
> below, not a ranking of current releases. Reproducing this benchmark means
> reproducing **these exact versions**; do not substitute newer releases and
> expect the same numbers.

| Engine | Pinned (repro) | Upstream latest (2026-11-30) |
|---|---|---|
| opendataloader-bench | `7af1d8f` (HEAD — current) | `7af1d8f` |
| Docling | 2.155.0 (current; re-pinned 2026-12-01, prior 2.141.0) | 2.155.0 |
| Liteparse | 2.21.5 (current; re-pinned 2026-12-01, prior 2.16.0) | 2.21.5 |
| OpenDataLoader plain | 2.5.24 (current; re-pinned 2026-12-01, prior 2.5.14) | v2.5.24 |
| OpenDataLoader hybrid | 2.5.24 (current; re-pinned 2026-12-01, prior 2.5.14) | v2.5.24 |
| pdf-inspector | 1.27.0 (current; re-pinned 2026-12-01, prior 1.25.2; re-measured identical) | v1.27.0 |

Full commit SHAs are in [Pins](#pins). (Marker 2.0.0 → v2.2.0 and PyMuPDF4LLM
2.1 → 2.2 moved too, but both are out of scope.)

## Repository layout

```text
benchmark-repro/
├── LICENSE                    # AGPL-3.0-or-later (repro tooling)
├── THIRD_PARTY_NOTICES.md      # bench/corpus/engine/weight attribution
├── README.md                   # this file
├── pins/
│   ├── expected.json           # every digest + 42 expected aggregates
│   └── locks/                  # per-runner lockfiles + evaluator.txt
├── scripts/
│   ├── bootstrap_corpus.py     # clone-by-commit + integrity checks
│   ├── verify_pins.py          # digest + dependency + score verification
│   └── benchmark_pdftomd.py    # PDFtoMD full-200 runner
├── runners/                    # one peer runner per README peer row
│   ├── docling.py  liteparse.py  odl_plain.py
│   ├── odl_hybrid.py  pdf_inspector.py
├── tests/                      # synthetic-fixture unit tests + no-PDF guard
└── .github/workflows/ci.yml    # lint + unit tests, no full runs
```

## License

The reproduction tooling in this repository is licensed under
AGPL-3.0-or-later (see [LICENSE](LICENSE)). The benchmark, corpus, peer
engines, and model weights are separate works fetched at reproduction time
under their own licenses; see
[THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).
