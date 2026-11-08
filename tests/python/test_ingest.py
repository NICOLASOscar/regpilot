"""Offline tests for PDF extraction & chunking (no Ollama needed)."""
from pathlib import Path

import pymupdf
import pytest

from regpilot.ingest import Page, chunk_pages, extract_pages


def make_pdf(path: Path, pages: list[str]) -> Path:
    doc = pymupdf.open()
    for i, body in enumerate(pages, 1):
        p = doc.new_page()
        p.insert_text((50, 40), "ACME Corp confidential  Page %d" % i)   # running header
        p.insert_text((50, 80), body)
    doc.set_toc([[1, "1. Intro", 1], [1, "2. Registers", 2]])
    doc.save(path)
    return path


def test_pages_numbered_and_headers_stripped(tmp_path):
    pdf = make_pdf(tmp_path / "x.pdf", ["intro text here", "RegFoo 0x12 reset", "more registers"])
    pages = extract_pages(pdf)
    assert [p.number for p in pages] == [1, 2, 3]
    assert all("ACME" not in p.text for p in pages)
    assert [p.section for p in pages] == ["1. Intro", "2. Registers", "2. Registers"]


def test_chunks_never_cross_pages_and_keep_page():
    line = "RegValue 0xAB some explanatory sentence about the register"
    pages = [Page(1, "A", "\n".join([line] * 60)), Page(2, "B", "page two: RegBar 0x34 controls the standby timer")]
    chunks = chunk_pages(pages, "dev", size=500, overlap=100)
    assert {c.page for c in chunks} == {1, 2}
    assert all(len(c.text) <= 500 + len(line) for c in chunks)
    assert len({c.id for c in chunks}) == len(chunks)
    assert [c.section for c in chunks if c.page == 2] == ["B"]


@pytest.mark.skipif(not Path("datasheets/bme280.pdf").exists(), reason="datasheet not downloaded")
def test_real_bme280_calibration_table_page():
    pages = extract_pages(Path("datasheets/bme280.pdf"))
    assert "dig_H4" in pages[23].text   # Table 16, printed page 24
