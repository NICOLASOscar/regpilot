"""Smoke test: one tool-calling request against the configured Ollama host.

Usage: python bench/hello_ollama.py [--host URL] [--model NAME] [--think]
Prints whether the model emitted a tool call, plus raw speed numbers.
"""
import argparse
import json
import urllib.request

p = argparse.ArgumentParser()
p.add_argument("--host", default="http://localhost:11434")
p.add_argument("--model", default="qwen3:4b")
p.add_argument("--think", action="store_true")
p.add_argument("--num-ctx", type=int, default=8192)
a = p.parse_args()

body = {
    "model": a.model,
    "stream": False,
    "think": a.think,
    "options": {"temperature": 0, "seed": 42, "num_ctx": a.num_ctx, "num_predict": 400},
    "messages": [{
        "role": "user",
        "content": "SX1272: Fstep = 32 MHz / 2^19. Which 24-bit hex value of RegFrf gives "
                   "868 MHz? Use the calc tool.",
    }],
    "tools": [{
        "type": "function",
        "function": {
            "name": "calc",
            "description": "Evaluate a Python arithmetic expression",
            "parameters": {"type": "object", "properties": {"expr": {"type": "string"}},
                           "required": ["expr"]},
        },
    }],
}
req = urllib.request.Request(f"{a.host}/api/chat", json.dumps(body).encode())
r = json.load(urllib.request.urlopen(req, timeout=600))
m = r["message"]
ns = 1e9
print(f"model={a.model} think={a.think} done_reason={r.get('done_reason')}")
print("tool_calls:", m.get("tool_calls"))
print("thinking:", (m.get("thinking") or "")[:300].replace("\n", " "))
print("content:", m["content"][:300].replace("\n", " "))
print(f"prompt {r['prompt_eval_count']} tok @ {r['prompt_eval_count'] / r['prompt_eval_duration'] * ns:.1f} t/s"
      f" | gen {r['eval_count']} tok @ {r['eval_count'] / r['eval_duration'] * ns:.1f} t/s"
      f" | total {r['total_duration'] / ns:.1f}s | load {r['load_duration'] / ns:.1f}s")
