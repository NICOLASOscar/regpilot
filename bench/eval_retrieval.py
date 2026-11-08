"""Retrieval quality: recall@k of datasheet search against bench/retrieval_gold.yaml.

Usage: python bench/eval_retrieval.py [-k 5] [--dense-only]
"""
import argparse
import sys
import time
from pathlib import Path

import yaml

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from regpilot import retrieve  # noqa: E402
from regpilot.config import load_config  # noqa: E402

p = argparse.ArgumentParser()
p.add_argument("-k", type=int, default=5)
p.add_argument("--dense-only", action="store_true")
a = p.parse_args()

if a.dense_only:
    retrieve.identifiers = lambda q: []

cfg = load_config()
gold = yaml.safe_load((Path(__file__).parent / "retrieval_gold.yaml").read_text())
total = hit1 = hitk = 0
t0 = time.perf_counter()
for comp, items in gold.items():
    for it in items:
        hits = retrieve.search(comp, it["q"], cfg, k=a.k)
        pages = [h.page for h in hits]
        ok1 = pages[:1] and pages[0] in it["pages"]
        okk = any(pg in it["pages"] for pg in pages)
        total += 1; hit1 += bool(ok1); hitk += okk
        print(f"{'✓' if okk else '✗'} {comp:7} {pages} want {it['pages']}  {it['q'][:60]}")
dt = time.perf_counter() - t0
print(f"\nmode={'dense' if a.dense_only else 'hybrid'} recall@1={hit1}/{total} "
      f"recall@{a.k}={hitk}/{total} ({dt / total:.2f}s/query)")
