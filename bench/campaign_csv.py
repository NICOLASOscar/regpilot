"""Per-run CSV of a sampled RTX 5080 campaign, from the runs journal (one JSON line per run).

Usage: python bench/campaign_csv.py <runs.jsonl> <out.csv> [stall_limit]

tests_passed / final_state come from the result the run delivered (`tests` field):
RESULT -> result, COMPILATION FAILED -> compile_fail, [CRASH]/[HANG] -> crash, empty -> no_attempt.
best_tests = best attempt of the run (empty when the agent did not record it, before Lot A).
stall_abort = the run hit the stall limit (2 before Lot A, 3 at T>0 from Lot A on).
"""
import csv, json, re, sys

src, out = sys.argv[1], sys.argv[2]
limit = int(sys.argv[3]) if len(sys.argv) > 3 else 2
TOTAL = {"bme280": 8, "sx1272": 14}


def passed(s):
    m = re.match(r"RESULT (\d+)/", s or "")
    return int(m.group(1)) if m else 0


rows = []
for line in open(src):
    r = json.loads(line)
    t = r.get("tests") or ""
    state = ("result" if t.startswith("RESULT") else "compile_fail" if t.startswith("COMPILATION FAILED")
             else "crash" if t.startswith(("[CRASH]", "[HANG]")) else "no_attempt")
    try:
        res = json.load(open(r["run_dir"] + "/result.json"))
    except (OSError, ValueError):
        res = {}
    bt = res.get("best_tests")
    rows.append({
        "model": r["model"], "component": r["component"], "seed": r["seed"],
        "temperature": r["temperature"], "tests_passed": passed(t),
        "tests_total": TOTAL[r["component"]], "final_state": state,
        "best_tests_passed": "" if bt is None else passed(bt),
        "stall_abort": int(res.get("tool_calls", {}).get("stalls", 0) >= limit),
        "attempts": r.get("attempts"), "seconds": r.get("seconds"), "tokens_gen": r.get("tokens_gen"),
        "success": int(bool(r.get("success"))),
    })
rows.sort(key=lambda x: (x["model"], x["component"], x["seed"]))
with open(out, "w", newline="") as f:
    w = csv.DictWriter(f, fieldnames=list(rows[0]), lineterminator="\n")
    w.writeheader()
    w.writerows(rows)
print(f"{len(rows)} runs -> {out}")
