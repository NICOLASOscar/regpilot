"""Datasheet ingestion: PDF -> cleaned pages -> page-anchored chunks -> embeddings -> ChromaDB.

Every chunk keeps the PDF page it comes from (1-based, as printed by a PDF viewer) and the
nearest section title from the PDF outline, so that the agent can cite "p. 90, §6.1".
Raw page text is also saved to data/pages/<component>.json for the read_page tool.
"""
from __future__ import annotations

import json
import re
from collections import Counter
from dataclasses import asdict, dataclass
from pathlib import Path

import pymupdf

from .config import Config

CHUNK_CHARS = 1200      # ~300-400 tokens: fits nomic-embed-text's window with margin
OVERLAP_CHARS = 200
DOC_PREFIX = "search_document: "   # nomic-embed-text task prefixes
QUERY_PREFIX = "search_query: "


@dataclass
class Page:
    number: int          # 1-based PDF page
    section: str
    text: str


@dataclass
class Chunk:
    id: str
    component: str
    page: int
    section: str
    text: str


def _norm(line: str) -> str:
    """Normalise a line for header/footer detection (page numbers, revisions vary)."""
    return re.sub(r"\d+", "#", line.strip().lower())


def _sections_by_page(doc: pymupdf.Document) -> dict[int, str]:
    """Map each page to the last outline entry starting on or before it."""
    first: dict[int, str] = {}   # first heading starting on a page labels that page
    last: dict[int, str] = {}    # last heading on a page is inherited by following pages
    for _level, title, page in doc.get_toc(simple=True):
        if page >= 1:
            first.setdefault(page, title.strip())
            last[page] = title.strip()
    out: dict[int, str] = {}
    current = ""
    for p in range(1, doc.page_count + 1):
        out[p] = first.get(p, current)
        current = last.get(p, current)
    return out


def extract_pages(pdf: Path) -> list[Page]:
    doc = pymupdf.open(pdf)
    raw = [p.get_text("text") for p in doc]
    # Lines present on more than 40 % of pages are running headers/footers.
    counts = Counter()
    for t in raw:
        counts.update({_norm(l) for l in t.splitlines() if l.strip()})
    boiler = {k for k, v in counts.items() if v > 0.4 * len(raw)}
    sections = _sections_by_page(doc)
    pages = []
    for i, t in enumerate(raw, start=1):
        lines = [l.rstrip() for l in t.splitlines() if l.strip() and _norm(l) not in boiler]
        text = "\n".join(lines).replace("\u00ad", "")   # soft hyphens split register names
        pages.append(Page(i, sections.get(i, ""), text))
    return pages


def chunk_pages(pages: list[Page], component: str,
                size: int = CHUNK_CHARS, overlap: int = OVERLAP_CHARS) -> list[Chunk]:
    """Split each page on line boundaries; chunks never straddle two pages."""
    chunks: list[Chunk] = []
    for pg in pages:
        lines = pg.text.splitlines()
        buf: list[str] = []
        n = 0
        idx = 0

        def flush():
            nonlocal idx
            text = "\n".join(buf).strip()
            if len(text) >= 40:   # skip near-empty fragments (figure captions alone, etc.)
                chunks.append(Chunk(f"{component}-p{pg.number}-{idx}", component,
                                    pg.number, pg.section, text))
                idx += 1

        for line in lines:
            if n + len(line) > size and buf:
                flush()
                # keep the tail of the previous chunk as overlap
                tail, t = [], 0
                for l in reversed(buf):
                    if t + len(l) > overlap:
                        break
                    tail.insert(0, l)
                    t += len(l) + 1
                buf, n = tail, t
            buf.append(line)
            n += len(line) + 1
        if buf:
            flush()
    return chunks


def embed(texts: list[str], cfg: Config, prefix: str = DOC_PREFIX, batch: int = 32) -> list[list[float]]:
    import ollama
    client = ollama.Client(host=cfg.ollama_host)
    out: list[list[float]] = []
    for i in range(0, len(texts), batch):
        r = client.embed(model=cfg.embed_model, input=[prefix + t for t in texts[i:i + batch]])
        out.extend(r["embeddings"])
    return out


def collection(cfg: Config, component: str):
    import chromadb
    client = chromadb.PersistentClient(path=str(cfg.path("chroma_dir")))
    return client, f"ds_{component}"


def ingest(component: str, cfg: Config, pdf: Path | None = None) -> dict:
    pdf = pdf or cfg.path("datasheet_dir") / f"{component}.pdf"
    if not pdf.exists():
        raise FileNotFoundError(f"{pdf} missing — see datasheets/README.md")
    pages = extract_pages(pdf)
    chunks = chunk_pages(pages, component)

    pages_dir = cfg.path("data_dir") / "pages"
    pages_dir.mkdir(parents=True, exist_ok=True)
    (pages_dir / f"{component}.json").write_text(
        json.dumps([asdict(p) for p in pages], ensure_ascii=False, indent=0))

    vectors = embed([f"[{c.section}] {c.text}" for c in chunks], cfg)
    client, name = collection(cfg, component)
    try:
        client.delete_collection(name)
    except Exception:
        pass
    col = client.create_collection(name, metadata={"hnsw:space": "cosine",
                                                   "embed_model": cfg.embed_model,
                                                   "source": pdf.name})
    col.add(ids=[c.id for c in chunks], embeddings=vectors, documents=[c.text for c in chunks],
            metadatas=[{"page": c.page, "section": c.section, "component": component}
                       for c in chunks])
    return {"component": component, "pages": len(pages), "chunks": len(chunks)}
