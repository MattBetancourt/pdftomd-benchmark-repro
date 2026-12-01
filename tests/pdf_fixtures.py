"""Minimal PDF fixtures for benchmark-runner tests (text pages only)."""

from __future__ import annotations

from pathlib import Path

import pymupdf


def write_pdf(path: Path, pages: list[str | None]) -> Path:
    """Write text or blank pages, numbered from one."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with pymupdf.open() as doc:
        doc.set_metadata({"title": "Benchmark fixture", "author": "Test author"})
        for number, body in enumerate(pages, 1):
            page = doc.new_page(width=612, height=792)
            if body:
                page.insert_text((54, 60), f"Section {number}", fontsize=18)
                page.insert_textbox(pymupdf.Rect(54, 90, 558, 350), body, fontsize=11)
        doc.save(str(path))
    return path
