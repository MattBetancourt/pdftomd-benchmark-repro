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

## Peer engine code

Each peer runner reinstalls its pinned release at reproduction time; no engine
code is vendored here.

- **Docling 2.141.0** (commit
  `4f00195b8dadbc1a67f4cefae6b619c47e4e515f`): MIT code in all four pinned
  repositories (docling, docling-core, docling-ibm-models, docling-parse).
  Source: [docling-project/docling at
  4f00195b…](https://github.com/docling-project/docling/tree/4f00195b8dadbc1a67f4cefae6b619c47e4e515f).
- **Liteparse 2.16.0** (commit
  `9f17a9d979a82eaeae5ab9e8f23fb160ed5d1b8e`): Apache-2.0
  ([Cargo.toml](https://github.com/run-llama/liteparse/blob/9f17a9d979a82eaeae5ab9e8f23fb160ed5d1b8e/Cargo.toml#L14),
  [LICENSE](https://github.com/run-llama/liteparse/blob/9f17a9d979a82eaeae5ab9e8f23fb160ed5d1b8e/LICENSE#L1)).
- **OpenDataLoader 2.5.14** (commit
  `215e80f11b23ac55feb8a91a754244ad78dc3069`): Apache-2.0
  ([LICENSE](https://github.com/opendataloader-project/opendataloader-pdf/blob/215e80f11b23ac55feb8a91a754244ad78dc3069/LICENSE#L1-L15)).
  - The veraPDF `wcag-algorithms` component is dual-licensed
    GPL-3.0-or-later OR MPL-2.0-or-later ([library license
    declaration](https://github.com/veraPDF/veraPDF-wcag-algs/blob/4bd8797abdf3020497b645312a2c8b2bfd25abcd/src/main/java/org/verapdf/wcag/algorithms/semanticalgorithms/consumers/LinesPreprocessingConsumer.java#L1-L19)),
    distributed by ODL under MPL-2.0 ([ODL third-party
    list](https://github.com/opendataloader-project/opendataloader-pdf/blob/215e80f11b23ac55feb8a91a754244ad78dc3069/THIRD_PARTY/THIRD_PARTY_LICENSES.md#L1-L5)).
- **pdf-inspector 1.25.2** (commit
  `ef52f77850b29189048797a48b24862251f54fe7`): MIT
  ([LICENSE](https://github.com/firecrawl/pdf-inspector/blob/ef52f77850b29189048797a48b24862251f54fe7/LICENSE#L1-L21)).
  Its bundled Adobe CMap data carries its own permissive notice ([CMap
  license](https://github.com/firecrawl/pdf-inspector/blob/ef52f77850b29189048797a48b24862251f54fe7/external/bcmaps/LICENSE#L1-L36)).

## Model weights

Model-weight terms are separate from engine code licenses.

- **Heron layout detector** (executed revision
  `8f39ad3c0b4c58e9c2d2c84a38465abf757272d8`): Apache-2.0 model card at the
  executed revision ([card](https://huggingface.co/docling-project/docling-layout-heron/blob/8f39ad3c0b4c58e9c2d2c84a38465abf757272d8/README.md)).
- **TableFormer accurate assets** (`docling-models` v2.3.0, revision
  `fc0f2d45e2218ea24bce5045f58a389aed16dc23`): "The TableFormer repository
  card lists CDLA-Permissive-2.0 and Apache-2.0 without assigning each file."
  No per-file weight license is inferred here; consult the card
  ([card](https://huggingface.co/docling-project/docling-models/blob/fc0f2d45e2218ea24bce5045f58a389aed16dc23/README.md)).
- **EasyOCR 1.7.2 detection and recognition weights** (ODL hybrid backend
  only): terms are per their model cards; weight license details were not
  independently reviewed here. Upstream:
  [JaidedAI/EasyOCR](https://github.com/JaidedAI/EasyOCR).
- The pdf-inspector optional OCR weights are not used: the repro runs its
  rule-based path with no models.

## Runner dependencies

Runner dependencies are installed separately by the package manager at the
versions in `pins/locks/`; their own licenses apply to those packages.
