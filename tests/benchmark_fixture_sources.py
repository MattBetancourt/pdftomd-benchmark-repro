"""An external deterministic evaluator for public benchmark-runner tests.

The runner imports this source from a temporary benchmark checkout. Its scores
are prescribed inputs to comparison arithmetic, not extraction-quality metrics.
"""

EVALUATOR_SOURCE = '''"""Deterministic external evaluator, independent of runner implementation."""
import json
from dataclasses import dataclass
from pathlib import Path
from statistics import mean

KEYS = ("overall", "nid", "nid_s", "teds", "teds_s", "mhs", "mhs_s")
CONTROL = Path(__file__).resolve().parent.parent / "scores.json"
# Per-document scores base + slope * number: dyadic, so every delta is exact,
# distinct across documents, and no two modes give one document equal scores.
SPREAD = {
    "spread-a": (0.25, 1 / 1024),
    "spread-b": (0.5, 1 / 2048),
    "spread-c": (0.75, -1 / 1024),
}


@dataclass
class Document:
    document_id: str
    overall: float
    nid: float
    nid_s: float
    teds: float | None
    teds_s: float | None
    mhs: float | None
    mhs_s: float | None
    prediction_available: bool = True


def _evaluate_single_document(document_id, ground_truth, prediction):
    mode = json.loads(CONTROL.read_text(encoding="utf-8"))["mode"]
    if mode == "failure":
        raise RuntimeError("External evaluator intentionally failed")
    assert "PUBLICBENCHTOKEN" in ground_truth.read_text(encoding="utf-8")
    output = prediction.read_text(encoding="utf-8")
    assert not output.startswith("<!-- extraction-summary:")
    assert "PUBLICBENCHTOKEN" in output
    number = int(document_id)
    if mode == "interrupt" and number == 100:
        raise KeyboardInterrupt
    value = {"improved": 0.75, "smoke-scores": 0.125}.get(mode, 0.5)
    if mode in SPREAD:
        base, slope = SPREAD[mode]
        value = base + slope * number
    record = Document(document_id, value, value, value,
                      value if number < 42 else None,
                      value if number < 42 else None,
                      value if number < 107 else None,
                      value if number < 107 else None)
    if mode == "flat-overall" and number == 0:
        record.nid = 0.75
        record.teds = 0.25
        record.mhs_s = 0.875
    return record


def _aggregate_document_scores(records):
    mode = json.loads(CONTROL.read_text(encoding="utf-8"))["mode"]
    scores = {
        key + "_mean": mean(getattr(record, key) for record in records
                            if getattr(record, key) is not None)
        for key in KEYS
    }
    return {
        "score": scores,
        "nid_count": 199 if mode == "wrong-count" else len(records),
        "teds_count": sum(record.teds is not None for record in records),
        "mhs_count": sum(record.mhs is not None for record in records),
        "missing_predictions": 0,
    }
'''
