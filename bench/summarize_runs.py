"""Summarise the full agent runs of a rented-GPU campaign into a LaTeX fragment.

Usage: python bench/summarize_runs.py [runs.jsonl] [out.tex]
Defaults: private/pod5080_runs.jsonl -> docs/data/full_runs.tex (table) + docs/data/full_runs_macros.tex (macros)

One JSON line per run (model, component, rep, success, tests, attempts, wall_s, ...).
The fragment holds the results table plus a few macros used by docs/hardware-study.tex
(\\runsdone, \\runsexpected, \\runssucc, \\runscompiled, \\ifrunspartial). It only reports what is in the file and
never extrapolates: a campaign with fewer than EXPECTED runs is flagged as partial.
Rerun after the campaign ends, then recompile the report (two passes).
"""
import json
import re
import statistics
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC = Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT / "private" / "pod5080_runs.jsonl"
OUT = Path(sys.argv[2]) if len(sys.argv) > 2 else ROOT / "docs" / "data" / "full_runs.tex"

MODELS = [  # (ollama tag, label)
    ("qwen3:4b-instruct-2507-q4_K_M", "Qwen3 4B"),
    ("qwen3:8b", "Qwen3 8B"),
    ("qwen3:14b", "Qwen3 14B"),
]
COMPONENTS = [("bme280", "BME280"), ("sx1272", "SX1272")]
REPS = 3
EXPECTED = len(MODELS) * len(COMPONENTS) * REPS

RESULT = re.compile(r"RESULT (\d+)/(\d+) tests passed(?: \((\d+)/(\d+) checks\))?")


def load(path):
    runs = []
    for line in path.read_text().splitlines():
        line = line.strip()
        if line:
            runs.append(json.loads(line))
    return runs


def parse_tests(r):
    """Return (passed, total, checks_passed, checks_total) or None if it did not compile/run."""
    m = RESULT.search(r.get("tests") or "")
    if not m:
        return None
    return tuple(int(x) if x else None for x in m.groups())


def compiles(r):
    """True if the code compiled: tests ran (RESULT) or crashed at runtime (e.g. AddressSanitizer)."""
    t = (r.get("tests") or "").strip()
    return bool(t) and not t.startswith("COMPILATION FAILED")


def med(xs):
    return statistics.median(xs) if xs else None


def fmt_range(xs):
    if not xs:
        return "--"
    m = med(xs)
    mtxt = f"{m:g}".replace(".", "{,}")
    return f"{mtxt} ({min(xs)}--{max(xs)})" if min(xs) != max(xs) else mtxt


def summarise(runs):
    rows = []
    for ckey, clabel in COMPONENTS:
        for mkey, mlabel in MODELS:
            rs = [r for r in runs if r["component"] == ckey and r["model"] == mkey]
            n = len(rs)
            ok = sum(1 for r in rs if r.get("success"))
            parsed = [parse_tests(r) for r in rs]
            compiled = [r for r in rs if compiles(r)]
            best = max([p for p in parsed if p], key=lambda p: (p[0], p[2] or 0), default=None)
            wall = [r.get("wall_s", r.get("seconds")) for r in rs]
            att = [r["attempts"] for r in rs if "attempts" in r]
            tps = [r["tokens_gen"] / r["llm_seconds"] for r in rs
                   if r.get("tokens_gen") and r.get("llm_seconds")]
            rows.append(dict(ckey=ckey, clabel=clabel, mlabel=mlabel, n=n, ok=ok,
                             compiled=len(compiled), best=best, wall=med(wall),
                             att=att, tps=med(tps)))
    return rows


def tex(runs, rows):
    done = len(runs)
    succ = sum(1 for r in runs if r.get("success"))
    comp = sum(1 for r in runs if compiles(r))
    partial = done < EXPECTED
    lines = [
        "% Généré par bench/summarize_runs.py : ne pas éditer à la main.",
        f"\\newcommand{{\\runsdone}}{{{done}}}",
        f"\\newcommand{{\\runsexpected}}{{{EXPECTED}}}",
        f"\\newcommand{{\\runssucc}}{{{succ}}}",
        f"\\newcommand{{\\runscompiled}}{{{comp}}}",
        "\\newif\\ifrunspartial \\runspartial" + ("true" if partial else "false"),
    ]
    status = (f"\\textbf{{{done}/{EXPECTED}~runs}} terminés au moment de la génération de ce tableau"
              + (" : \\textbf{résultats partiels, non extrapolés}." if partial else "."))
    lines += [
        "\\begin{table}[h]\\centering\\footnotesize",
        "\\setlength{\\tabcolsep}{4pt}", "\\begin{tabular}{@{}llrrrlrrr@{}}",
        "\\toprule",
        "Composant & Modèle & Runs & Réussis & Compilent & Meilleur résultat & Durée méd. & Tentatives & tok/s \\\\",
        " & & & & & aux tests & (s) & méd. (min--max) & boucle \\\\",
        "\\midrule",
    ]
    prev = None
    for r in rows:
        if prev is not None and r["ckey"] != prev:
            lines.append("\\midrule")
        prev = r["ckey"]
        if r["best"]:
            p, t, cp, ct = r["best"]
            best = f"{p}/{t}" + (f" ({cp}/{ct})" if cp is not None else "")
        else:
            best = "--"
        lines.append(
            f"{r['clabel']} & {r['mlabel']} & {r['n']}/{REPS} & {r['ok']}/{r['n']} & "
            f"{r['compiled']}/{r['n']} & {best} & "
            f"{('--' if r['wall'] is None else format(r['wall'], '.0f'))} & "
            f"{fmt_range(r['att'])} & "
            f"{('--' if r['tps'] is None else format(r['tps'], '.0f'))} \\\\"
        )
    lines += [
        "\\bottomrule",
        "\\end{tabular}",
        "\\caption{Runs complets de l'agent sur la RTX~5080 louée (" + status + " "
        "« Réussis » = le code compile et passe 100\\,\\% des tests~; « Compilent » = le code compile (les tests "
        "s'exécutent ou plantent à l'exécution)~; « Meilleur résultat » = tests (vérifications) du meilleur run qui compile~; "
        "« tok/s boucle » = tokens générés / temps LLM, médiane, soit un débit effectif qui inclut le traitement "
        "du prompt et le réseau. Données~: \\code{private/pod5080\\_runs.jsonl}, via "
        "\\code{bench/summarize\\_runs.py}.)}",
        "\\label{tab:full_runs}",
        "\\end{table}",
    ]
    return "\n".join(lines) + "\n"


def main():
    runs = load(SRC)
    rows = summarise(runs)
    OUT.parent.mkdir(parents=True, exist_ok=True)
    text = tex(runs, rows)
    head, table = text.split("\\begin{table}", 1)
    OUT.write_text("\\begin{table}" + table)  # the table, \\input in the body
    OUT.with_name(OUT.stem + "_macros.tex").write_text(head)  # macros, \\input in the preamble
    done = len(runs)
    print(f"{done}/{EXPECTED} runs -> {OUT}" + ("  (PARTIAL)" if done < EXPECTED else ""))
    for r in rows:
        print(f"  {r['clabel']:7s} {r['mlabel']:10s} n={r['n']} ok={r['ok']} compiled={r['compiled']} "
              f"best={r['best']} wall={r['wall']} att={r['att']} tps={r['tps']}")


if __name__ == "__main__":
    main()
