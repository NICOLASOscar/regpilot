"""Hybrid datasheet search: dense (nomic-embed-text) + exact identifier matching.

Small embedding models are weak at exact tokens such as `RegFrfMsb`, `0x88` or `dig_T1`,
which are exactly what a driver needs. So identifiers found in the query are also matched
literally (Chroma `$contains`), and both lists are merged with reciprocal-rank fusion.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass

from .config import Config
from .ingest import QUERY_PREFIX, collection, embed

IDENT = re.compile(r"\b(?:Reg[A-Za-z0-9]+|0x[0-9A-Fa-f]{2,4}|dig_[A-Z]\d|[a-z]+_[a-z0-9_]+|[A-Z]{2,}[A-Za-z0-9_]*)\b")
RRF_K = 60


@dataclass
class Hit:
    id: str
    page: int
    section: str
    text: str
    score: float

    def cite(self) -> str:
        return f"p. {self.page}" + (f", {self.section}" if self.section else "")


def identifiers(query: str) -> list[str]:
    seen = []
    for m in IDENT.findall(query):
        if m not in seen and m not in {"SPI", "I2C", "MHz", "LoRa"}:
            seen.append(m)
    return seen[:4]


def search(component: str, query: str, cfg: Config, k: int = 5) -> list[Hit]:
    client, name = collection(cfg, component)
    col = client.get_collection(name)
    pool = max(k * 4, 20)
    ranks: dict[str, float] = {}
    docs: dict[str, tuple[str, dict]] = {}

    def add(ids, documents, metas):
        for r, (i, d, m) in enumerate(zip(ids, documents, metas)):
            ranks[i] = ranks.get(i, 0.0) + 1.0 / (RRF_K + r)
            docs[i] = (d, m)

    qv = embed([query], cfg, prefix=QUERY_PREFIX)[0]
    res = col.query(query_embeddings=[qv], n_results=pool)
    add(res["ids"][0], res["documents"][0], res["metadatas"][0])

    for ident in identifiers(query):
        res = col.query(query_embeddings=[qv], n_results=pool,
                        where_document={"$contains": ident})
        add(res["ids"][0], res["documents"][0], res["metadatas"][0])

    best = sorted(ranks.items(), key=lambda kv: -kv[1])[:k]
    return [Hit(i, docs[i][1]["page"], docs[i][1]["section"], docs[i][0], s) for i, s in best]


def read_page(component: str, page: int, cfg: Config) -> str:
    pages = json.loads((cfg.path("data_dir") / "pages" / f"{component}.json").read_text())
    if not 1 <= page <= len(pages):
        return f"error: page must be between 1 and {len(pages)}"
    p = pages[page - 1]
    return f"[{component} p. {p['number']} — {p['section']}]\n{p['text']}"
