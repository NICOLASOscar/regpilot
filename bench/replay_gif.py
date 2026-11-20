"""Rejoue un trace.jsonl réel de RegPilot sous forme de GIF (aucun appel LLM).

Usage : python bench/replay_gif.py <run_dir> <sortie.gif> [titre]
Chaque ligne affichée provient d'un événement du trace ; les horodatages
sont ceux du run d'origine, la lecture est accélérée.
"""
import json
import sys
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

W, H, PAD, LH, FS = 960, 540, 18, 21, 15
BG, FG, DIM = (24, 26, 33), (220, 223, 228), (120, 126, 140)
COL = {"llm": (130, 170, 255), "tool": (200, 160, 255), "fail": (255, 120, 110),
       "ok": (120, 220, 140), "title": (255, 210, 120)}


def font():
    for p in ("/usr/share/fonts/truetype/dejavu/DejaVuSansMono.ttf",
              "/usr/share/fonts/truetype/liberation/LiberationMono-Regular.ttf"):
        if Path(p).exists():
            return ImageFont.truetype(p, FS)
    return ImageFont.load_default()


def events(run_dir):
    lines = []
    for raw in open(Path(run_dir) / "trace.jsonl"):
        e = json.loads(raw)
        t = f"[{e.get('t', 0):6.1f}s]"
        k = e.get("kind")
        if k == "llm":
            what = ", ".join(e["tool_calls"]) if e["tool_calls"] else "écrit bme280.c"
            lines.append((f"{t} LLM  {e['gen_tokens']:>5} tok @ {e['gen_tps']:.0f} tok/s -> {what}", "llm"))
        elif k == "tool":
            q = json.dumps(e["args"], ensure_ascii=False)
            q = q if len(q) < 70 else q[:67] + "...\""
            lines.append((f"{t} OUTIL {e['name']} {q}", "tool"))
        elif k == "test":
            out = e["output"]
            n = out.count("[PASS]")
            res = [l for l in out.splitlines() if l.startswith("RESULT")]
            msg = res[0] if res else f"{n}/8 tests passés"
            lines.append((f"{t} gcc + tests, tentative {e['attempt']} : {msg}",
                           "ok" if e["ok"] else "fail"))
        elif k == "end":
            lines.append(("", "dim"))
            lines.append((f"FIN  {e['tests']} - {e['attempts']} tentatives, "
                           f"{e['seconds']:.0f} s, {e['tokens_gen']} tokens générés", "ok"))
    return lines


def render(shown, title, f):
    im = Image.new("RGB", (W, H), BG)
    d = ImageDraw.Draw(im)
    d.text((PAD, PAD), title, font=f, fill=COL["title"])
    d.line((PAD, PAD + LH + 4, W - PAD, PAD + LH + 4), fill=DIM)
    rows = (H - 2 * PAD - LH - 10) // LH
    for i, (txt, c) in enumerate(shown[-rows:]):
        d.text((PAD, PAD + LH + 12 + i * LH), txt, font=f, fill=COL.get(c, DIM if c == "dim" else FG))
    return im


def main():
    run_dir, out = sys.argv[1], sys.argv[2]
    title = sys.argv[3] if len(sys.argv) > 3 else "RegPilot"
    f = font()
    lines = events(run_dir)
    frames, durs = [render([], title, f)], [800]
    for i in range(1, len(lines) + 1):
        frames.append(render(lines[:i], title, f))
        durs.append(450 if lines[i - 1][1] in ("llm", "tool", "dim") else 1100)
    durs[-1] = 5000
    frames[0].save(out, save_all=True, append_images=frames[1:], duration=durs,
                   loop=0, optimize=True)
    print(out, len(frames), "images")


if __name__ == "__main__":
    main()
