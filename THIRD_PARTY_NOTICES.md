# Third-party notices

The reproduction tooling in this repository (runners, bootstrap and
verification scripts, tests) is licensed under AGPL-3.0-or-later (see
[LICENSE](LICENSE)). The benchmark, corpus, peer engines, and model weights
below are separate works: they are fetched at reproduction time, never
redistributed from this repository, and their own licenses apply.

## Benchmark and evaluator: Apache-2.0

Source: [opendataloader-bench, commit
7af1d8f4d0c09f51ea1a5c6ba5f66e993286d109](https://github.com/opendataloader-project/opendataloader-bench/tree/7af1d8f4d0c09f51ea1a5c6ba5f66e993286d109).

The evaluator (`src/*.py`, digest `99c22bd7…`) is consumed by cloning the
bench repository; no evaluator code is vendored here. The bench is Apache-2.0
with no NOTICE file at the pinned commit.

## Corpus: Apache-2.0 + MIT

The 200 PDFs are fetched by clone-by-commit through the bench clone above and
are never redistributed from this repository.

- opendataloader-bench (commit `7af1d8f…`) is Apache-2.0.
- The PDFs derive from Upstage DP-Bench (90 Library of Congress + 90 OER + 20
  Upstage-internal documents; datacard `license: mit`):
  [upstage/dp-bench](https://huggingface.co/datasets/upstage/dp-bench). The
  DP-Bench MIT terms apply alongside the bench Apache-2.0 attribution.

## Engine code

Each runner installs its pinned release at reproduction time; no engine code is
vendored here.

- **pypdftomd 0.4.0** (commit
  `55389a227b10d2f5f09dff1a7db35bdd1b1959ce`): AGPL-3.0-or-later.
  Source: [MattBetancourt/pypdftomd at
  55389a22…](https://github.com/MattBetancourt/pypdftomd/tree/55389a227b10d2f5f09dff1a7db35bdd1b1959ce).
- **Docling 2.155.0** (commit
  `4335cd36b13d927a3d3bc71d6b08e351251e6ff4`): MIT code in all four pinned
  repositories (docling 2.155.0, docling-core 2.108.0, docling-ibm-models 4.0.5,
  docling-parse 7.28.0).
  Source: [docling-project/docling at
  4335cd36…](https://github.com/docling-project/docling/tree/4335cd36b13d927a3d3bc71d6b08e351251e6ff4).
- **Liteparse 2.21.5** (tag `python-v2.21.5`, commit
  `0c42cb4c658aecc11ebc3070478702cc1d4779c7`): Apache-2.0
  ([Cargo.toml](https://github.com/run-llama/liteparse/blob/0c42cb4c658aecc11ebc3070478702cc1d4779c7/Cargo.toml),
  [LICENSE](https://github.com/run-llama/liteparse/blob/0c42cb4c658aecc11ebc3070478702cc1d4779c7/LICENSE)).
- **OpenDataLoader 2.5.24** (commit
  `3f3e6144cebb563732a5aee4432e98563390ef8d`): Apache-2.0
  ([LICENSE](https://github.com/opendataloader-project/opendataloader-pdf/blob/3f3e6144cebb563732a5aee4432e98563390ef8d/LICENSE)).
  - The veraPDF `wcag-algorithms` component (1.31.49) is dual-licensed
    GPL-3.0-or-later OR MPL-2.0-or-later, distributed by ODL under MPL-2.0
    ([ODL third-party
    list](https://github.com/opendataloader-project/opendataloader-pdf/blob/3f3e6144cebb563732a5aee4432e98563390ef8d/THIRD_PARTY/THIRD_PARTY_LICENSES.md)).
- **pdf-inspector 1.27.0** (commit
  `2e490045545f842167f2af52331ef55ab77b9819`): MIT
  ([LICENSE](https://github.com/firecrawl/pdf-inspector/blob/2e490045545f842167f2af52331ef55ab77b9819/LICENSE)).
  Its bundled Adobe CMap data carries its own permissive notice ([CMap
  license](https://github.com/firecrawl/pdf-inspector/blob/2e490045545f842167f2af52331ef55ab77b9819/external/bcmaps/LICENSE)).

## Model weights

Model-weight terms are separate from engine code licenses.

- **Heron layout detector** (executed revision
  `8f39ad3c0b4c58e9c2d2c84a38465abf757272d8`): Apache-2.0 model card at the
  executed revision ([card](https://huggingface.co/docling-project/docling-layout-heron/blob/8f39ad3c0b4c58e9c2d2c84a38465abf757272d8/README.md)).
- **TableFormer accurate assets** (`docling-models` snapshot
  `2199320848bb9a8a519d22e4b528185a4f9a6f64`, weight bytes identical to
  `v2.3.0` / `fc0f2d45e2218ea24bce5045f58a389aed16dc23`): "The TableFormer
  repository card lists CDLA-Permissive-2.0 and Apache-2.0 without assigning
  each file." No per-file weight license is inferred here; consult the card
  ([card](https://huggingface.co/docling-project/docling-models/blob/2199320848bb9a8a519d22e4b528185a4f9a6f64/README.md)).
- **EasyOCR 1.7.2 detection and recognition weights** (ODL hybrid backend
  only): terms are per their model cards; weight license details were not
  independently reviewed here. Upstream:
  [JaidedAI/EasyOCR](https://github.com/JaidedAI/EasyOCR).
- The pdf-inspector optional OCR weights are not used: the repro runs its
  rule-based path with no models.

## Runner dependencies

Runner dependencies are installed separately by the package manager at the
versions in `pins/locks/`; their own licenses apply to those packages.
