"""Raw inference speed probe: prompt-eval and generation tok/s at several context sizes.

Usage: python bench/speed.py <ollama_host> <label> [model]
Writes bench/results/speed-<label>.json. Same model, seed, temperature and num_ctx on every platform.
"""
import json
import statistics
import sys
import time
from pathlib import Path

import fitz
import requests

MODEL = "qwen3:4b-instruct-2507-q4_K_M"
NUM_CTX = 8192
GEN_TOKENS = 200
TARGET_PROMPT = [500, 2000, 6000]  # approximate prompt sizes in tokens
REPS = 3

host, label = sys.argv[1].rstrip("/"), sys.argv[2]
if len(sys.argv) > 3:  # optional model override (8B/14B tiers of the hardware study)
    MODEL = sys.argv[3]
root = Path(__file__).resolve().parents[1]
doc = fitz.open(root / "datasheets" / "bme280.pdf")
text = "\n".join(doc[i].get_text() for i in range(len(doc)))


def call(prompt, num_predict, keep="5m"):
    t0 = time.perf_counter()
    r = requests.post(f"{host}/api/generate", timeout=900, json={
        "model": MODEL, "prompt": prompt, "stream": False, "keep_alive": keep, "raw": False,
        "options": {"temperature": 0, "seed": 42, "num_ctx": NUM_CTX, "num_predict": num_predict}})
    r.raise_for_status()
    d = r.json()
    d["wall_s"] = time.perf_counter() - t0
    return d


out = {"label": label, "host": host, "model": MODEL, "num_ctx": NUM_CTX, "runs": []}
requests.post(f"{host}/api/generate", json={"model": MODEL, "keep_alive": 0}, timeout=60)
time.sleep(2)
cold = call("Say OK.", 1)
out["cold_load_s"] = round(cold["load_duration"] / 1e9, 2)
print(f"cold load: {out['cold_load_s']} s", flush=True)

for target in TARGET_PROMPT:
    chunk = text[: target * 4]  # ~4 chars per token for this datasheet
    for rep in range(REPS):
        # Unique prefix per rep defeats the prompt cache, so prompt eval is measured each time.
        prompt = (f"[run {rep}-{time.time_ns()}]\nDatasheet excerpt:\n{chunk}\n\n"
                  "Write a long, detailed C driver for the BME280 based on this excerpt.")
        d = call(prompt, GEN_TOKENS)
        row = {
            "target": target, "rep": rep,
            "prompt_tokens": d["prompt_eval_count"],
            "prompt_tps": d["prompt_eval_count"] / (d["prompt_eval_duration"] / 1e9),
            "gen_tokens": d["eval_count"],
            "gen_tps": d["eval_count"] / (d["eval_duration"] / 1e9),
            "first_token_s": (d["load_duration"] + d["prompt_eval_duration"]) / 1e9,
            "wall_s": d["wall_s"],
        }
        out["runs"].append(row)
        print(f"ctx {row['prompt_tokens']:5d}  prompt {row['prompt_tps']:7.1f} tok/s  "
              f"gen {row['gen_tps']:5.1f} tok/s  first token {row['first_token_s']:5.2f} s", flush=True)

ps = requests.get(f"{host}/api/ps", timeout=10).json().get("models", [])
if ps:
    out["loaded"] = {"size": ps[0].get("size"), "size_vram": ps[0].get("size_vram")}
summary = {}
for target in TARGET_PROMPT:
    rs = [r for r in out["runs"] if r["target"] == target]
    summary[target] = {k: round(statistics.median(r[k] for r in rs), 2)
                       for k in ("prompt_tokens", "prompt_tps", "gen_tps", "first_token_s")}
out["median"] = summary
requests.post(f"{host}/api/generate", json={"model": MODEL, "keep_alive": 0}, timeout=60)
dest = root / "bench" / "results" / f"speed-{label}.json"
dest.write_text(json.dumps(out, indent=2))
print(json.dumps(summary, indent=2))
print("saved", dest)
