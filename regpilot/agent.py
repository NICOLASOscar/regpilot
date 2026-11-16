"""The RegPilot agent loop: datasheet -> C driver -> compile -> hand-written tests -> fix.

Design choices for small local models (4B-class, 8k context):
- Retrieval is done through tool calls (search_datasheet, read_page).
- Code is NOT passed as a JSON tool argument (escaping 150 lines of C in JSON is where
  small models break). The model answers with one fenced ```c block; the harness saves it,
  compiles it and runs the hand-written tests, and feeds the result back.
- Context is kept under num_ctx by eliding stale tool results and old code versions.
Every step is logged to workspace/<run>/trace.jsonl (timings and token counts from Ollama).
"""
from __future__ import annotations

import difflib
import json
import re
import subprocess
import time
from dataclasses import dataclass, field
from pathlib import Path

import httpx
import ollama

from .config import ROOT, Config
from .retrieve import read_page, search

CODE_BLOCK = re.compile(r"```(?:c|C)?\s*\n(.*?)```", re.S)


def _main_block(text: str):
    """The driver block, not a snippet quoted in the model's explanation.

    Models often explain the error first (quoting the faulty line or the gcc message
    in its own fenced block) and then send the full file: take the block that defines
    the most functions, longest on ties.
    """
    blocks = list(CODE_BLOCK.finditer(text))
    if not blocks:
        return None
    defs = lambda m: len(re.findall(r"^[A-Za-z_][\w \t\*]*\([^;{]*\)\s*\{", m.group(1), re.M))
    return max(blocks, key=lambda m: (defs(m), len(m.group(1))))
MAX_TOOL_CHARS = 3000
MAX_FEEDBACK_CHARS = 2500
RESEARCH_BUDGET = 6   # tool calls allowed before the first attempt
FIX_BUDGET = 2        # extra tool calls allowed between two attempts
KEEP_TOOL_RESULTS = 4
# Reply to a repeated tool call whose result is still in the history. Once that result
# was elided the call is executed again: sx1272-20261110-230225 asked 8 times for the
# page holding the Frf formula, which had been elided, and was told "its result is
# above" each time, so attempts 3-8 were written without it. These replies do not take
# a KEEP_TOOL_RESULTS slot (they used to push the real excerpts out of the history).
DUP_CALL_MSG = "You already made this exact call; its result is above. Use it."
NUM_PREDICT = 3500
# Context budget. The sx1272 task message alone is ~6.9k of the 8192 tokens; once a
# driver and its feedback were added, Ollama silently dropped the OLDEST messages (the
# task: header, checklist) -- turn-2 prompts shrank from 6852 to 5098 tokens -- and
# finally refused the request (400 "exceeds the available context size"). The harness
# now trims the history itself, keeping the task (compacted if needed) and the latest
# code/feedback. Ratio measured on that first prompt (dense C: 18.2k chars, 6852 tok).
CHARS_PER_TOKEN = 2.6
GEN_RESERVE_TOKENS = 2000    # room for the answer: a full driver is ~1800 tokens
# Both figures are only starting points (_prompt_budget). On bme280 the server counted 2.35
# chars per token and the 4B model's commented drivers ran 2600-3000 tokens, so prompt +
# answer exceeded num_ctx at nearly every fix turn of ~40 runs (mac
# bme280-20261114-213120: 6837+3500, 6853+2720, 6596+3500 tokens for 8192). Ollama then
# shifts the window WHILE the model writes, dropping the oldest messages (the header): at
# those three turns the answer went wrong exactly where the window filled up -- a
# set_config with invented parameters ~1350 tokens in, bme280_read forgotten or replaced
# by an invented bme280_read_compensation -- even with the REFERENCE FORMULAS in view.
MIN_CHARS_PER_TOKEN = 2.0
ANSWER_GROWTH_TOKENS = 300   # a fixed driver is a little longer than the one it replaces
FOCUS_MARGIN_CHARS = 200     # message framing not counted when sizing a one-function turn
# LLM server watchdog (infrastructure, not model behaviour). The client used to wait
# forever: one run sat 75 min on its first turn with an empty trace while the Ollama host
# streamed ~0.1 tok/s (model partly offloaded, host swapping). Healthy hosts stream
# 10-25 tok/s; below MIN_STREAM_TPS after STREAM_GRACE_S the run stops with a diagnosis.
HTTP_READ_TIMEOUT_S = 600    # max silence between two bytes (covers prompt evaluation)
STREAM_GRACE_S = 180
MIN_STREAM_TPS = 1.0
# Degeneration guard. Legitimate drivers contain long runs of near-identical lines
# (dig_P1..dig_P9, #define tables), so digit-normalised similarity alone is not a loop.
# A loop is either an exact chunk repeated 4+ times in a row, or 24+ consecutive lines
# that differ only by digits, or one line where a digit-normalised chunk repeats 12+
# times (run 2 degenerated into dig_P131 * (1 + (dig_P132 * ...).
EXACT_LOOP = re.compile(r"(.{20,200}?)\1{3,}", re.S)
NORM_RUN = 24
INLINE_LOOP = re.compile(r"([^\n]{8,120}?)\1{11,}")  # same-line chunk x12, digits normalised


def _too_slow(chunks: int, streaming_s: float) -> str:
    """Diagnosis when the server streams far below any usable speed (one chunk ~ one token,
    thinking tokens included), else ''."""
    if streaming_s < STREAM_GRACE_S or chunks / streaming_s >= MIN_STREAM_TPS:
        return ""
    return (f"LLM SERVER TOO SLOW: {chunks} tokens in {streaming_s:.0f} s "
            f"({chunks / streaming_s:.2f} tok/s < {MIN_STREAM_TPS}); check the Ollama host "
            "(memory pressure, model offloaded to CPU)")


def _looping(text: str) -> bool:
    tail = text[-3000:]
    if EXACT_LOOP.search(tail):
        return True
    if INLINE_LOOP.search(re.sub(r"0[xX][0-9A-Fa-f]+|\d+", "#", tail)):
        return True
    lines = [re.sub(r"0[xX][0-9A-Fa-f]+|\d+", "#", l.strip()) for l in tail.splitlines() if l.strip()]
    # Same normalised line block (period 1-4 lines) repeating, e.g. counters
    # "dig_T24, dig_T25, ..." interleaved with "if (err) return err;".
    for period in range(1, 5):
        need = NORM_RUN * period if period > 1 else NORM_RUN
        run = 0
        for i in range(period, len(lines)):
            run = run + 1 if lines[i] == lines[i - period] else 0
            if run >= need:
                return True
    return False

TOOLS = [
    {"type": "function", "function": {
        "name": "search_datasheet",
        "description": "Search the component datasheet. Returns cited passages (page numbers). "
                       "Use exact register names or addresses when you know them.",
        "parameters": {"type": "object", "properties": {
            "query": {"type": "string", "description": "What to look for, e.g. 'ctrl_hum register 0xF2'"}},
            "required": ["query"]}}},
    {"type": "function", "function": {
        "name": "read_page",
        "description": "Read one full datasheet page (after a search pointed you to it).",
        "parameters": {"type": "object", "properties": {
            "page": {"type": "integer", "description": "1-based page number"}},
            "required": ["page"]}}},
]

SYSTEM = """You are RegPilot, an embedded firmware engineer. You write portable C11 drivers
strictly from the component datasheet, which you can only see through your tools.

Rules:
- Look things up before writing: register addresses, bit fields, byte order, formulas.
  Never guess a register address — search for it.
- All bus access goes through hal.h (hal_i2c_read / hal_i2c_write for I2C devices,
  hal_spi_read / hal_spi_write for SPI devices, plus hal_delay_ms). Use the bus type
  appropriate for the component as shown in its datasheet.
- Implement exactly the API in the provided header; include only the component header
  (e.g. "bme280.h", "sx1272.h", or similar), <stdint.h>, <stddef.h>, <string.h>.
- When you are ready, answer with the COMPLETE driver source file in ONE ```c block
  (no tool call in that message). The harness compiles it and runs hand-written tests,
  then sends you the results. Fix the code from the feedback and resend the full file.
- Comments: one short line citing the datasheet page. NEVER copy formulas or tables into
  comments; write the formulas directly as C code. Keep the file compact (about 200 lines)."""


def _keep_best(run_dir: Path, component: str, res, best) -> None:
    """End of run: record the best attempt (max score) in the result; when the run failed, the final
    <component>.c is the code of that attempt, not whatever was tested last (9 of 66 runs ended on
    a worse version than their best)."""
    if res.success or not best:
        if res.success:
            res.best_attempt, res.best_tests = res.attempts, res.tests
        return
    _, att, code, out = best
    res.best_attempt, res.best_tests = att, _result_line(out)
    if not re.search(rf'#\s*include\s*[<"]{component}\.h[>"]', code):
        code = f'#include "{component}.h"\n' + code
    (run_dir / f"{component}.c").write_text(_inject_helpers(code, component))


BUS = {"bme280": "I2C", "sx1272": "SPI"}  # bus wiring of each harness mock


@dataclass
class RunResult:
    component: str
    model: str
    success: bool
    attempts: int
    turns: int
    seconds: float
    tests: str
    run_dir: str
    tokens_prompt: int = 0
    tokens_gen: int = 0
    llm_seconds: float = 0.0
    tool_calls: dict = field(default_factory=dict)
    best_attempt: int = 0     # attempt with the best score (tests, checks); the final <c>.c when not success
    best_tests: str = ""      # its RESULT line


class Harness:
    """Compiles a candidate driver against the HAL mock and runs the hand-written tests."""

    def __init__(self, component: str, run_dir: Path):
        self.c = component
        self.run_dir = run_dir
        self.renames: dict[str, str] = {}   # names the last check() respelled

    def check(self, code: str, attempt: int) -> tuple[bool, str]:
        src = self.run_dir / f"{self.c}.c"
        # contract guard: the driver implements specs/<c>.h, so it must include it
        # (small models drop the include and then every type is "unknown")
        inc_note = ""
        if not re.search(rf'#\s*include\s*[<"]{self.c}\.h[>"]', code):
            code = f'#include "{self.c}.h"\n' + code
            inc_note = (f'NOTE: your file did not #include "{self.c}.h"; the harness added it. '
                        "Always start the file with it.\n")
        wrong = _wrong_bus(code, self.c)
        if wrong:
            (self.run_dir / f"{self.c}.attempt{attempt}.c").write_text(code)
            return False, ("COMPILATION FAILED:\n" + inc_note + wrong)[:MAX_FEEDBACK_CHARS]
        code = _inject_helpers(code, self.c)
        src.write_text(code)
        (self.run_dir / f"{self.c}.attempt{attempt}.c").write_text(code)
        exe = self.run_dir / "test_bin"
        mocks = sorted(str(p) for p in (ROOT / "hal/mock").glob("*.c"))
        # stdout to a pipe is block-buffered and a sanitizer abort never flushes it:
        # a crash then hid every [PASS]/[FAIL] line printed before it.
        unbuf = self.run_dir / "_unbuffered_stdout.c"
        unbuf.write_text("#include <stdio.h>\n__attribute__((constructor)) static void "
                         "regpilot_unbuffered(void) { setvbuf(stdout, NULL, _IONBF, 0); }\n")
        cmd = ["gcc", "-std=c11", "-O1", "-g", "-Wall", "-Wextra",
               "-fsanitize=address,undefined", "-fno-sanitize=shift-base",
               f"-I{ROOT/'hal'}", f"-I{ROOT/'hal/mock'}", f"-I{ROOT/'specs'}",
               str(src), *mocks, str(ROOT / f"tests/{self.c}/test_{self.c}.c"), str(unbuf),
               "-o", str(exe)]
        cp = subprocess.run(cmd, capture_output=True, text=True)
        # misspelled header constants (REG_VERSION, ..._FRF_MSB) were 2 of the last 3
        # attempts of a run that had already compiled: respell the sure ones and retry
        self.renames = {}
        if cp.returncode != 0:
            undeclared = sorted(set(re.findall(r"[‘'](\w+)[’'] undeclared", cp.stderr)))
            hdr_text = (ROOT / f"specs/{self.c}.h").read_text()
            self.renames = _case_renames(undeclared, hdr_text)
            self.renames.update(_sure_renames([n for n in undeclared if n not in self.renames], hdr_text))
            if self.renames:
                code = _apply_renames(code, self.renames)
                src.write_text(code)
                (self.run_dir / f"{self.c}.attempt{attempt}.c").write_text(code)
                cp = subprocess.run(cmd, capture_output=True, text=True)
                inc_note += ("NOTE: these names do not exist; the harness replaced them with the "
                             "header constants: " + ", ".join(f"{a} -> {b}" for a, b in self.renames.items())
                             + ". Use the header names from now on.\n")
        if cp.returncode != 0:
            code, declared = _declare_ret(cp.stderr, code)
            if declared:
                src.write_text(code)
                (self.run_dir / f"{self.c}.attempt{attempt}.c").write_text(code)
                cp = subprocess.run(cmd, capture_output=True, text=True)
                inc_note += ("NOTE: 'ret' was used without a declaration in " + ", ".join(declared)
                             + "; the harness inserted `int ret;` at the top of the function. "
                             "Declare your variables yourself from now on.\n")
        if cp.returncode != 0:
            code, fixed = _drop_stray_parens(cp.stderr, code)
            if fixed:
                src.write_text(code)
                (self.run_dir / f"{self.c}.attempt{attempt}.c").write_text(code)
                cp = subprocess.run(cmd, capture_output=True, text=True)
                inc_note += ("NOTE: these statements closed one ')' too many; the harness deleted the "
                             "')' that closed nothing:\n" + "\n".join(fixed)
                             + "\nCheck this grouping against the datasheet formula and keep every "
                             "statement balanced from now on.\n")
        if cp.returncode != 0:
            code, widened = _widen_byte_calls(cp.stderr, code, self.c)
            if widened:
                src.write_text(code)
                (self.run_dir / f"{self.c}.attempt{attempt}.c").write_text(code)
                cp = subprocess.run(cmd, capture_output=True, text=True)
                inc_note += ("NOTE: rd()/wr() move exactly ONE byte and take no length; the harness "
                             "rewrote these multi-byte calls to the HAL block function:\n  "
                             + "\n  ".join(dict.fromkeys(widened))
                             + "\nCall the hal_* function directly for several bytes from now on.\n")
        if cp.returncode != 0:
            lines = cp.stderr.splitlines()
            missing = sorted(set(re.findall(r"undefined reference to [`'‘]([A-Za-z_]\w*)", cp.stderr)))
            # error lines + their source context; skip warning context (noise)
            errs, keep = [], False
            for l in lines:
                if "error:" in l:
                    keep = True; errs.append(l)
                elif "warning:" in l or "note:" in l or l.startswith("In function") or ": In function" in l:
                    keep = False
                elif l.startswith(" ") and keep:
                    errs.append(l)
            msg = "COMPILATION FAILED:\n" + inc_note
            if missing:
                msg += ("LINK ERROR: these functions declared in the header are NOT defined in your file: "
                        + ", ".join(missing) + ". You must implement every function of the header.\n")
            conflicts = sorted(set(re.findall(r"conflicting types for [‘'](\w+)[’']", cp.stderr)))
            protos = {**_header_protos(ROOT / "hal/hal.h"), **_header_protos(ROOT / f"specs/{self.c}.h")}
            fix = [protos[n] for n in conflicts if n in protos]
            if fix:
                msg += ("SIGNATURE MISMATCH: your definition differs from the header. "
                        "Use EXACTLY these return types and parameters:\n" + "\n".join(fix) + "\n")
            miscalled = sorted(set(re.findall(
                r"(?:too (?:few|many) arguments to function|passing argument \d+ of) [‘'](\w+)[’']",
                cp.stderr)))
            calls = [protos[n] for n in miscalled if n in protos]
            if calls:
                msg += ("CALL MISMATCH: you call these functions with wrong arguments. "
                        "Their exact prototypes are:\n" + "\n".join(calls) + "\n")
            hints = "\n".join(h for h in (_stall_hints(cp.stderr, self.c), _paren_hints(cp.stderr, code)) if h)
            if hints:
                msg += "HINTS:\n" + hints + "\n"
            return False, (msg + "\n".join(errs))[:MAX_FEEDBACK_CHARS]
        try:
            rp = subprocess.run([str(exe)], capture_output=True, text=True, timeout=10)
        except subprocess.TimeoutExpired as e:
            partial = e.stdout.decode(errors="replace") if isinstance(e.stdout, bytes) else (e.stdout or "")
            return False, (_timeout_report(partial, code, self.c) + inc_note)[:MAX_FEEDBACK_CHARS]
        out = (rp.stdout + rp.stderr).strip()
        sanitizer = "runtime error" in out or "AddressSanitizer" in out
        ok = rp.returncode == 0 and not sanitizer
        out = _crash_report(out, self.c, code)
        warn = [l for l in cp.stderr.splitlines() if "warning" in l][:5]
        if warn:
            out += "\nCOMPILER WARNINGS:\n" + "\n".join(warn)
        if not ok:   # static check, before any hint of the run: the write order of set_config
            order = _write_order_hints(code, self.c)
            inc_note = (order + "\n" if order else "") + inc_note
        if not ok:   # a wrapped product gives wrong register values with no compiler warning
            inc_note = _overflow_hints(code, (ROOT / f"specs/{self.c}.h").read_text(), 4, out) + inc_note
        if inc_note:   # kept within the budget: long test output must not cut the notes
            out = _clip(out, MAX_FEEDBACK_CHARS - len(inc_note) - 1) + "\n" + inc_note
        return ok, _clip(out, MAX_FEEDBACK_CHARS)


_DECL32 = re.compile(r"\b(?:u?int32_t|unsigned\s+int|unsigned|int)\s+\**\s*([A-Za-z_][\w]*(?:\s*,\s*[A-Za-z_]\w*)*)\s*[,;=)\[]")
_BIG_CONST = r"(?:\(\s*1[uU]?\s*<<\s*\d+\s*\)|1[uU]?\s*<<\s*\d+|0[xX][0-9a-fA-F]+[uU]?|\d+[uU]?)(?![\w.])"
_MUL32 = re.compile(rf"([A-Za-z_][\w.>\-]*)\s*\*\s*({_BIG_CONST})|(?<![\w)])({_BIG_CONST})\s*\*\s*([A-Za-z_][\w.>\-]*)")
_MUL_VAR = re.compile(r"\b([A-Za-z_][\w.>\-]*)\s*\*\s*([A-Za-z_][\w.>\-]*)\b")
_WIDE = re.compile(r"u?int64_t|long\s+long|\d[uU]?[lL]{2}\b|double|float")


def _const_value(text: str) -> int:
    t = re.sub(r"[\s()uU]", "", text)
    try:
        if "<<" in t:
            a, b = t.split("<<")
            return int(a) << int(b)
        return int(t, 16) if t[:2] in ("0x", "0X") else int(t, 10)
    except ValueError:
        return 0


def _is_binop(line: str, j: int) -> bool:
    """True if index j of `line` is a binary operator (not unary, not ->, ==, &&, <=, ++...)."""
    c = line[j]
    if c not in "+-*/%<>&|^":
        return False
    nxt = line[j + 1] if j + 1 < len(line) else ""
    if (c in "<>=!&|" and nxt == "=") or (c in "+-&|" and nxt == c):
        return False
    if c == ">" and j > 0 and line[j - 1] == "-":
        return False
    prv = line[:j].rstrip()[-1:]
    return bool(prv and (prv.isalnum() or prv in ")]}"))


def _binop_at_or_after(line: str, col: int) -> int | None:
    """Index of the binary operator a UBSan column points at, or the first one after it.
    UBSan reports the operator of the overflowing operation (bme280-20261115-045014
    attempt 8: .c:35:35 -> the '-' of `... << 14) - ...`, .c:36:52 -> the '*' of
    `(v >> 15) * (v >> 15)`)."""
    if not line:   # a blank line has no operator (and no index 0 to test)
        return None
    start = max(0, min(col - 1, len(line) - 1))
    if _is_binop(line, start):
        return start
    depth = 0
    for j in range(start, len(line)):
        c = line[j]
        if c in "([":
            depth += 1
        elif c in ")]":
            depth -= 1
        elif depth == 0 and _is_binop(line, j):
            return j
    return None


def _operand_start(line: str, op: int) -> int | None:
    """Start index of the left operand of the operator at index `op`: scan backwards over a
    paren-balanced operand (`dev->x.y`, `(a + b)`, `arr[i]` included)."""
    i = op - 1
    while i >= 0 and line[i] in " \t":
        i -= 1
    depth = 0
    while i >= 0:
        c = line[i]
        if c in ")]":
            depth += 1
        elif c in "([":
            if depth == 0:
                break
            depth -= 1
        elif depth == 0:
            if c.isalnum() or c in "_.":
                pass
            elif c == ">" and i > 0 and line[i - 1] == "-":
                i -= 1          # the -> of a member access
            else:
                break
        i -= 1
    return i + 1


def _widen_line(line: str, col: int) -> str | None:
    """The line with `(int64_t)` inserted before the left operand of the overflowing
    operation, so the usual arithmetic conversions evaluate the whole operation in 64
    bits. None when no operator/operand can be located safely."""
    op = _binop_at_or_after(line, col)
    if op is None:
        return None
    s = _operand_start(line, op)
    if s is None or not 0 <= s < op:
        return None
    return line[:s] + "(int64_t)" + line[s:]


def _clip_stmt(s: str, cap: int = 220) -> str:
    s = re.sub(r"\s+", " ", s).strip()
    return s if len(s) <= cap else s[:cap - 3] + "..."


def _overflow_hints(code: str, header: str = "", limit: int = 2, test_output: str = "") -> str:
    """Flag 32-bit operations that silently wrap: UBSan-confirmed ones (it names the exact
    line, column and overflowing values) and, statically, `x * K` (K >= 2^16) and `x * y`
    where one operand is a 32-bit variable. UBSan reports only the operations that actually
    overflow at runtime, on the lines the tests reach; small models then re-read the
    (correct) formula forever instead of widening the type.

    Every hit quotes the driver's own statement with the exact rewritten line -- an
    `(int64_t)` cast inserted before the left operand of the flagged operation -- and is
    marked WRONG_MARK, so _fit_feedback drops it last, not first:
    bme280-20261115-045014 (mac, qwen3:4b, 6/8, focus_turns=7) received the prose-only hint
    from attempt 2 to 8 ("cast one operand to int64_t") and still resent the 32-bit
    humidity formula (UBSan `491520000 - -1859125248` at line 35) unchanged."""
    names = {n.strip() for decl in _DECL32.findall(re.sub(r"//[^\n]*|/\*.*?\*/", "", header + "\n" + code, flags=re.S))
             for n in decl.split(",")}
    lines = code.splitlines()
    hits = []
    seen = set()

    def add(no: int, text: str) -> None:
        if no not in seen and len(hits) < limit:
            seen.add(no)
            hits.append(f"- line {no}: {text}")

    def stmt_hit(raw: str, reason: str, col: int | None = None, m: re.Match | None = None) -> str:
        """The driver's own statement, WRONG_MARK-flagged, with the exact widened rewrite;
        falls back to the bare reason when no safe rewrite can be built."""
        if m is not None:
            pos = next((m.start(g) for g in (1, 4) if m.group(g) is not None), None)
            fixed = raw[:pos] + "(int64_t)" + raw[pos:] if pos is not None else None
        else:
            fixed = _widen_line(raw, col or 1)
        if fixed and fixed != raw:
            return f"`{_clip_stmt(raw)}` {WRONG_MARK} -> `{_clip_stmt(fixed)}` ({reason})"
        return reason

    # confirmed at runtime: UBSan names the exact line, column and expression
    for ln, col, expr in re.findall(r"\.c:(\d+):(\d+): runtime error: (?:signed|unsigned) integer overflow: ([^\n]+)",
                                    test_output):
        no = int(ln)
        expr = expr.split(" cannot be represented")[0].strip()
        # no _WIDE filter here: UBSan proves this operation ran in 32 bits, whatever casts
        # the line has (`(int32_t)(int64_t)a * b` narrows again before the product)
        if 0 < no <= len(lines):
            raw = re.sub(r"//.*", "", lines[no - 1])
            add(no, stmt_hit(raw, f"UBSan: `{expr}` is evaluated in 32-bit `int` and overflows at runtime",
                             col=int(col)))
    for no, line in enumerate(lines, 1):
        if len(hits) >= limit:
            break
        line = re.sub(r"//.*|/\*.*?\*/", "", line)
        if _WIDE.search(line):
            continue
        m = _MUL32.search(line)
        if m:
            var, k = (m.group(1), m.group(2)) if m.group(1) else (m.group(4), m.group(3))
            base = re.split(r"->|\.", var)[-1]
            if base in names and _const_value(k) >= 1 << 16:
                bits = 32 + (_const_value(k).bit_length() - 1)
                add(no, stmt_hit(line, f"`{m.group(0).strip()}`: {var} is a 32-bit integer, so this product is "
                                      f"computed in 32 bits and can need ~{bits} bits: it WRAPS silently "
                                      f"before any division, giving wrong values", m=m))
                continue
        for mv in _MUL_VAR.finditer(line):
            a, b = re.split(r"->|\.", mv.group(1))[-1], re.split(r"->|\.", mv.group(2))[-1]
            if a in names or b in names:
                add(no, stmt_hit(line, f"`{mv.group(0).strip()}`: variable * variable with a 32-bit operand "
                                      f"-- the product is computed in 32 bits and can WRAP silently", m=mv))
                break
    if not hits:
        return ""
    return ("INTEGER OVERFLOW (your formula may be right; the arithmetic type is too small):\n" + "\n".join(hits)
            + "\nCast ONE operand of each flagged operation to int64_t/uint64_t (the -> lines above do exactly "
              "that), then convert the final result back to the variable's type.\n")


def _header_protos(header: Path) -> dict[str, str]:
    """Function name -> exact prototype (one line) declared in a spec header."""
    if not header.exists():
        return {}
    txt = re.sub(r"/\*.*?\*/", "", header.read_text(), flags=re.S)
    txt = re.sub(r"//[^\n]*", "", txt)
    out = {}
    for m in re.finditer(r"^[A-Za-z_][\w \t\*]*?\b(\w+)\s*\([^;{]*\)\s*;", txt, flags=re.M):
        if m.group(0).lstrip().startswith(("typedef", "#", "return")):
            continue
        out[m.group(1)] = re.sub(r"\s+", " ", m.group(0)).strip()
    return out


def _code_sig(code: str) -> str:
    """Code with comments and whitespace removed: equal sigs = same submission."""
    code = re.sub(r"/\*.*?\*/", "", code, flags=re.S)
    code = re.sub(r"//[^\n]*", "", code)
    return re.sub(r"\s+", "", code)


def _submission_sig(code: str) -> str:
    """_code_sig that ignores the order of functions and top-level lines: a single function
    re-assembled by _restore_missing (the rest appended at the end) is the same submission
    as the file it came from."""
    defs = _func_defs(code)
    rest = code
    for body in defs.values():
        rest = rest.replace(body, "\n", 1)
    parts = [_code_sig(b) for b in defs.values()] + [_code_sig(ln) for ln in rest.splitlines()]
    return "\n".join(sorted(p for p in parts if p))


def _resends(sig: str, prev_sig: str) -> bool:
    """Nothing new: every function and top-level line of the submission (_submission_sig)
    is unchanged from the previous one (a one-function answer copied verbatim included)."""
    return bool(sig and prev_sig) and set(sig.split("\n")) <= set(prev_sig.split("\n"))


def _focus_request(test_output: str, contract: dict[str, str], component: str,
                   name: str = "") -> str:
    """Ask for ONE function instead of the whole file: `name` (short contract name), else
    the first one whose test fails. First used after a resend of identical code:
    bme280-20261113-152009 (mac): attempt 5 crashed, the harness rolled back to attempt 4,
    and the 4B model then copied attempt 4 verbatim twice (stall abort at attempt 5 of 8):
    re-emitting a 190-line file it was just shown is easier for it than editing it.
    _restore_missing keeps the other functions, so a one-function answer is a full attempt."""
    names = [name] if name else _failing_names(test_output, contract)
    if not names:
        return ""
    n = names[0]
    fails = [f"  {msg.strip()}" for t, _, msg in _CHECK_FAIL.findall(test_output)
             if t[5:] == n or t[5:].startswith(n + "_")][:4]
    return (f"FOCUS: send ONLY the corrected definition of {component}_{n}() in one ```c block"
            + (" (with any new helper function it calls)" if name else "") +
            ", nothing else; the harness keeps your other functions unchanged. It must do: "
            f"{contract[n]}\n" + ("Its failing checks:\n" + "\n".join(fails) + "\n" if fails else ""))


def _byte_helpers(component: str) -> str:
    """Copy-paste single-byte register helpers: small models keep writing &CONST / &(x>>8)."""
    if BUS.get(component) == "SPI":
        return ("static int wr(uint8_t reg, uint8_t v) { return hal_spi_write(reg, &v, 1); }\n"
                "static int rd(uint8_t reg, uint8_t *v) { return hal_spi_read(reg, v, 1); }\n")
    return ("static int wr(uint8_t addr, uint8_t reg, uint8_t v) { return hal_i2c_write(addr, reg, &v, 1); }\n"
            "static int rd(uint8_t addr, uint8_t reg, uint8_t *v) { return hal_i2c_read(addr, reg, v, 1); }\n")


def _contract(header: str, component: str) -> dict[str, str]:
    """Function short name -> its doc comment in the header (the human-written behaviour
    contract). Small models skim the header; restating it per function, as a checklist and
    next to each failing test, is what makes them follow the required sequence."""
    out = {}
    pat = re.compile(r"/\*((?:(?!\*/).)*)\*/[ \t]*\n[ \t]*[\w \t\*]+?\b"
                     + re.escape(component) + r"_(\w+)\s*\(", re.S)
    for m in pat.finditer(header):
        doc = re.sub(r"\s*\n\s*\*\s?", " ", m.group(1)).strip(" *")
        out[m.group(2)] = re.sub(r"\s+", " ", doc)
    return out


def _checklist(contract: dict[str, str], component: str) -> str:
    return "".join(f"- {component}_{n}: {d}\n" for n, d in contract.items())


def _failing_contract(test_output: str, contract: dict[str, str], component: str, limit: int = 4) -> str:
    """Contract lines of the functions whose tests fail (test name starts with the function name)."""
    names = _failing_names(test_output, contract)
    if not names:
        return ""
    return ("REQUIRED BEHAVIOUR of the failing functions (from the header; implement every step, in order):\n"
            + "".join(f"- {component}_{n}: {contract[n]}\n" for n in names[:limit]))


def _failing_names(test_output: str, contract: dict[str, str]) -> list[str]:
    """Contract function names whose test failed, crashed or hung, in test order."""
    names = []
    for t in re.findall(r"\[(?:CRASH|HANG|FAIL)\] (\w+)", test_output):
        cands = [n for n in contract if t == n or t.startswith(n + "_")]
        if cands and (n := max(cands, key=len)) not in names:
            names.append(n)
    return names


_CHECK_FAIL = re.compile(r"^[ \t]*FAIL (test_\w+):(\d+): (.*)$", re.M)


def _fail_streaks(test_output: str, streaks: dict[str, int]) -> dict[str, int]:
    """Failed checks ('test_x:LINE') -> consecutive attempts they have failed, given the
    previous counts. A run that did not finish (compile error, hang, crash) has no RESULT
    line and leaves the counts unchanged."""
    if not re.search(r"^RESULT ", test_output, re.M):
        return streaks
    return {f"{t}:{ln}": streaks.get(f"{t}:{ln}", 0) + 1
            for t, ln, _ in _CHECK_FAIL.findall(test_output)}


def _persistent_fails(test_output: str, streaks: dict[str, int], contract: dict[str, str],
                      component: str, limit: int = 6) -> str:
    """Older feedback is elided from the history, so the model cannot see that the check it
    'fixed' fails again: it rewrites other code (or rereads the same page) while the same
    checks fail for attempts in a row. Name them, with the function under test."""
    lines = []
    for t, ln, msg in _CHECK_FAIL.findall(test_output):
        n = streaks.get(f"{t}:{ln}", 0)
        if n < 2:
            continue
        cands = [c for c in contract if t[5:] == c or t[5:].startswith(c + "_")]
        fn = f"{component}_{max(cands, key=len)}" if cands else t
        lines.append((n, f"- {fn}: {msg.strip()} (failed {n} attempts in a row)"))
    if not lines:
        return ""
    lines.sort(key=lambda x: -x[0])
    return ("STILL FAILING: these checks also failed in your previous attempt, so your last "
            "changes did not fix them. Change the code of the named function for EACH of them "
            "(what it writes, stores in the struct, or returns):\n"
            + "\n".join(line for _, line in lines[:limit]) + "\n")


_TEST_STATUS = re.compile(r"^\[(PASS|FAIL)\] (\w+)", re.M)


def _tested_fn(test: str, contract: dict[str, str], component: str) -> str | None:
    """'read_rssi_snr' -> 'sx1272_read_rssi' (longest contract name the test starts with)."""
    cands = [c for c in contract if test == c or test.startswith(c + "_")]
    return f"{component}_{max(cands, key=len)}" if cands else None


def _record_passes(test_output: str, code: str, attempt: int, contract: dict[str, str],
                   component: str, passed: dict[str, tuple[int, str, str]]) -> None:
    """Remember, per passing test, the attempt and the definition of the function it tests."""
    if not re.search(r"^RESULT ", test_output, re.M):
        return
    defs = _func_defs(code)
    for status, t in _TEST_STATUS.findall(test_output):
        fn = _tested_fn(t, contract, component)
        if status == "PASS" and fn in defs:
            passed[t] = (attempt, fn, defs[fn])


def _lost_pass_hints(test_output: str, code: str, passed: dict[str, tuple[int, str, str]],
                     limit: int = 2, max_lines: int = 40) -> str:
    """A test that passed earlier fails now and its function was rewritten since. Small
    models fix one failure and silently rewrite another, already working function at the
    same score (sx1272-20261112-141205: read_rssi passed at attempt 5, attempt 7 fixed
    tx_power but read the wrong register in read_rssi again; equal scores, so no rollback,
    and attempts 7-8 failed only that check). Show the model its own passing version."""
    defs = _func_defs(code)
    out, done = [], set()
    for status, t in _TEST_STATUS.findall(test_output):
        if status != "FAIL" or t not in passed:
            continue
        att, fn, old = passed[t]
        if fn in done or fn not in defs or _code_sig(defs[fn]) == _code_sig(old):
            continue
        if old.count("\n") >= max_lines:
            continue
        done.add(fn)
        out.append(f"- test {t} PASSED in your attempt {att}; since then you changed {fn}, and "
                   f"now it fails. Your attempt-{att} version of {fn}, which passed:\n"
                   f"```c\n{old.strip()}\n```")
    if not out:
        return ""
    return ("YOU BROKE A FUNCTION THAT WORKED: put back the version that passed, unchanged, "
            "in your complete driver:\n" + "\n".join(out[:limit]) + "\n")


def _contract_regs(doc: str, regs: dict[str, int]) -> list[str]:
    """Header register constants named by a contract line: 'RegIrqFlags' -> *_REG_IRQ_FLAGS
    by name, else by the address written right after it ('RegFoo (0x25)', 'RegFoo=0x00')."""
    by_name = {re.sub(r"^\w+?_REG_", "", n): n for n in regs}
    out = []
    for m in re.finditer(r"\bReg([A-Z]\w*?)(?=\W|$)(\s*(?:\(\s*|=(?!=)\s*|\s)0[xX]([0-9a-fA-F]{1,2})\b)?", doc):
        snake = re.sub(r"(?<=[a-z0-9])(?=[A-Z])", "_", m.group(1)).upper()
        name = by_name.get(snake)
        if not name and m.group(3):
            addr = int(m.group(3), 16)
            name = next((n for n, v in regs.items() if v == addr), None)
        if name and name not in out:
            out.append(name)
    return out


def _reg_short(name: str) -> str:
    """'SX1272_REG_PKT_RSSI_VALUE' -> 'PKT_RSSI_VALUE'."""
    return re.sub(r"^\w+?_REG_", "", name)


def _names_used(defs: dict[str, str], fn: str, seen: set | None = None) -> set[str]:
    """Upper-case identifiers (header constants) used by function `fn` or a helper it calls."""
    seen = set() if seen is None else seen
    seen.add(fn)
    body = defs.get(fn, "")
    names = set(re.findall(r"\b[A-Z][A-Z0-9_]*\b", body))
    for callee in set(re.findall(r"\b(\w+)\s*\(", body)) & set(defs) - seen:
        names |= _names_used(defs, callee, seen)
    return names


def _contract_reg_hints(test_output: str, code: str, header: str, contract: dict[str, str],
                        component: str, limit: int = 5) -> str:
    """A failing function that never touches a register its header doc names usually
    accesses a look-alike one instead (IRQ_FLAGS_MASK for IRQ_FLAGS, FIFO_ADDR_PTR for
    FIFO); the test then only says 'tx failed', and the model rereads the datasheet."""
    regs = {n: int(v, 16) for n, v in re.findall(
        r"^#define\s+(\w+?_REG_\w+)\s+0[xX]([0-9a-fA-F]+)\b", header, re.M)}
    defs = _func_defs(re.sub(r"//[^\n]*", "", code))
    lines = []
    for n in _failing_names(test_output, contract):
        fn = f"{component}_{n}"
        if fn not in defs:
            continue
        mine = set(re.findall(r"\b\w+?_REG_\w+\b", defs[fn])) & set(regs)
        have = _names_used(defs, fn)
        lits = {int(x, 16) for x in re.findall(
            r"\b(?:rd|wr|hal_\w+)\s*\(\s*0[xX]([0-9a-fA-F]+)\b", defs[fn])}

        def alike(r: str) -> list[str]:   # IRQ_FLAGS ~ IRQ_FLAGS_MASK, RSSI_VALUE ~ PKT_RSSI_VALUE
            s = _reg_short(r)
            return [u for u in mine if u != r and (u.startswith(r + "_") or r.startswith(u + "_")
                                                   or _reg_short(u).endswith("_" + s)
                                                   or s.endswith("_" + _reg_short(u)))]

        # reached only through a helper still counts as missing when the function itself
        # accesses a look-alike register (polls IRQ_FLAGS_MASK, then calls clear_irq)
        missing = [r for r in _contract_regs(contract[n], regs)
                   if r not in mine and regs[r] not in lits and (r not in have or alike(r))]
        if not missing:
            continue
        alike_used = sorted({u for r in missing for u in alike(r)} - set(missing))
        line = (f"- {fn}: its header doc names " + ", ".join(f"{r} (0x{regs[r]:02X})" for r in missing)
                + ", but your function body never uses " + ("it" if len(missing) == 1 else "them"))
        if alike_used:
            line += ("; it uses " + ", ".join(f"{u} (0x{regs[u]:02X})" for u in alike_used)
                     + (" instead, which is a DIFFERENT register" if len(alike_used) == 1
                        else " instead, which are DIFFERENT registers"))
        lines.append(line + ".")
    if not lines:
        return ""
    return ("REGISTERS NAMED IN THE HEADER CONTRACT THAT YOUR FUNCTION NEVER USES (a wrong "
            "register gives wrong values or a status bit that never appears):\n" + "\n".join(lines[:limit]) + "\n")


_CAMEL = re.compile(r"\b[A-Z][a-z0-9]+(?:[A-Z][a-z0-9]*)+\b")


def _tokens_match(said: list[str], defined: list[str]) -> int:
    """Exact-token count if every word of `said` matches the tail of `defined` (a word may be
    an abbreviation of the other, 'freq' ~ 'frequency'), else -1."""
    if len(said) < 2 or len(said) > len(defined):
        return -1
    exact = 0
    for a, b in zip(said, defined[-len(said):]):
        if a == b:
            exact += 1
        elif min(len(a), len(b)) < 3 or not (a.startswith(b) or b.startswith(a)):
            return -1
    return exact


def _fail_const_hints(test_output: str, code: str, header: str, contract: dict[str, str],
                      component: str, limit: int = 4) -> str:
    """A failing check that names a datasheet field ('LowFrequencyModeOn bit must be set',
    'RegRssiValue=120') whose header #define the tested function never uses: the model
    rereads the datasheet page and keeps its hand-written bit/threshold. Quote the header
    line (its comment often says when the bit applies)."""
    prefix = component.upper() + "_"
    lines_by = {n: ln.strip() for ln, n in re.findall(r"^(#define[ \t]+(\w+)[ \t]+\S[^\n]*)$", header, re.M)
                if n.startswith(prefix)}
    toks = {n: n[len(prefix):].lower().split("_") for n in lines_by}
    regs = {n: int(v, 16) for n, v in re.findall(
        r"^#define\s+(\w+?_REG_\w+)\s+0[xX]([0-9a-fA-F]+)\b", header, re.M)}
    defs = _func_defs(re.sub(r"//[^\n]*", "", code))
    out, done = [], set()
    for t, _, msg in _CHECK_FAIL.findall(test_output):
        cands = [c for c in contract if t[5:] == c or t[5:].startswith(c + "_")]
        if not cands:
            continue
        name = max(cands, key=len)
        fn = f"{component}_{name}"
        if fn not in defs:
            continue
        used = _names_used(defs, fn)
        covered = set(_contract_regs(contract[name], regs))   # reported by _contract_reg_hints
        for ident in _CAMEL.findall(msg):
            said = [w.lower() for w in re.findall(r"[A-Z][a-z0-9]*", ident)]
            scored = {n: _tokens_match(said, d) for n, d in toks.items()}
            best = max(scored.values(), default=-1)
            hits = [n for n, v in scored.items() if v == best >= 0]
            if len(hits) != 1:
                continue
            const = hits[0]
            if const in used or const in covered or (fn, const) in done:
                continue
            done.add((fn, const))
            out.append(f"- {fn}: the check '{msg.strip()[:100]}' is about {ident} = header line\n"
                       f"    {lines_by[const]}\n  but your function never uses {const}.")
    if not out:
        return ""
    return ("HEADER CONSTANTS NAMED BY FAILING CHECKS THAT YOUR FUNCTION NEVER USES (use the constant "
            "by name, and follow its comment: it says which bit it is and when it applies):\n"
            + "\n".join(out[:limit]) + "\n")


def _hal_for_bus(hal: str, bus: str) -> str:
    """Show the model only the HAL functions of its bus: with both visible, small models
    fall back to the I2C pattern even for SPI parts."""
    other = "i2c" if bus == "SPI" else "spi"
    out, skip = [], False
    for l in hal.splitlines():
        if re.match(r"/\*\s*" + other.upper(), l.strip()):
            skip = True; continue          # drop the other bus's comment block
        if skip and l.strip().startswith("/*"):
            continue
        skip = False
        if f"hal_{other}_" in l:
            continue
        out.append(l)
    return "\n".join(out) + "\n"


def _wrong_bus(code: str, component: str) -> str:
    """Feedback if the driver calls the other bus's HAL (empty string if fine)."""
    bus = BUS.get(component, "I2C")
    other = "i2c" if bus == "SPI" else "spi"
    body = re.sub(r"/\*.*?\*/", "", code, flags=re.S)
    body = re.sub(r"//[^\n]*", "", body)
    used = sorted(set(re.findall(rf"\bhal_{other}_\w+", body)))
    if not used:
        return ""
    if bus == "SPI":
        how = ("replace every hal_i2c_write(addr, reg, &v, 1) by wr(reg, v) and every "
               "hal_i2c_read(addr, reg, &v, 1) by rd(reg, &v); for bursts use "
               "hal_spi_write(reg, buf, n) / hal_spi_read(reg, buf, n). There is NO device address on SPI.")
    else:
        how = ("replace every hal_spi_* call by hal_i2c_write(addr, reg, buf, n) / "
               "hal_i2c_read(addr, reg, buf, n) using the address stored in the device struct.")
    return (f"WRONG BUS (not compiled): the {component.upper()} is wired on {bus}, but your file calls "
            f"{', '.join(used)}. Those functions do not reach the chip. {how}\n"
            "These helpers are already provided by the harness (just call them):\n"
            + _byte_helpers(component))


_HELPER_DEF = re.compile(r"\b(?:static\s+)?(?:inline\s+)?\w+\s+\*?\s*(wr|rd)\s*\([^;{)]*\)\s*\{")


def _inject_helpers(code: str, component: str) -> str:
    """Prepend wr()/rd() after the includes unless the model defined its own."""
    defined = set(_HELPER_DEF.findall(code))
    helpers = [l for l in _byte_helpers(component).splitlines()
               if not any(re.search(rf"\b{n}\s*\(", l.split("{")[0]) for n in defined)]
    if not helpers:
        return code
    block = "".join("__attribute__((unused)) " + l + "\n" for l in helpers)
    lines = code.splitlines(keepends=True)
    last_inc = max((i for i, l in enumerate(lines) if l.lstrip().startswith("#include")), default=-1)
    return "".join(lines[:last_inc + 1]) + block + "".join(lines[last_inc + 1:])


_FUNC_HEAD = re.compile(r"^[A-Za-z_][\w \t\*]*?\b(\w+)\s*\([^;{]*\)\s*\{", re.M)


def _func_defs(code: str) -> dict[str, str]:
    """Top-level function name -> its full definition text (brace-matched, skipping
    comments and string/char literals)."""
    out, pos = {}, 0
    while (m := _FUNC_HEAD.search(code, pos)):
        i, depth = m.end(), 1
        while i < len(code) and depth:
            two = code[i:i + 2]
            if two in ("//", "/*"):
                end = code.find("\n" if two == "//" else "*/", i + 2)
                i = len(code) if end < 0 else end + (2 if two == "/*" else 0)
            elif code[i] in "\"'":
                q, i = code[i], i + 1
                while i < len(code) and code[i] != q:
                    i += 2 if code[i] == "\\" else 1
                i += 1
            else:
                depth += {"{": 1, "}": -1}.get(code[i], 0)
                i += 1
        if m.group(1) not in ("if", "for", "while", "switch"):
            out.setdefault(m.group(1), code[m.start():i])
        pos = i
    return out


def _restore_missing(code: str, prev: str, api: list[str]) -> tuple[str, list[str]]:
    """Small models resend only the functions named in the last feedback and drop the
    rest of the file (link error, one attempt lost). Re-append the model's own previous
    definition of every dropped header function, plus the static helpers and #defines
    those definitions use that the new file lacks (the ones the new code itself uses go
    before it). Returns (code, restored API names)."""
    new, old = _func_defs(code), _func_defs(prev)
    dropped = [n for n in api if n not in new and n in old]
    if not dropped:
        return code, []
    macros = {m.group(1): m.group(0) for m in re.finditer(r"^[ \t]*#\s*define\s+(\w+).*$", prev, re.M)}
    have = (set(new) | set(re.findall(r"^[ \t]*#\s*define\s+(\w+)", code, re.M))
            | {"wr", "rd"})          # the harness injects its own byte helpers
    word = lambda t: set(re.findall(r"\b[A-Za-z_]\w*\b", t))
    known = lambda n: (n in old or n in macros) and n not in have

    def closure(seeds):
        got, todo = set(), list(seeds)
        while todo:                  # dependency closure over the previous file
            n = todo.pop()
            if n in got or not known(n):
                continue
            got.add(n)
            todo += word(old.get(n) or macros[n])
        return got

    def emit(names):
        return "\n\n".join([macros[n] for n in macros if n in names]
                            + [b for n, b in old.items() if n in names])

    # what the new code itself uses but lacks (a one-function answer calls the previous
    # file's static helpers and #defines) must come BEFORE it: after its last #include
    bare = re.sub(r"//[^\n]*", "", re.sub(r"/\*.*?\*/", "", code, flags=re.S))
    pre = closure(n for n in word(bare) if n not in api)
    post = closure(dropped) - pre
    if pre:
        incs = list(re.finditer(r"^[ \t]*#\s*include\b.*\n?", code, re.M))
        at = incs[-1].end() if incs else 0
        code = (code[:at] + "/* restored by the harness from your previous attempt */\n"
                + emit(pre) + "\n\n" + code[at:])
    return code.rstrip() + "\n\n/* restored by the harness from your previous attempt */\n" + emit(post) + "\n", dropped


_SIG_HEAD = re.compile(r"^([A-Za-z_][\w \t\*]*?)\b(\w+)\s*\(([^;{()]*)\)(\s*[{;])", re.M)


def _split_param(p: str) -> tuple[str, str, bool] | None:
    """'const uint8_t *data' -> (type text, name, is_pointer); None if unnamed/unparsable."""
    m = re.fullmatch(r"(.*?[\w\*])\s*\b([A-Za-z_]\w*)\s*((?:\[[^\]]*\]\s*)*)", p.strip(), re.S)
    if not m or not re.search(r"\w", m.group(1)):
        return None
    return m.group(1).strip(), m.group(2), "*" in m.group(1) or bool(m.group(3))


def _fix_signatures(code: str, protos: dict[str, str]) -> tuple[str, list[str]]:
    """Small models keep re-typing header functions (int vs uint8_t, a made-up status
    typedef, `static`): each costs a whole compile attempt on "conflicting types".
    When a definition has the header's parameter count and the same pointer/void shape,
    rewrite its head to the header prototype, keeping the model's parameter names.
    Real shape differences (missing parameter, value vs pointer) stay the model's job."""
    fixed = []

    def repl(m: re.Match) -> str:
        name, pre, args = m.group(2), m.group(1), m.group(3)
        proto = protos.get(name)
        if not proto or {"return", "else"} & set(pre.split()):
            return m.group(0)
        pm = re.fullmatch(r"(.*?)\b" + name + r"\s*\((.*)\)\s*;", proto)
        ret, hargs = pm.group(1).strip(), pm.group(2).strip()
        hp = [] if hargs in ("", "void") else [_split_param(a) for a in hargs.split(",")]
        mp = [] if args.strip() in ("", "void") else [_split_param(a) for a in args.split(",")]
        mret = re.sub(r"\b(static|inline|extern)\b", "", pre).strip()
        if (len(hp) != len(mp) or None in hp or None in mp or not mret
                or ("*" in ret) != ("*" in mret) or (ret == "void") != (mret == "void")
                or any(h[2] != p[2] for h, p in zip(hp, mp))):
            return m.group(0)
        head = f"{ret} {name}(" + (", ".join(
            f"{h[0]}{'' if h[0].endswith('*') else ' '}{p[1]}" for h, p in zip(hp, mp)) or "void") + ")"
        if _code_sig(head) == _code_sig(m.group(0)[:-len(m.group(4))]):
            return m.group(0)
        fixed.append(name)
        return head + m.group(4)

    code = _SIG_HEAD.sub(repl, code)
    return code, sorted(set(fixed))


def _stall_limit(cfg) -> int:
    """Warnings tolerated before a resent-code run is aborted. At temperature 0 the model is
    deterministic, so the 2nd resend is final; with sampling a new seed gives a new answer."""
    return 3 if cfg.temperature > 0 else 2


def _sampling_options(cfg, stalls: int = 0) -> dict:
    """Ollama options. temperature 0 = greedy (seed irrelevant); temperature > 0 uses
    Qwen3's recommended non-thinking sampling (top_p 0.8, top_k 20) so that the seed
    actually changes the trajectory in repeated-run success-rate campaigns."""
    # after a resent answer (stalls > 0) another seed: seed + stalls (temperature > 0 only)
    seed = cfg.seed + (stalls if cfg.temperature > 0 else 0)
    opts = {"temperature": cfg.temperature, "seed": seed, "num_ctx": cfg.num_ctx,
            "num_predict": NUM_PREDICT, "repeat_penalty": 1.05, "repeat_last_n": 128}
    if cfg.temperature > 0:
        opts.update(top_p=0.8, top_k=20)
    return opts


def _think_kw(model: str) -> dict:
    """Hybrid Qwen3 tags (qwen3:8b, qwen3:14b) reason in a hidden <think> block by default:
    measured on the RTX 3060, ~70% of the generated tokens went there, so drivers got cut at
    NUM_PREDICT with empty content. Turn it off; instruct/coder tags have no thinking mode."""
    m = model.lower()
    if m.startswith("qwen3:") and not any(t in m for t in ("instruct", "coder")):
        return {"think": False}
    return {}


def _store_hints(test_output: str, code: str, header: str, contract: dict[str, str],
                 component: str, limit: int = 3) -> str:
    """A failing check that names a field of the struct the function receives ('frequency
    not stored') while the function never assigns that field. sx1272-20261112-113541 failed
    it for 7 attempts: the model dropped the assignment, or wrote dev->freq_hz / dev->freq
    (compile error, rolled back) although the header calls the field `frequency`. Name the
    real field and the parameter of the header prototype that looks like it."""
    protos = _header_protos_text(header)
    defs = _func_defs(re.sub(r"//[^\n]*", "", code))
    lines = []
    for t, _, msg in _CHECK_FAIL.findall(test_output):
        cands = [c for c in contract if t[5:] == c or t[5:].startswith(c + "_")]
        if not cands:
            continue
        fn = f"{component}_{max(cands, key=len)}"
        params = [p for p in (_split_param(s) for s in protos.get(fn, "").split(",")) if p]
        dev = next((p for p in params if p[2] and not p[0].startswith("const")), None)
        if fn not in defs or not dev:
            continue
        typ, ptr = re.sub(r"\bstruct\b|\*", " ", dev[0]).split()[-1], dev[1]
        members = _struct_members(header, typ)
        body = defs[fn] + "".join(defs.get(c, "") for c in set(re.findall(r"\b(\w+)\s*\(", defs[fn])) - {fn})
        for f in dict.fromkeys(w for w in re.findall(r"\w+", msg) if w in members):
            if re.search(r"(?:->|\.)\s*" + f + r"\s*(?:\[[^\]]*\]\s*)?[-+|&^]?=(?!=)", body):
                continue
            src = next((p[1] for p in params if p is not dev
                        and p[1][:4].lower() == f[:4].lower()), None)
            line = (f"- {fn}: the test reads {ptr}->{f} after the call ({msg.strip()}), but your "
                    f"function never assigns it. The field is named exactly `{f}` in {typ} "
                    "(no other name compiles): ")
            line += f"add `{ptr}->{f} = {src};`." if src else f"assign `{ptr}->{f}`."
            if line not in lines:
                lines.append(line)
    if not lines:
        return ""
    return ("STRUCT FIELDS YOUR FUNCTION MUST STORE (the tests read them back):\n"
            + "\n".join(lines[:limit]) + "\n")


def _header_protos_text(header: str) -> dict[str, str]:
    """Function name -> its parameter list text, from the prototypes of a header text."""
    txt = re.sub(r"/\*.*?\*/", "", header, flags=re.S)
    return {m.group(1): re.sub(r"\s+", " ", m.group(2)).strip()
            for m in re.finditer(r"^[\w \t\*]+?\b(\w+)\s*\(([^()]*)\)\s*;", txt, re.M)}


def _struct_fields(header: str, type_name: str) -> list[tuple[str, str]]:
    """(type, name) of each field of `typedef struct {...} type_name;` (or `struct type_name {...}`)."""
    txt = re.sub(r"/\*.*?\*/", "", header, flags=re.S)
    txt = re.sub(r"//[^\n]*", "", txt)
    name = re.escape(type_name.split()[-1])
    m = (re.search(r"typedef\s+struct\s*\w*\s*\{([^{}]*)\}\s*" + name + r"\s*;", txt)
         or re.search(r"struct\s+" + name + r"\s*\{([^{}]*)\}", txt))
    if not m:
        return []
    fields = []
    for stmt in m.group(1).split(";"):   # `int16_t dig_H4, dig_H5;` declares BOTH names
        decls = re.sub(r"\[[^\]]*\]|:\s*\d+", "", stmt).split(",")
        base = ""
        for i, d in enumerate(decls):
            w = re.findall(r"\w+", d)
            if not i and len(w) > 1 and "*" not in d:   # by-value field type (nested struct)
                base = w[-2]
            if w and (i or len(w) > 1):
                fields.append((base, w[-1]))
    return fields


def _struct_members(header: str, type_name: str) -> list[str]:
    """Field names of `typedef struct {...} type_name;` (or `struct type_name {...}`) in a header."""
    return [n for _, n in _struct_fields(header, type_name)]


def _member_hints(test_output: str, component: str) -> list[str]:
    """Invented struct fields (dev->addr ...): list the fields the header really declares.
    bme280-20261113-030152 lost both last compiles here: pc1050ti attempt 8 wrote dev->dig_T1
    for dev->calib.dig_T1 (the field lives in a nested struct member), mac attempt 8 stored the
    set_config parameters in dev->osrs_t / dev->mode, which the header never declares. Both
    are now explained from the header: the nested path, or "it is a parameter, use it"."""
    bad: dict[str, set[str]] = {}
    for typ, member in re.findall(r"[‘']((?:struct )?\w+)[’'](?: \{aka [^}]*\})? has no member named "
                                  r"[‘'](\w+)[’']", test_output):
        bad.setdefault(typ, set()).add(member)
    header = ROOT / f"specs/{component}.h"
    text = header.read_text() if component and header.exists() else ""
    params = {_split_param(a)[1] for a in ",".join(_header_protos_text(text).values()).split(",")
              if _split_param(a)} if text else set()
    hints = []
    for typ, members in sorted(bad.items()):
        fields = _struct_fields(text, typ)
        real = [n for _, n in fields]
        h = f"{typ} has NO member {', '.join(sorted(members))}."
        if real:
            h += (f" Its ONLY members are: {', '.join(real)}. The header struct is fixed: never add a "
                  "field and never store a parameter in the struct; keep such a value in a local "
                  "variable or read it from the chip register when you need it.")
        nested: dict[str, list[str]] = {}
        for ftyp, fname in fields:
            inner = set(_struct_members(text, ftyp)) if ftyp else set()
            hit = sorted(members & inner)
            if hit:
                nested[fname] = hit
        for fname, hit in nested.items():
            ptr = next((m for m in re.findall(r"(\w+)\s*->\s*" + re.escape(hit[0]) + r"\b",
                                               test_output)), "dev")
            h += (f" {', '.join(hit)} are members of the nested struct `{fname}`: write "
                  f"`{ptr}->{fname}.{hit[0]}` (not `{ptr}->{hit[0]}`), the same for the others.")
        loose = sorted(m for m in members & params if not any(m in v for v in nested.values()))
        if loose:
            h += (f" {', '.join(loose)} are function PARAMETERS, not struct fields: do not store "
                  "them in the struct, use the parameter variables directly where you need them "
                  "(e.g. to build the register value you write).")
        if BUS.get(component) == "SPI":
            h += (" On SPI there is no device address: call wr(reg, v) / rd(reg, &v), "
                  "or hal_spi_write(reg, buf, n) / hal_spi_read(reg, buf, n).")
        hints.append(h)
    return hints


def _conflict_shape_hints(test_output: str, component: str) -> list[str]:
    """"conflicting types" the generic "copy the prototypes" line did not fix. bme280-20261113-
    020644 (pc1050ti attempts 6 and 8, mac 4 and 6) kept writing bme280_read(dev, int32_t *temp,
    int32_t *press, int32_t *humid) for the header's (dev, bme280_data_t *out): the model did
    not know how to return several values through ONE struct pointer. The mac run also re-typed
    bme280_calib_t itself. Both explained from the header: the struct's fields, or that the
    type already exists."""
    header = ROOT / f"specs/{component}.h"
    text = header.read_text() if component and header.exists() else ""
    if not text:
        return []
    protos = _header_protos_text(text)
    first = (_split_param(a.split(",")[0]) for a in protos.values())
    handles = {re.sub(r"\bstruct\b|\bconst\b|\*", " ", f[0]).split()[-1] for f in first if f and f[2]}
    hints = []
    for name, have in dict.fromkeys(re.findall(
            r"conflicting types for [‘'](\w+)[’'](?:; have [‘']([^’']*)[’'])?", test_output)):
        if name not in protos and re.search(r"\}\s*" + re.escape(name) + r"\s*;", text):
            hints.append(f"{name} is already defined in {component}.h, which your file includes: "
                         "delete your own typedef/struct of it and use the header's type as is.")
            continue
        for p in (_split_param(a) for a in protos.get(name, "").split(",")):
            if not p or not p[2]:
                continue
            typ = re.sub(r"\bstruct\b|\bconst\b|\*", " ", p[0]).split()[-1]
            members = _struct_members(text, typ)
            if not members or typ in handles or (have and typ in have):
                continue
            decl = re.sub(r"\s*\*\s*$", " *", p[0]) + p[1]
            hints.append(f"{name}() returns its results through ONE parameter `{decl}`, not "
                         "through separate pointers. Keep the header prototype and assign its "
                         "fields: " + " ".join(f"{p[1]}->{m} = ...;" for m in members))
    return hints


def _match_header_names(names: list[str], header: str) -> dict[str, tuple[str | None, list[str]]]:
    """Map invented constants (REG_MODEM_CONFIG_3) to the #define the header really has
    (SX1272_REG_MODEM_CONFIG3): small models keep guessing spellings, and gcc's "did you
    mean" points at their own wrong #defines. Compared without prefix and underscores.
    Returns {name: (sure match or None, candidates ranked by shared words)}."""
    defs = [d for d in re.findall(r"^\s*#\s*define\s+(\w+)\s", header, flags=re.M)
            if not d.endswith("_H")]
    if not defs:
        return {}
    prefix = re.match(r"([A-Za-z0-9]+_)", defs[0]).group(1) if "_" in defs[0] else ""
    prefix = prefix if all(d.startswith(prefix) for d in defs) else ""

    def norm(n: str) -> str:
        n = n.upper()
        return (n[len(prefix):] if prefix and n.startswith(prefix.upper()) else n).replace("_", "")

    def words(n: str) -> set[str]:
        n = n.upper()
        n = n[len(prefix):] if prefix and n.startswith(prefix.upper()) else n
        return {re.sub(r"\d+$", "", w) for w in n.split("_") if w} - {""}

    by_norm = {norm(d): d for d in defs}
    out: dict[str, tuple[str | None, list[str]]] = {}
    for n in names:
        if n in defs:
            continue
        hit = by_norm.get(norm(n)) or next(iter(
            by_norm[k] for k in difflib.get_close_matches(norm(n), by_norm, n=1, cutoff=0.85)), None)
        w = words(n)
        key = {x for x in w if len(x) > 2 and x != "REG"}
        # most shared words first (REG counts: a register name wants a register), then
        # fewest extra words: LONG_RANGE_MODE -> OP_MODE_LONG_RANGE_MODE, not MODE_SLEEP
        ranked = sorted((d for d in defs if key & words(d)),
                        key=lambda d: (-len(w & words(d)), len(words(d) - w)))
        out[n] = (hit, ranked[:4])
    return out


_ERROR_NAME = re.compile(r"(?:^|_)(?:E|ERR|ERROR)(?:_|$)")


def _return_codes(header: str) -> list[str]:
    """The header's status codes (X_OK = 0 and the negative X_E_* values), each with its
    header comment: "X_E_BUS (a HAL call failed)"."""
    out = []
    for name, val, note in re.findall(
            r"^\s*#\s*define\s+(\w+)\s+\(?\s*(-\s*\d+|0)\s*\)?[ \t]*(?:/\*\s*(.*?)\s*\*/)?[ \t]*$",
            header, flags=re.M):
        if val.startswith("-") or name.endswith("_OK"):
            out.append(f"{name} ({note})" if note else name)
    return out


def _header_names_for(names: list[str], header: str) -> list[str]:
    """Hint lines for undeclared constants; unsure matches only offered as candidates.
    An invented error code (X_E_TIMEOUT) gets the header's return codes, not the register
    names that merely share a word (IRQ_RX_TIMEOUT): those misled the model into keeping it."""
    out = []
    codes = _return_codes(header)
    for n, (hit, cands) in _match_header_names(names, header).items():
        if hit:
            out.append(f"  {n} -> {hit}")
        elif codes and _ERROR_NAME.search(n.upper()):
            out.append(f"  {n} -> not in the header, and you may not add error codes. The ONLY "
                       f"return codes are: {', '.join(codes)}. Return one of these.")
        elif cands:
            out.append(f"  {n} -> not in the header; closest names: {', '.join(cands)}")
    return out


def _sure_renames(names: list[str], header: str) -> dict[str, str]:
    """Undeclared macro-like names the harness may rename itself: only sure spelling matches
    that keep the kind (register vs bit/value), the words (RX_TIMEOUT never -> IRQ_RX_TIMEOUT)
    and the index (THRESH6 never -> THRESH5)."""
    out = {}
    for n, (hit, _) in _match_header_names(names, header).items():
        if not hit or not n.isupper():
            continue
        pre = hit.split("_")[0] + "_"
        a, b = n.upper().removeprefix(pre), hit.upper().removeprefix(pre)
        wa, wb = ([w for w in re.sub(r"\d+", "", x).split("_") if w] for x in (a, b))
        da, db = ("".join(re.findall(r"\d", x)) for x in (a, b))
        if (len(wa) == len(wb) and ("REG" in wa) == ("REG" in wb)
                and (da == db or (da == "1" and db == ""))):
            out[n] = hit
    return out


_STD_CAPS = re.compile(r"^(U?INT\d*_(MAX|MIN)|SIZE_MAX|NULL|EOF|CHAR_BIT|BIT\d*|HAL_\w+|__\w+)$")


def _unknown_consts(code: str, header: str) -> list[str]:
    """ALL_CAPS names with an underscore used by the code but defined neither by the header
    nor by the code itself (the model invented a register/bit name): caught before the
    compile so the attempt is not burnt. Comments and string literals are ignored."""
    body = re.sub(r"/\*.*?\*/", "", code, flags=re.S)
    body = re.sub(r"//[^\n]*", "", body)
    body = re.sub(r'"(?:\\.|[^"\\])*"', '""', body)
    known = set(re.findall(r"\b[A-Z][A-Z0-9]*(?:_[A-Z0-9]+)+\b", header))
    known |= set(re.findall(r"#\s*define\s+(\w+)", body))
    known |= set(re.findall(r"\b([A-Z]\w*)\s*(?:=|,|\})", body))     # enum members
    used = set(re.findall(r"\b[A-Z][A-Z0-9]*(?:_[A-Z0-9]+)+\b", body))
    return sorted(n for n in used - known if not _STD_CAPS.match(n) and not n.endswith("_H"))


_MEMBER_USE = re.compile(r"(?<=[\w)\]])(?:->|\.)\s*([A-Za-z_]\w*)")


def _struct_member_names(text: str) -> set[str]:
    """Field names of every struct in a header/code text (typedef or tagged form)."""
    txt = re.sub(r"/\*.*?\*/", "", text, flags=re.S)
    txt = re.sub(r"//[^\n]*", "", txt)
    names = set()
    for body in re.findall(r"(?:typedef\s+)?struct\s*\w*\s*\{([^{}]*)\}", txt):
        for stmt in body.split(";"):
            for i, d in enumerate(re.sub(r"\[[^\]]*\]|:\s*\d+", "", stmt).split(",")):
                w = re.findall(r"\w+", d)
                if w and (i or len(w) > 1):
                    names.add(w[-1])
    return names


def _unknown_members(code: str, header: str, hal: str) -> list[str]:
    """Member names used via `->` / `.` that no struct in the specs/hal headers (nor the
    driver code itself) declares AND that resemble a real member (a typo like dev->i2c6_addr).
    Caught before the compile so a typo does not burn an attempt:
    bme280-20261115-031331 attempt 8 died on `has no member named 'i2c6_addr'`."""
    body = re.sub(r"/\*.*?\*/", "", code, flags=re.S)
    body = re.sub(r"//[^\n]*", "", body)
    body = re.sub(r'"(?:\\.|[^"\\])*"', '""', body)
    known = (_struct_member_names(header) | _struct_member_names(hal)
             | _struct_member_names(body))
    known |= set(re.findall(r"#\s*define\s+(\w+)", body))
    known |= set(re.findall(r"\b([A-Z]\w*)\s*(?:=|,|\})", body))     # enum members
    used = set(_MEMBER_USE.findall(body))
    return sorted(n for n in used - known if not n.isupper()
                  and difflib.get_close_matches(n, sorted(known), n=1, cutoff=0.6))


def _sure_member_renames(names: list[str], known: set[str]) -> dict[str, str]:
    """Only exact normalized matches are renamed silently (i2cAddr -> i2c_addr); a digit
    typo (i2c6_addr) is reported to the model instead, like _sure_renames for constants."""
    by_norm: dict[str, str] = {}
    for k in sorted(known):
        by_norm.setdefault(k.lower().replace("_", ""), k)
    return {n: by_norm[norm] for n in names
            if (norm := n.lower().replace("_", "")) in by_norm
            and by_norm[norm] != n and not n.isupper()}


def _member_guard_lines(names: list[str], header: str, hal: str) -> list[str]:
    """Explain unknown members from the headers themselves: each unknown name with its
    closest real members, then every struct and the members it really declares."""
    known = sorted(_struct_member_names(header) | _struct_member_names(hal))
    lines = []
    for n in names:
        close = difflib.get_close_matches(n, known, n=3, cutoff=0.6)
        lines.append(f"  {n} -> not declared by any struct; closest: {', '.join(close) if close else '(none)'}")
    txt = re.sub(r"/\*.*?\*/", "", header, flags=re.S)
    types = {m.group(1) for m in re.finditer(r"\}\s*(\w+)\s*;", txt)}
    types |= {m.group(1) for m in re.finditer(r"\bstruct\s+(\w+)\s*\{", txt)}
    for t in sorted(types):
        mem = _struct_members(header, t)
        if mem:
            lines.append(f"  struct {t} declares only: {', '.join(mem)}")
    return lines


def _apply_renames(code: str, renames: dict[str, str]) -> str:
    if not renames:
        return code
    pat = re.compile(r"\b(" + "|".join(map(re.escape, renames)) + r")\b")
    return pat.sub(lambda m: renames[m.group(1)], code)


def _case_renames(names: list[str], header: str) -> dict[str, str]:
    """Undeclared names that are an existing header identifier up to letter case only
    (`fr_lsB` for `fr_lsb`, `Sx1272_REG_VERSION`): the one sure spelling, always renamed."""
    idents = set(re.findall(r"\b[A-Za-z_]\w*\b", header))
    out = {}
    for n in names:
        cands = {i for i in idents if i.lower() == n.lower() and i != n}
        if len(cands) == 1:
            out[n] = cands.pop()
    return out


def _declare_ret(stderr: str, code: str) -> tuple[str, list[str]]:
    """gcc says `'ret' undeclared` inside a function: the model used the usual status variable
    without declaring it (14B/4B runs, 66-run analysis). Insert `int ret;` at the top of every
    such function; returns (new code, names of the functions fixed)."""
    fns, cur = [], ""
    for l in stderr.splitlines():
        m = re.search(r"In function [‘'](\w+)[’']", l)
        if m:
            cur = m.group(1)
        elif cur and re.search(r"error: [‘']ret[’'] undeclared", l) and cur not in fns:
            fns.append(cur)
    fixed = []
    for fn in fns:
        for m in _FUNC_HEAD.finditer(code):
            if m.group(1) == fn:
                code = code[:m.end()] + "\n    int ret;" + code[m.end():]
                fixed.append(fn)
                break
    return code, fixed


_BME_WRITE = re.compile(r"\b(?:wr|hal_i2c_write)\s*\(\s*[^,()]+,\s*(\w+)\s*,")


def _write_order_hints(code: str, component: str) -> str:
    """Static check of bme280_set_config: ctrl_hum (0xF2) only takes effect after a write to
    ctrl_meas (0xF4), so it must be written first; a failed bus write must return BME280_E_BUS."""
    if component != "bme280":
        return ""
    body = _func_defs(code).get("bme280_set_config")
    if not body:
        return ""
    consts = _reg_consts(code, component)
    regs = []   # (register, position, call text, whole statement)
    for m in _BME_WRITE.finditer(body):
        tok = m.group(1)
        reg = int(tok, 0) if re.fullmatch(r"0[xX][0-9A-Fa-f]+|\d+", tok) else consts.get(tok)
        if reg in (0xF2, 0xF4):
            start = max(body.rfind(";", 0, m.start()), body.rfind("{", 0, m.start()),
                        body.rfind("}", 0, m.start())) + 1
            regs.append((reg, m.start(), tok, body[start:m.start()].strip()))
    out = []
    first = {}
    for reg, pos, *_ in regs:
        first.setdefault(reg, pos)
    if 0xF2 in first and 0xF4 in first and first[0xF4] < first[0xF2]:
        out.append("- bme280_set_config writes ctrl_meas (0xF4) BEFORE ctrl_hum (0xF2). The datasheet "
                   "says changes to ctrl_hum only take effect after a write to ctrl_meas: write ctrl_hum "
                   "(0xF2, osrs_h) FIRST, then ctrl_meas (0xF4, osrs_t << 5 | osrs_p << 2 | mode).")
    if any(not prefix for _, _, _, prefix in regs):
        out.append("- a bus write of bme280_set_config whose result is ignored: when a write fails, "
                   "return BME280_E_BUS (e.g. `if (wr(addr, 0xF2, h)) return BME280_E_BUS;`).")
    return "\n".join(out)


_DIG_H_FAIL = re.compile(r"dig_H([456])\b[^\n]*\bgot\b|dig_H[1-6]/H[1-6][^\n]*\bgot\b")

DIG_H_SNIPPET = (
    "DATASHEET CODE for the packed humidity calibration (E4..E7 = the bytes of registers "
    "0xE4..0xE7 as uint8_t; the cast to int8_t BEFORE the shift sign-extends the high byte):\n"
    "```c\n"
    "dig_H4 = (int16_t)(((int16_t)(int8_t)E4 << 4) | (E5 & 0x0F));\n"
    "dig_H5 = (int16_t)(((int16_t)(int8_t)E6 << 4) | (E5 >> 4));\n"
    "dig_H6 = (int8_t)E7;\n"
    "```\n")


def _dig_h_hints(test_output: str, component: str) -> str:
    """Exact datasheet code for dig_H4/H5/H6 when the calibration test fails on one of them
    (nibble-packed fields small models keep getting wrong, with or without a sign)."""
    if component != "bme280":
        return ""
    fails = [m.group(0) for m in re.finditer(r"^\s*FAIL test_calibration_words:[^\n]*$",
                                           test_output, re.M)]
    if not any(re.search(r"dig_H[456]\b", l) for l in fails):
        return ""
    return DIG_H_SNIPPET


# --- Lot B (campaign #4, 66 runs, 0 successes) ------------------------------------------

_PTR_DECL = re.compile(r"(?:\bstruct\s+)?\b([A-Za-z_]\w*)\s*\*\s*(?:const\s+)?([A-Za-z_]\w*)\s*(?=[,)=;])")
_MEMBER_STORE = re.compile(r"^([ \t]*)([A-Za-z_]\w*)\s*->\s*([A-Za-z_]\w*)((?:\s*\.\s*[A-Za-z_]\w*)*)"
                           r"\s*=(?!=)\s*([^;{}]*);[ \t]*$")
_CALL_IN = re.compile(r"\b(?!sizeof\b)[A-Za-z_]\w*\s*\(")


def _member_path_ok(header: str, typ: str, path: list[str]) -> tuple[bool, str, str]:
    """Walk `ptr->a.b.c` through the header's struct types: (all members exist, the struct
    type lacking a member, that member)."""
    for i, name in enumerate(path):
        fields = _struct_fields(header, typ)
        hit = next((t for t, n in fields if n == name), None)
        if hit is None:
            return False, typ, name
        if i + 1 < len(path):
            if not hit or not _struct_fields(header, hit):
                return True, "", ""   # not a by-value struct of the header: leave it to gcc
            typ = hit
    return True, "", ""


def _blank_comments(code: str) -> str:
    """The code with every comment replaced by spaces (newlines kept): same line numbers."""
    return _COMMENT.sub(lambda m: m.group(0) if m.group(0)[0] in "\"'"
                        else re.sub(r"[^\n]", " ", m.group(0)), code)


def _drop_invented_stores(code: str, header: str) -> tuple[str, list[str]]:
    """Remove the statements that ONLY store into a member the header's struct does not
    declare (`dev->gain = gain;`): a sure compile error (the type comes from the header),
    and the main compile blocker of campaign #4 (SX1272: 52 `dev->gain = gain;`, plus
    dev->irq_flags, dev->rssi, dev->lna_gain, rx->size). Only a whole-line statement
    `ptr->member[.sub] = expr;` with ptr declared `T *ptr` (T a struct of the header), a
    plain `=`, no function call in expr (no bus access is lost) and not the lone body of
    a braceless if/else/for/while is removed; reads of an invented member are left to the
    compiler and _member_hints. Returns (code, "line N: `stmt` (T has no member m)")."""
    hdr = re.sub(r"/\*.*?\*/", "", header, flags=re.S)
    own_types = set(re.findall(r"\}\s*(\w+)\s*;", re.sub(r"/\*.*?\*/", "", code, flags=re.S)))
    macros = set(re.findall(r"#\s*define\s+(\w+)", code))
    lines = code.splitlines(keepends=True)
    blank = _blank_comments(code).splitlines(keepends=True)
    drop, notes = set(), []
    for fn, text in _func_defs(code).items():
        base = code.find(text)
        ptrs = {}
        for m in _PTR_DECL.finditer(text):
            typ, var = m.group(1), m.group(2)
            if typ in own_types or not _struct_fields(hdr, typ):
                continue
            if ptrs.get(var, typ) != typ:   # one name, two types: ambiguous
                ptrs[var] = None
            else:
                ptrs[var] = typ
        if not ptrs:
            continue
        first = code[:base].count("\n")
        last = first + text.count("\n")
        for i in range(first, min(last + 1, len(lines))):
            m = _MEMBER_STORE.match(blank[i].rstrip("\n"))
            if not m or not ptrs.get(m.group(2)) or _CALL_IN.search(m.group(5)):
                continue
            path = [m.group(3)] + re.findall(r"\w+", m.group(4))
            if any(p in macros for p in path):
                continue
            ok, typ, bad = _member_path_ok(hdr, ptrs[m.group(2)], path)
            if ok:
                continue
            prev = next((blank[j].strip() for j in range(i - 1, first - 1, -1) if blank[j].strip()), "")
            if re.search(r"\)$|^(?:\}\s*)?else$|^do$", prev):   # braceless if/else/loop body
                continue
            drop.add(i)
            notes.append(f"line {i + 1}: `{blank[i].strip()}` ({typ} has no member `{bad}`)")
    if not drop:
        return code, []
    return "".join(l for i, l in enumerate(lines) if i not in drop), notes


def _dropped_stores_note(notes: list[str]) -> str:
    return ("NOTE: these statements stored into struct members that the header does NOT declare "
            "(a sure compile error); the harness REMOVED them before compiling:\n  "
            + "\n  ".join(notes)
            + "\nThe header struct is fixed: never add a field and never store a parameter in "
              "the struct. Keep the value in a local variable, use the parameter directly, or "
              "read it back from the chip register when you need it.\n")


_SHIFT = re.compile(r"<<\s*(\d+)\b(?!\s*=)|([A-Za-z_]\w*)\s*<<=\s*(\d+)\b")
_INT_WIDTH = [(r"(?:unsigned\s+|signed\s+)?long\s+long(?:\s+int)?|u?int64_t|size_t", 64),
              (r"u?int32_t|(?:unsigned|signed)(?:\s+int)?|int|(?:unsigned\s+|signed\s+)?long(?:\s+int)?", 32),
              (r"u?int16_t|(?:unsigned\s+|signed\s+)?short(?:\s+int)?", 16),
              (r"u?int8_t|(?:unsigned\s+|signed\s+)?char", 8)]
_TYPE_ALT = "|".join(f"(?:{p})" for p, _ in _INT_WIDTH)
_VAR_DECL = re.compile(rf"(?<![\w(])(?:const\s+|static\s+|volatile\s+)*({_TYPE_ALT})\s+(?!\()([^;(){{}}]*?)\s*(?=[;)])")
_CAST_OPND = re.compile(rf"^\(\s*({_TYPE_ALT})\s*\)\s*\(?\s*[\w>.\-]+\s*\)?$")


def _int_width(typ: str) -> int:
    t = re.sub(r"\s+", " ", typ.strip())
    return next(w for p, w in _INT_WIDTH if re.fullmatch(p, t))


def _decl_widths(fn_text: str) -> dict[str, tuple[str, int]]:
    """name -> (declared type, bits) of the integer parameters and locals of one function
    (`int32_t a, b = 1;` declares both); a name declared with two widths is dropped."""
    out: dict[str, tuple[str, int] | None] = {}
    head = fn_text[:fn_text.find("{")]
    params = head[head.find("(") + 1:head.rfind(")")]
    chunks = [(m.group(1), m.group(2)) for m in _VAR_DECL.finditer(fn_text[len(head):])]
    for p in params.split(","):
        m = re.fullmatch(rf"\s*(?:const\s+)?({_TYPE_ALT})\s+(\w+)\s*", p)
        if m:
            chunks.append((m.group(1), m.group(2)))
    for typ, names in chunks:
        if "*" in names:
            continue
        depth, cur, parts = 0, "", []
        for ch in names:   # split on top-level commas only
            depth += ch in "([{"
            depth -= ch in ")]}"
            if ch == "," and not depth:
                parts.append(cur)
                cur = ""
            else:
                cur += ch
        parts.append(cur)
        for part in parts:
            n = re.match(r"\s*([A-Za-z_]\w*)\s*(?:=|\[|$)", part)
            if not n or "[" in part.split("=")[0]:
                continue
            w = (re.sub(r"\s+", " ", typ), _int_width(typ))
            if out.get(n.group(1), w) != w:
                out[n.group(1)] = None
            else:
                out[n.group(1)] = w
    return {k: v for k, v in out.items() if v}


def _strip_parens(expr: str) -> str:
    """expr without the parentheses that enclose all of it: `((x))` -> `x`, `(a) + (b)` kept."""
    e = expr.strip()
    while e.startswith("(") and e.endswith(")"):
        depth = 0
        for i, ch in enumerate(e):
            depth += (ch == "(") - (ch == ")")
            if not depth and i < len(e) - 1:
                return e
        e = e[1:-1].strip()
    return e


# a failed check on a computed value: "pressure 966004523, want 22523315", "got 5 want -300",
# "RegFrMsb = 0x00, want 0xD9"
_VALUE_FAIL = re.compile(r"^[ \t]*FAIL [^\n]*\bwant\b[ \t]*[-+]?(?:0[xX])?[0-9][^\n]*$", re.M)


def _shift_overflow_hints(test_output: str, code: str, limit: int = 3) -> str:
    """A left shift whose result needs more than 32 bits, applied to a 32-bit (or narrower)
    operand: it wraps with no sanitizer message (the harness builds with
    -fno-sanitize=shift-base), only wrong values. Campaign #4 BME280: `int32_t p_raw =
    1048576 - adc_P; p = (((p_raw<<31) - var2_p) * 3125) / var1_p;` -> pressure got 966004523
    want 22523315, and _overflow_hints (products only, lines with int64_t skipped) said
    nothing. Fires only next to a FAIL line on a value (`..., want N`). Operand = a variable declared in
    the same function with W bits and a shift N >= 16 with W + N > 32, or a cast to a
    <= 32-bit type shifted by >= 32 (`((int32_t)x) << 35`); `((int32_t)dig_H4) << 20` of the
    datasheet's 32-bit humidity formula fits and is not flagged."""
    if not _VALUE_FAIL.search(test_output):
        return ""
    clean = _blank_comments(code)
    hits, seen = [], set()
    for fn, text in _func_defs(clean).items():
        widths = _decl_widths(text)
        first = clean[:clean.find(text)].count("\n")
        for k, line in enumerate(text.splitlines()):
            no = first + k + 1
            for m in _SHIFT.finditer(line):
                if m.group(1):
                    n = int(m.group(1))
                    s = _operand_start(line, m.start())
                    opnd = line[s:m.start()].strip() if s is not None else ""
                else:
                    n, opnd = int(m.group(3)), m.group(2)
                bare = _strip_parens(opnd)
                if re.fullmatch(r"[A-Za-z_]\w*", bare) and bare in widths:
                    typ, w = widths[bare]
                    if n < 16 or w > 32 or w + n <= 32:
                        continue
                    what = f"`{bare}` is declared `{typ}` ({w} bits) in {fn}()"
                    fix = (f"declare `{bare}` as `int64_t` (and every operand it is combined with), "
                           f"or cast BEFORE shifting: `((int64_t){bare}) << {n}`")
                elif (c := _CAST_OPND.fullmatch(bare)) and n >= 32 and _int_width(c.group(1)) <= 32:
                    typ, w = re.sub(r"\s+", " ", c.group(1)), _int_width(c.group(1))
                    what = f"`{bare}` is cast to `{typ}` ({w} bits)"
                    fix = (f"cast to `int64_t` instead: `{re.sub(re.escape(c.group(1)), 'int64_t', bare, count=1)}"
                           f" << {n}`")
                else:
                    continue
                if no in seen or len(hits) >= limit:
                    continue
                seen.add(no)
                hits.append(f"- line {no}: `{_clip_stmt(line)}` {WRONG_MARK}: {what}, so `{opnd} << {n}` "
                            f"needs up to {w + n} bits: the result exceeds 32 bits and is silently cut "
                            f"(no sanitizer message, only wrong values). Fix: {fix}.")
    if not hits:
        return ""
    return ("SHIFT OVERFLOW (a value test fails; the formula may be right, the type is too small):\n"
            + "\n".join(hits)
            + "\nDeclare the operands of a formula that needs more than 32 bits as int64_t (cast before "
              "the shift, not after), then convert the final result to the output type.\n")


_STRING_H = {"memcpy", "memset", "memcmp", "memmove", "strlen", "strcmp", "strncmp", "strcpy", "strncpy"}
_HEAP = {"malloc", "calloc", "realloc", "free"}
_STDIO = {"printf", "fprintf", "sprintf", "snprintf", "puts", "putchar"}


def _implicit_func_hints(names: list[str], component: str) -> list[str]:
    """One fix per undeclared function: small models invent wrappers (foo_delay_ms) or drop
    the helper they defined last time, and a generic "use the API" line does not tell them
    which real function to call. Matched without the component/hal prefixes against the
    header and the HAL of the component's bus."""
    bus = BUS.get(component, "I2C").lower()
    other = "i2c" if bus == "spi" else "spi"
    api = {n: p for n, p in {**_header_protos(ROOT / "hal/hal.h"),
                             **_header_protos(ROOT / f"specs/{component}.h")}.items()
           if not n.startswith(f"hal_{other}_")}

    def core(n: str) -> str:
        return re.sub(rf"^(?:{re.escape(component)}_|hal_(?:{bus}_)?)", "", n.lower()) if component else n.lower()

    by_core = {core(n): n for n in api}
    out = []
    for n in names:
        if n in _STRING_H:
            out.append(f"  {n}: add #include <string.h> at the top of the file.")
        elif n in _HEAP:
            out.append(f"  {n}: no heap in a driver; use a local array (uint8_t buf[N]) instead.")
        elif n in _STDIO:
            out.append(f"  {n}: a driver does not print; delete the call.")
        elif n.startswith(f"hal_{other}_"):
            out.append(f"  {n}: this part is on {bus.upper()}, use wr()/rd() or hal_{bus}_write/hal_{bus}_read.")
        else:
            hit = by_core.get(core(n)) or next(iter(
                by_core[k] for k in difflib.get_close_matches(core(n), by_core, n=1, cutoff=0.75)), None)
            if hit:
                out.append(f"  {n} does not exist: call {hit} instead: {api[hit]}")
            else:
                out.append(f"  {n} is not in the header or hal.h: if it is your own helper, define it "
                           "(static) ABOVE its first use in this same file; otherwise remove the call.")
    return out


_ARG_COUNT = re.compile(r"too (many|few) arguments to function [‘'](\w+)[’'](?:; expected (\d+), have (\d+))?")


def _arg_count_hints(test_output: str, component: str) -> list[str]:
    """Name the exact prototype of each function called with a wrong argument count.
    Small models pass a length to the harness's single-byte rd()/wr() helpers
    (rd(addr, 0x88, buf, 26)) and resend it after a generic "check the argument count":
    show the helper's prototype and the HAL block call to use for multi-byte transfers."""
    hits = {}
    for m in _ARG_COUNT.finditer(test_output):
        hits.setdefault(m.group(2), m)
    if not hits:
        return []
    bus = BUS.get(component, "I2C").lower()
    helpers = {m.group(1): l.split("{")[0].strip() + ";"
               for l in _byte_helpers(component).splitlines()
               if (m := re.search(r"\b(wr|rd)\s*\(", l))}
    api = {**_header_protos(ROOT / "hal/hal.h"),
           **(_header_protos(ROOT / f"specs/{component}.h") if component else {})}
    out = []
    for name, m in sorted(hits.items()):
        count = f" (expected {m.group(3)}, you pass {m.group(4)})" if m.group(3) else ""
        proto = helpers.get(name) or api.get(name)
        if name in helpers:
            block = "read" if name == "rd" else "write"
            line = (f"{name}() moves exactly ONE byte{count}: {proto} "
                    f"It has no length argument. For several consecutive bytes call the HAL "
                    f"directly: {api.get(f'hal_{bus}_{block}', f'hal_{bus}_{block}(...)')}")
        elif proto:
            line = f"{name}() takes exactly these parameters{count}: {proto}"
        else:
            line = (f"{name}() is called with a different number of arguments than its "
                    f"definition{count}: make every call match the definition.")
        out.append(line)
    return out


def _redeclared_var_hints(test_output: str, component: str = "") -> list[str]:
    """qwen3:14b inlined the BME280 temperature and pressure compensation in one function,
    both with `int32_t var1` then `int64_t var1`, and resent it three times: gcc's
    "conflicting types" was read as a prototype mismatch (the old hint even said so).
    Name the local variable, both lines, and the fix: one static helper per formula."""
    seen = {}
    lines = test_output.splitlines()
    for i, l in enumerate(lines):
        m = re.search(r"\.c:(\d+):\d+: error: (?:conflicting types for|redefinition of|redeclaration of)"
                      r" [‘'](\w+)[’']", l)
        if not m or m.group(2) in seen:
            continue
        line, name = m.groups()
        if name.startswith((component + "_", "hal_")) or name in ("wr", "rd"):
            continue   # a function defined twice, not a local variable
        nt = re.search(r"; have [‘']([^’']+)[’']", l)
        for n in lines[i + 1:i + 8]:
            if ": error:" in n:
                break
            p = re.search(rf"\.c:(\d+):\d+: note: previous (?:definition|declaration) of [‘']{name}[’']"
                          r"(?: with type [‘']([^’']+)[’'])?", n)
            if p:
                if not ((nt and "(" in nt.group(1)) or (p.group(2) and "(" in p.group(2))):
                    seen[name] = (p.group(1), p.group(2), line, nt.group(1) if nt else None)
                break
    if not seen:
        return []
    desc = "; ".join(f"'{n}' at line {p}" + (f" ({pt})" if pt else "") + f" and again at line {l}"
                     + (f" ({nt})" if nt else "") for n, (p, pt, l, nt) in seen.items())
    msg = (f"You declare the SAME local variable twice in one function: {desc}. C forbids this "
           "(it is NOT a header/prototype problem). Fix: put each computation in its own static "
           "helper function with its own local variables, and call the helpers; or declare each "
           "variable only once and later assign it without repeating the type.")
    if component == "bme280":
        msg += ("\nFor the BME280 write three helpers, exactly like the datasheet: "
                "static int32_t compensate_T(bme280_dev_t *dev, int32_t adc_T) (sets dev->t_fine), "
                "static uint32_t compensate_P(bme280_dev_t *dev, int32_t adc_P) (int64_t var1/var2), "
                "static uint32_t compensate_H(bme280_dev_t *dev, int32_t adc_H); "
                "bme280_read() only reads the raw data and calls them.")
    return [msg]


def _paren_hints(stderr: str, code: str) -> str:
    """Unbalanced parentheses inside a long transcribed formula. `expected ')' before ';'`:
    qwen3:14b dropped one ')' in the BME280 humidity expression and resent the identical line
    4 attempts in a row. `expected ';' before ')'`: qwen3:4b had one ')' too many in the
    temperature formula and resent it 3 times. The compiler caret alone never made the model
    count, so name the statement, its exact imbalance and the stray ')'."""
    src = code.splitlines()
    out = []
    pat = r"\.c:(\d+):\d+: error: expected (?:[‘']\)[’'] before|[‘'];[’'] before [‘']\)[’'])"
    for ln in sorted({int(n) for n in re.findall(pat, stderr)}):
        if not 0 < ln <= len(src):
            continue
        a = ln - 1   # statement start: walk back to the line after the previous ';', '{' or '}'
        while a > 0 and not re.search(r"[;{}]\s*(//.*)?$", src[a - 1]):
            a -= 1
        stmt = re.sub(r"//[^\n]*", "", "\n".join(src[a:ln]))
        o, c = stmt.count("("), stmt.count(")")
        split = ("Do not resend the same line: rewrite it split into several shorter "
                 "statements with intermediate variables (e.g. int32_t a = ...; int32_t b = ...;), "
                 "each one balanced, instead of one giant expression.")
        if o > c:
            out.append(f"Lines {a + 1}-{ln}: this statement opens {o} '(' but closes only {c} ')': "
                       f"{o - c} closing parenthesis missing, so the compiler stops at the ';'. " + split)
        elif c > o:
            depth, stray = 0, None
            for i, ch in enumerate(src[ln - 1]):
                depth += (ch == "(") - (ch == ")")
                if depth < 0 and a == ln - 1:
                    stray = i + 1
                    break
            where = f" (the ')' at column {stray} closes nothing)" if stray else ""
            out.append(f"Lines {a + 1}-{ln}: this statement closes {c} ')' but opens only {o} '(': "
                       f"{c - o} closing parenthesis too many{where}, so the compiler ends the "
                       "statement there. " + split)
        if len(out) >= 2:
            break
    return "\n".join(out)


def _drop_stray_parens(stderr: str, code: str) -> tuple[str, list[str]]:
    """Delete the single ')' that closes nothing in a one-line statement the compiler cut
    with `expected ';' before ')'`. The _paren_hints text did not help: qwen3:4b resent the
    BME280 temperature line with one surplus ')' in attempts 1, 2 and 7
    (bme280-20261113-001444-100_95_238_81) and 3-5 (..._100_112_166_114): 6 of 16 attempts
    lost to one character. The surplus comes from dropping the '(' of `((type)x)` but
    keeping its ')', so the first ')' that drives the depth below 0 is the one to delete.
    Only exact single-surplus, single-line cases are touched; returns (code, fixed lines)."""
    src = code.splitlines(keepends=True)
    fixed = []
    for ln in sorted({int(n) for n in re.findall(
            r"\.c:(\d+):\d+: error: expected [‘'];[’'] before [‘']\)[’'] token", stderr)}):
        if not 0 < ln <= len(src):
            continue
        line = src[ln - 1]
        body = re.sub(r"//.*", "", line)
        if (ln > 1 and not re.search(r"[;{}]\s*(//.*)?$", src[ln - 2])) or not body.rstrip().endswith(";") \
                or body.count(")") - body.count("(") != 1:
            continue
        depth = 0
        for i, ch in enumerate(body):
            depth += (ch == "(") - (ch == ")")
            if depth < 0:
                src[ln - 1] = line[:i] + line[i + 1:]
                fixed.append(f"  line {ln}: {src[ln - 1].strip()}")
                break
    return "".join(src), fixed


def _widen_byte_calls(stderr: str, code: str, component: str) -> tuple[str, list[str]]:
    """Rewrite rd()/wr() calls that pass one extra (length) argument into the HAL block
    call they mean. The arity hint of _arg_count_hints did not stick: qwen3:4b wrote
    rd(i2c_addr, 0x88, buf1, 26) in its last attempt (bme280-20261113-081630-100_95_238_81
    attempt 8) after attempt 7 compiled with hal_i2c_read(i2c_addr, 0x88, buf1, 26), and the
    run ended on a compile error. The harness helpers are thin wrappers of the HAL call with
    the same leading arguments, so `rd(a, r, buf, n)` -> `hal_<bus>_read(a, r, buf, n)` is
    exact. Only the harness's own helpers (not a model-defined rd/wr) are rewritten, and
    only calls with exactly one argument too many. Returns (code, rewritten call texts)."""
    bus = BUS.get(component, "I2C").lower()
    targets = {}
    for line in _byte_helpers(component).splitlines():
        m = re.search(r"\b(wr|rd)\s*\(([^)]*)\)", line)
        if m and line in code and re.search(
                rf"too many arguments to function [‘']{m.group(1)}[’']", stderr):
            block = "read" if m.group(1) == "rd" else "write"
            targets[m.group(1)] = (f"hal_{bus}_{block}", m.group(2).count(",") + 1)
    if not targets:
        return code, []
    out, fixed, pos = [], [], 0
    for m in re.finditer(r"(?<![\w.>])(wr|rd)\s*\(", code):
        if m.group(1) not in targets or m.start() < pos:
            continue
        hal, n = targets[m.group(1)]
        args = _c_args(code, m.end() - 1)
        if args is None or len(args) != n + 1:
            continue
        out.append(code[pos:m.start()] + hal + "(")
        pos = m.end()
        fixed.append(f"{m.group(1)}({', '.join(args)}) -> {hal}({', '.join(args)})")
    return "".join(out) + code[pos:], fixed


def _stall_hints(test_output: str, component: str = "") -> str:
    """Targeted reminders built from the compiler errors the model keeps ignoring."""
    hints = _member_hints(test_output, component)
    if re.search(r"passing argument \d+ of [‘']hal_\w+[’'] makes pointer from integer", test_output):
        hints.append("The data argument of the hal_* bus functions is a POINTER to a buffer plus a "
                     "length, not the byte value. For one byte call the helpers the harness already "
                     "provides:\n" + _byte_helpers(component).rstrip())
    undeclared = sorted(set(re.findall(r"[‘'](\w+)[’'] undeclared", test_output)))
    if undeclared:
        hints.append(f"These names do NOT exist anywhere: {', '.join(undeclared)}. "
                     "Use only names declared in the header (re-read it above).")
        header = ROOT / f"specs/{component}.h"
        renames = _header_names_for(undeclared, header.read_text() if component and header.exists() else "")
        if renames:
            hints.append("The header already defines the correct constants; use them instead of your "
                         "own #defines (delete those):\n" + "\n".join(renames))
    if "lvalue required as unary" in test_output:
        hints.append("You take the address of a constant or expression (&0x80, &MACRO, &(x >> 8)): "
                     "this is illegal in C. The harness already provides these helpers: call "
                     "wr(...)/rd(...) for every single-byte register access instead:\n"
                     + _byte_helpers(component))
    hints += _redeclared_var_hints(test_output, component)
    conflicts = set(re.findall(r"conflicting types for [‘'](\w+)[’']", test_output))
    redecl = set(re.findall(r"previous definition of [‘'](\w+)[’'] with type", test_output))
    if conflicts - redecl:
        hints.append("A function signature differs from the header: copy the prototypes exactly.")
    hints += _conflict_shape_hints(test_output, component)
    implicit = sorted(set(re.findall(r"implicit declaration of function [‘'](\w+)[’']", test_output)))
    if implicit:
        hints.append("You call functions that are not declared anywhere: use only the header and "
                     "hal.h API.\n" + "\n".join(_implicit_func_hints(implicit, component)))
    hints += _arg_count_hints(test_output, component)
    return "\n".join(f"- {h}" for h in hints)


def _divisor_at(line: str, col: int) -> str:
    """The operand right of the '/' or '%' at 1-based column col: a parenthesised group,
    or a cast/identifier/member chain."""
    op = re.compile(r"[/%](?![/*=])").search(line, max(col - 1, 0))
    if not op:
        return ""
    k = op.end()
    while k < len(line) and line[k] == " ":
        k += 1
    if line[k:k + 1] == "(":
        depth = 0
        for e in range(k, len(line)):
            depth += {"(": 1, ")": -1}.get(line[e], 0)
            if depth == 0:
                return line[k:e + 1]
        return ""
    m = re.match(r"[\w.\->\[\]]+", line[k:])
    return m.group(0) if m else ""


def _div_zero_hint(before: str, code: str, component: str) -> str:
    """UBSan prints 'file.c:L:C: runtime error: division by zero' before the SIGFPE: quote
    the divisor found at that column so the model sees which operand is zero."""
    m = re.search(rf"{re.escape(component)}\.c:(\d+):(\d+): runtime error: (?:integer )?division by zero",
                  before)
    lines = code.splitlines()
    if not m or not 0 < int(m.group(1)) <= len(lines):
        return ("Find the '/' or '%' on that line whose right operand can be 0, check it against "
                "the datasheet formula, and return early instead of dividing when it is 0.\n")
    ln, col = int(m.group(1)), int(m.group(2))
    div = _divisor_at(lines[ln - 1], col) or "?"
    hint = f"Line {ln} divides by `{div}`, which evaluated to 0 with the test's values."
    sh = re.search(r">>\s*(\d+)", div)
    if sh and int(sh.group(1)) >= 16:
        hint += (f" It shifts right by {sh.group(1)} bits: a calibration word or small value "
                 "shifted that far is always 0, so this divisor is wrong; re-read the datasheet "
                 "formula for what the divisor must be.")
    return (hint + " Also guard every division: if the divisor is 0, return 0 or an error "
            "code instead of dividing.\n")


def _is_null_deref(addr: str | None, before: str) -> bool:
    """ASan faults on page 0 (or UBSan's 'null pointer' line): a NULL pointer was used."""
    return bool(addr and int(addr, 16) < 0x1000) or "null pointer" in before


def _null_deref_hint(func: str, line: str, code: str, component: str) -> str:
    """The generic 'invalid pointer or past the end of a buffer' text made qwen3:4b resize
    buffers for three attempts while the test was passing NULL on purpose. Say it is NULL,
    name the pointer parameters and the header's error code meant for NULL arguments."""
    body = _func_defs(code).get(func, "")
    head = body[:body.find("{")] if body else ""
    params = head[head.find("(") + 1:head.rfind(")")]
    ptrs = [p.group(1) for p in re.finditer(r"\*\s*(\w+)\s*(?:,|$)", params)]
    header = ROOT / f"specs/{component}.h"
    err = re.search(r"#\s*define\s+(\w+)\s+-\s*\d+\s*/\*[^*]*\bNULL\b",
                    header.read_text() if component and header.exists() else "")
    ret = err.group(1) if err else "the header's parameter-error code"
    msg = (f"Your driver crashed in {func}() at {component}.c:{line}: it used a NULL pointer -- "
           "not a buffer-size problem. The test calls the function with a NULL pointer argument on "
           "purpose and expects it to be rejected.\n")
    if ptrs:
        cond = " || ".join(f"{p} == NULL" for p in ptrs)
        msg += (f"Make the FIRST statement of {func}(): if ({cond}) return {ret}; "
                "-- before any other use of those pointers.\n")
        msg += _null_guard_edit(func, body, ptrs, f"if ({cond}) return {ret};")
    else:
        msg += f"Check every pointer argument for NULL at the top of {func}() and return {ret}.\n"
    return msg


def _null_guard_edit(func: str, body: str, ptrs: list[str], guard: str) -> str:
    """qwen3:4b kept a range check on the scalar arguments as the first statement, believed
    that was the requested check, and resent the NULL crash twice (pc1050ti bme280
    20261113-040304 attempts 6 and 8). Quote the model's own opening lines and show them with
    the guard inserted, naming the pointers its current first statement never tests."""
    brace = body.find("{")
    lines = [ln for ln in body[brace + 1:].splitlines() if ln.strip()] if brace >= 0 else []
    if not lines:
        return ""
    sig, first = " ".join(body[:brace].split()), lines[0].strip()
    missing = [p for p in ptrs if not re.search(rf"\b{p}\b", first)]
    why = (f"Your first statement never tests {', '.join(missing)}, so the NULL pointer reaches "
           "the code below it.\n" if missing else "")
    return (f"{why}Your {func}() now begins:\n  {sig} {{\n      {first}\n"
            f"Change it to:\n  {sig} {{\n      {guard}\n      {first}\n")


_BUS_CALL = re.compile(r"\bhal_\w+_(?:read|write)\w*\s*(?=\()")
_ARRAY_DECL = re.compile(r"\b(?:u?int\d+_t|(?:unsigned\s+)?char)\s+(\w+)\s*\[\s*(\d+)\s*\]")
_BUF_ARG = re.compile(r"(?:\(\s*uint8_t\s*\*\s*\)\s*)?(?:&\s*(\w+)\s*\[\s*(\d+)\s*\]|(\w+)(?:\s*\+\s*(\d+))?)")


def _bus_transfers(text: str, sizes: dict[str, int]) -> list[tuple[str, int, int]]:
    """(array, first index, byte count) of every constant-length hal_* bus transfer in
    `text` into one of the arrays in `sizes` (name -> declared elements)."""
    found = []
    for c in _BUS_CALL.finditer(text):
        args = _c_args(text, c.end())
        count = _c_value(args[-1], {}, sizes) if args and len(args) >= 2 else None
        m = _BUF_ARG.fullmatch(args[-2]) if count else None
        name = m and (m.group(1) or m.group(3))
        if name in sizes:
            found.append((name, int(m.group(2) or m.group(4) or 0), count))
    return found


def _overrun_hint(stmt: str, body: str) -> str:
    """Size a bus transfer that runs past its local array, from the crashing statement and
    the function it is in. The bare 'past the end of a buffer' was not enough for qwen3:4b
    (mac bme280-20261115-022100: `uint8_t buf[2]` filled with 9 bytes at attempt 5, then
    `hal_i2c_read(.., &buf[24], 7)` into `buf[26]` at attempts 6 AND 7)."""
    sizes = {n: int(v) for n, v in _ARRAY_DECL.findall(body)}
    for name, first, count in _bus_transfers(stmt, sizes):
        if first + count > sizes[name]:
            return (f"It transfers {count} bytes into {name}[{first}]..{name}[{first + count - 1}], but "
                    f"`{name}` is declared with only {sizes[name]} elements ({name}[0]..{name}[{sizes[name] - 1}]). "
                    f"Give each burst read its own array of at least as many bytes as the call "
                    f"transfers (here {count}) and index that array from 0.\n")
    return ""


MAX_GROWN_ARRAY = 1024   # a larger "needed size" is a wrong index, not a short declaration


def _grow_arrays(code: str) -> tuple[str, list[str]]:
    """Enlarge the local arrays that a function's own constant-length bus transfers or
    constant indexes run past, so the driver is tested instead of aborting on a sanitizer
    stack-buffer-overflow. Sizing hints did not stick: qwen3:4b lost attempts 5-7 of mac
    bme280-20261115-022100 and attempts 5 and 8 of ...-024415 to this slip (`uint8_t buf[2]`
    filled with 9 bytes; `hal_i2c_read(.., buf + 25, 2)` into `buf[26]` in the LAST attempt,
    after the _overrun_hint text), each a whole attempt with no test verdict; 156 of the
    981 attempts kept in workspace/autoloop have such an array. Only the declared size
    changes, to what the model's code already uses: what is read and how the bytes are
    combined stays the model's job, and the note says which elements no transfer fills.
    Left alone: arrays declared twice in the function, multi-dimensional ones, and arrays
    used in sizeof (their size is a transfer length). Returns (code, a line per array)."""
    notes = []
    for fn, text in _func_defs(code).items():
        body = new = text[text.index("{"):]
        decls: dict[str, list[re.Match]] = {}
        for d in _ARRAY_DECL.finditer(body):
            decls.setdefault(d.group(1), []).append(d)
        sizes = {n: int(ds[0].group(2)) for n, ds in decls.items()
                 if len(ds) == 1 and not body[ds[0].end():].lstrip().startswith("[")
                 and not re.search(rf"\bsizeof\s*\(?\s*{n}\b", body)}
        filled = dict.fromkeys(sizes, 0)   # array -> elements its bus transfers reach
        for name, first, count in _bus_transfers(body, sizes):
            filled[name] = max(filled[name], first + count)
        for name, size in sizes.items():
            d = decls[name][0]
            used = max((int(i, 0) + 1 for i in re.findall(
                rf"(?<![\w.>]){name}\s*\[\s*(0[xX][0-9A-Fa-f]+|\d+)\s*\]",
                body[:d.start()] + body[d.end():])), default=0)
            need = max(filled[name], used)
            if not size < need <= MAX_GROWN_ARRAY:
                continue
            new = new.replace(d.group(0), re.sub(r"\d+(\s*\])$", rf"{need}\1", d.group(0)), 1)
            why = (f"a bus transfer writes up to {name}[{filled[name] - 1}]" if filled[name] > size
                   else f"the code uses {name}[{used - 1}]")
            if 0 < filled[name] < used:
                why += (f"; the bus transfers fill only {name}[0]..{name}[{filled[name] - 1}], so "
                        f"{name}[{filled[name]}]..{name}[{used - 1}] hold garbage until a read fills them")
            notes.append(f"`{name}` in {fn}(): {size} -> {need} elements ({why})")
        if new != body:
            code = code.replace(text, text[:len(text) - len(body)] + new, 1)
    return code, notes


def _crash_report(out: str, component: str, code: str = "") -> str:
    """AddressSanitizer aborts with a ~2 KB dump (registers, libc frames, build ids) that
    small models cannot use, and the run ends without a RESULT line. Replace the dump with
    which test crashed, the faulting access and the first driver/test frames, then keep
    the test lines printed before the crash."""
    i = out.find("AddressSanitizer")
    if i < 0:
        return out
    i = out.rfind("\n", 0, i) + 1
    before, dump = out[:i].rstrip(), out[i:]
    m = re.search(r"ERROR: AddressSanitizer: ([\w-]+)(?: on (?:unknown )?address (0x[0-9a-fA-F]+))?", dump)
    kind = m.group(1) if m else "crash"
    acc = (re.search(r"caused by a (READ|WRITE) memory access", dump)
           or re.search(r"\b(READ|WRITE) of size \d+", dump))
    what = f"{acc.group(1)} of address {m.group(2)}" if acc and m and m.group(2) else (
        acc.group(0) if acc else "")
    frames = re.findall(r"#\d+ 0x[0-9a-fA-F]+ in (\w+) (\S+?):(\d+)", dump)
    drv = next((f for f in frames if Path(f[1]).name == f"{component}.c"), None)
    tst = next((f for f in frames if Path(f[1]).name == f"test_{component}.c"), None)
    test = re.sub(r"^test_", "", tst[0]) if tst else "?"
    msg = (f"[CRASH] {test}: AddressSanitizer {kind}" + (f", {what}" if what else "")
           + " -- the test program aborted here; the tests after it did not run.\n")
    if drv and kind == "FPE":   # SIGFPE: an integer division or % by zero, not a bad pointer
        msg += (f"Your driver crashed in {drv[0]}() at {component}.c:{drv[2]}: an integer division "
                "(/ or %) by ZERO -- it is not a pointer or buffer problem.\n"
                + _div_zero_hint(before, code, component))
    elif drv and _is_null_deref(m.group(2) if m else None, before):
        msg += _null_deref_hint(drv[0], drv[2], code, component)
    elif drv:
        src = code.splitlines()
        stmt = src[int(drv[2]) - 1].strip() if 0 < int(drv[2]) <= len(src) else ""
        msg += (f"Your driver crashed in {drv[0]}() at {component}.c:{drv[2]}: that line accesses "
                "memory through an invalid pointer or past the end of a buffer.\n"
                + (f"The line is: `{stmt}`\n" if stmt else "")
                + _overrun_hint(stmt, _func_defs(code).get(drv[0], "")))
    elif tst:
        msg += (f"The crash is in the test code (test_{component}.c:{tst[2]}) after your driver "
                "returned: the test read memory through a pointer your driver set or should have "
                "filled. Write results INTO the caller's buffer/struct through the pointer you "
                "receive; never replace a caller-provided pointer with NULL or a made-up address.\n")
    return msg + (("Test output before the crash:\n" + before) if before else "")


_UNBOUNDED = re.compile(r"\bwhile\s*\(\s*(?:1|true)\s*\)|\bfor\s*\(\s*;\s*;\s*\)")


def _match_close(text: str, i: int) -> int:
    """Index just past the bracket closing the one at text[i] ('(' or '{'); len(text) if none."""
    pair = {"(": ")", "{": "}"}[text[i]]
    depth = 0
    for j in range(i, len(text)):
        if text[j] == text[i]:
            depth += 1
        elif text[j] == pair:
            depth -= 1
            if not depth:
                return j + 1
    return len(text)


_LOOP_KW = re.compile(r"\b(while|for|do)\b\s*(?=[({])")
_POLL_READ = re.compile(r"\b(?:rd|\w*[Rr]ead\w*)\s*\(\s*(?:[\w>\-.]+\s*,\s*)?([A-Za-z_]\w*|0[xX][0-9A-Fa-f]+)\s*[,)]")


def _poll_loops(code: str) -> list[tuple[str, int, str, list[str], bool, str]]:
    """Every while / do-while / for loop of the driver: (function, line, loop head as written,
    registers read in its condition or body, bounded, whole loop text). Bounded: some variable of the loop is
    both stepped (++, --, += / -= a constant) and compared, or it is a for loop with a
    condition and a step. Comments are blanked first so line numbers stay exact."""
    clean = _blank_comments(code)
    out = []
    for fn, text in _func_defs(clean).items():
        base = clean.find(text)
        for m in _LOOP_KW.finditer(text):
            kw, j = m.group(1), m.end()
            if kw == "do":
                if text[j] != "{":
                    continue
                end = _match_close(text, j)
                t = re.match(r"\s*while\s*\(", text[end:])
                if not t:
                    continue
                c0 = end + t.end() - 1
                cond, whole = text[c0:_match_close(text, c0)], text[m.start():_match_close(text, c0)]
                head = f"do {{ ... }} while {' '.join(cond.split())};"
            else:
                if text[j] != "(":
                    continue
                c1 = _match_close(text, j)
                cond = text[j:c1]
                k = c1 + len(text[c1:]) - len(text[c1:].lstrip())
                if k < len(text) and text[k] == ";":   # do-loop tail (or empty body): skip
                    continue
                stop = _match_close(text, k) if k < len(text) and text[k] == "{" else text.find(";", k) + 1
                whole = text[m.start():stop]
                head = f"{kw} {' '.join(cond.split())}"
            regs = list(dict.fromkeys(_POLL_READ.findall(whole)))
            stepped = set(re.findall(r"(?:\+\+|--)\s*([A-Za-z_]\w*)|([A-Za-z_]\w*)\s*(?:\+\+|--|[-+]=\s*\d)",
                                     whole))
            stepped = {a or b for a, b in stepped}
            compared = set(re.findall(r"([A-Za-z_]\w*)\s*(?:<=?|>=?|[!=]=)(?!=)", whole)) | set(
                re.findall(r"(?:<=?|>=?|[!=]=)\s*([A-Za-z_]\w*)", whole))
            bounded = bool(stepped & compared) or (kw == "for" and cond.count(";") == 2
                                                   and all(p.strip() for p in cond[1:-1].split(";")[1:]))
            line = clean[:base + m.start()].count("\n") + 1
            out.append((fn, line, head, regs, bounded, whole))
    return out


def _mock_flag_sets(component: str) -> list[tuple[str, str, str]]:
    """(flag constants, header register name, mode) for each place the test's mock raises
    status bits: `x |= FLAG_A | FLAG_B;` followed by `regs[REG] = ...`, under the nearest
    `== ..._MODE_...` test. Read from hal/mock/mock_<c>.c, so nothing is hard-coded here."""
    src_f, hdr_f = ROOT / f"hal/mock/mock_{component}.c", ROOT / f"hal/mock/mock_{component}.h"
    if not component or not src_f.exists():
        return []
    src = re.sub(r"/\*.*?\*/|//[^\n]*", "", src_f.read_text(), flags=re.S)
    alias = dict(re.findall(r"#\s*define\s+(\w+)\s+([A-Za-z_]\w*)\s*$",
                            hdr_f.read_text() if hdr_f.exists() else "", re.M))
    out = []
    for m in re.finditer(r"\|=\s*([A-Z_][A-Z0-9_]*(?:\s*\|\s*[A-Z_][A-Z0-9_]*)*)\s*;\s*[\w.\->]*regs\s*\[\s*(\w+)\s*\]\s*=",
                         src):
        flags = " | ".join(f.strip() for f in m.group(1).split("|"))
        reg = alias.get(m.group(2), m.group(2))
        mode = re.findall(r"==\s*([A-Z_]\w*MODE_\w+)", src[:m.start()])
        item = (flags, reg, mode[-1] if mode else "")
        if item not in out:
            out.append(item)
    return out


def _timeout_report(partial: str, code: str, component: str) -> str:
    """A bare "timed out" cost whole attempts: the model could not tell which function
    hung. Name the test that never returned (the one after the last [PASS]/[FAIL] line,
    in the order of the test table), the driver's unbounded polling loops, and the header
    constants for the registers those functions read under invented names.

    Campaign #4 (SX1272, 19 hangs: tx_packet 8, rx_packet_success 7, set_mode 4): only the
    7 `while (1)` loops were listed; 12 were `do { rd(..) } while (!(flags & BIT));` or
    `while (rd(..) != 0 || !(flags & BIT))`, and 12 of the 19 polled RegIrqFlagsMask (a
    configuration register the mock never changes) instead of RegIrqFlags. Every loop that
    reads a register without an iteration bound is now quoted with its line, and the
    register/bits the mock really raises (parsed from hal/mock/mock_<c>.c) are stated."""
    tf = ROOT / f"tests/{component}/test_{component}.c"
    order = re.findall(r'\{\s*"(\w+)"\s*,\s*test_\w+\s*\}', tf.read_text()) if tf.exists() else []
    done = set(re.findall(r"^\[(?:PASS|FAIL)\] (\w+)", partial, re.M))
    hung = next((t for t in order if t not in done), None)
    msg = (f"[HANG] {hung}: TESTS TIMED OUT after 10 s, the program never returned from this "
           "test; the tests after it did not run.\n" if hung else
           "TESTS TIMED OUT after 10 s (infinite loop? e.g. polling a status bit forever).\n")
    header_f = ROOT / f"specs/{component}.h"
    header = header_f.read_text() if header_f.exists() else ""
    consts = _reg_consts(code, component)
    sets = _mock_flag_sets(component)
    val = lambda n: f" (0x{consts[n]:02X})" if n in consts else ""
    reg_val = lambda r: consts.get(r, int(r, 16) if r.startswith(("0x", "0X")) else None)
    flag_regs = sorted({r for _, r, _ in sets})
    flag_bits = {f.strip() for fs, _, _ in sets for f in fs.split("|")}
    raised = 0
    for f in flag_bits:
        raised |= consts.get(f, 0)
    lo, hi = min(flag_bits, default=""), max(flag_bits, default="")
    prefix = lo[:next((i for i, (x, y) in enumerate(zip(lo, hi)) if x != y), len(lo))] if lo != hi else ""
    prefix = prefix[:prefix.rfind("_") + 1] if "_" in prefix else ""
    loops, read, notes = [], [], []
    for fn, line, head, regs, bounded, whole in _poll_loops(code):
        forever = bool(_UNBOUNDED.match(head.replace("do { ... } ", "")))   # while (1), for (;;)
        if bounded or not (regs or forever):
            continue
        what = ("reads " + ", ".join(regs) if regs else "reads no register")
        loops.append(f"  {fn}() at {component}.c:{line}: {_clip_stmt(head, 140)}   <- {what}, no iteration bound")
        read += [r for r in regs if r not in read]
        # a wait for status bits: header bit constants of the mock's family, or a literal mask
        bits = [consts[n] for n in re.findall(r"\b[A-Za-z_]\w*\b", whole)
                if prefix and n.startswith(prefix) and n in consts]
        bits += [int(b, 16) for b in re.findall(r"&\s*\(?\s*(0[xX][0-9A-Fa-f]+)", whole)]
        if not sets or not (bits or re.search(r"&\s*\(\s*1[uU]?\s*<<", whole)):
            continue
        on_flags = [r for r in regs if reg_val(r) in {consts.get(x) for x in flag_regs}]
        if regs and not on_flags:
            notes.append(f"  {fn}() at {component}.c:{line} waits for a status bit but reads "
                         f"{', '.join(r + val(r) for r in regs)}, a register in which the bit never "
                         f"appears: read {', '.join(r + val(r) for r in flag_regs)} instead.")
        elif on_flags and bits and raised and not any(b & raised for b in bits):
            notes.append(f"  {fn}() at {component}.c:{line} waits for bit(s) "
                         f"{', '.join(f'0x{b:02X}' for b in sorted(set(bits)))} of {on_flags[0]}, which "
                         "nothing raises in these tests: do not wait for any other bit (no wait is needed "
                         "after a plain mode change).")
    if loops:
        msg += ("Polling loops WITHOUT an iteration bound in your driver (each spins forever if the "
                "awaited bit never appears):\n" + "\n".join(loops[:6]) + "\n")
    msg += ("Give every wait a bounded iteration count (e.g. `for (int i = 0; i < 1000; i++) { read; "
            "if (bit set) break; }`) and return an error/timeout code when it runs out; never write "
            "while (1). A status bit that never appears means you read the wrong register or bit: "
            "use the header's register and bit constants.\n")
    if sets:
        msg += ("In the test harness, status bits appear ONLY here (from the test's mock): "
                + "; ".join(f"{f} in {r}{val(r)}" + (f" once the mode is set to {md}" if md else "")
                            for f, r, md in sets)
                + ". Nothing else ever sets a bit, so poll exactly that register for that bit.\n")
        if notes:
            msg += "\n".join(notes[:4]) + "\n"
    own = set(re.findall(r"^\s*#\s*define\s+(\w+)", code, re.M))
    renames = _header_names_for([r for r in read if r in own], header)
    if renames:
        msg += "Registers those functions read through your own #defines; the header's names are:\n" + "\n".join(renames) + "\n"
    return msg + (("Test output before the hang:\n" + partial.strip() + "\n") if partial.strip() else "")


def _clip(out: str, limit: int) -> str:
    """out cut to limit chars, keeping its RESULT summary line: long failure lists used to
    cut it off, so the attempt was ranked and reported as unfinished.

    Every test's [PASS]/[FAIL] line and the first failed check of each test function are
    kept too (_digest_test_output); only further checks are left out. A cut at the first
    `limit` chars hid the tests after the first long failure list: in mac
    bme280-20261115-091205 the outputs of attempts 2-6 stopped inside the calibration and
    measurement checks, `[FAIL] read_compensation` was never in them, so _focus_view could
    not pick bme280_read before attempt 7 and it got a single fix turn (the 8th attempt
    wrote the datasheet formulas at once and only mis-assembled the raw bytes: 7/8)."""
    if len(out) <= limit:
        return out
    m = re.search(r"^RESULT .*$", out, re.M)
    if not m or m.end() <= limit:
        return out[:limit]
    tests = out[:m.end()]
    # _digest_test_output does not count its "[...]" markers: at most one per verdict line
    markers = 8 * (len(_verdict_lines(tests.split("\n"))) + 1)
    digest = _digest_test_output(tests, limit - markers)
    if len(digest) <= limit:
        return digest
    return out[:max(0, limit - len(m.group(0)) - 7)].rsplit("\n", 1)[0] + "\n[...]\n" + m.group(0)


_RESULT_COUNTS = re.compile(r"^RESULT (\d+)/\d+ tests passed \((\d+)/\d+ checks\)", re.M)


def _score(test_output: str) -> tuple[int, int]:
    """(tests passed, checks passed) of a test run; (-1, -1) if it did not finish
    (compile error, hang, crash), which ranks it below any finished run."""
    m = _RESULT_COUNTS.search(test_output)
    return (int(m.group(1)), int(m.group(2))) if m else (-1, -1)


_BROKEN = ("COMPILATION FAILED", "[CRASH]")


def _rolls_back(out: str, best_score: tuple[int, int] | None, broken_streak: int) -> bool:
    """Whether an attempt scoring below the best one is discarded. A first compile error is
    left in the history so the model fixes it in place: rolling it back hides the broken
    lines, and sx1272-20261112-105316 then repeated the same compile errors (an invented
    struct member, an unbalanced ternary) from the restored code for attempts 4-8. The same
    holds for a first sanitizer crash, which names one statement: mac bme280-20261115-022100
    rewrote bme280_init with burst reads three times (attempts 5-7), overran its buffer each
    time, and each time got back its old one-byte-read code with a line number of a file it
    could no longer see. Two compile errors/crashes in a row, or a finished/hung run scoring
    lower, roll back."""
    if best_score is None or _score(out) >= best_score:
        return False
    return not out.startswith(_BROKEN) or broken_streak >= 2


def _regression_note(attempt: int, out: str, best_attempt: int, best_out: str,
                     limit: int = 600) -> str:
    """Feedback for an attempt that scored below the best one so far. Small models often
    answer a single remaining failure with a from-scratch rewrite that breaks working
    functions (sx1272-20261112-100220: 89/90 checks at attempt 5, then a rewrite with
    magic numbers -> compile error, 0-3 tests until attempt 8). The harness puts the best
    code back as the model's last answer and shows the failures of that code."""
    head = out if len(out) <= limit else out[:limit].rsplit("\n", 1)[0] + "\n[...]"
    return (f"Test harness output for attempt {attempt}:\n```\n{head}\n```\n"
            f"REGRESSION: attempt {attempt} ({_result_line(out)}) is WORSE than your best "
            f"attempt {best_attempt} ({_result_line(best_out)}): your changes broke code that "
            f"worked. The harness DISCARDED attempt {attempt}; your previous message now holds "
            f"the code of attempt {best_attempt} again. Start from THAT code, keep every "
            "function that passes, and change only what its remaining failures need:\n"
            f"```\n{best_out}\n```\n")


_SWAP_COMBINE = re.compile(
    r"(\w+)\s*=\s*(\(\s*(?:u?int(?:8|16|32)_t|unsigned|short|long|int)\s*\)\s*)?"
    r"\(?\s*([\w.\->]+?\s*\[\s*(?:0[xX][0-9A-Fa-f]+|\d+)\s*\])\s*<<\s*8\s*\)?\s*\|\s*"
    r"([\w.\->]+?\s*\[\s*(?:0[xX][0-9A-Fa-f]+|\d+)\s*\])")


def _swap16(v: int) -> int:
    u = v & 0xFFFF
    return ((u & 0xFF) << 8) | (u >> 8)


def _byteswap_hints(test_output: str, code: str = "") -> str:
    """Detect multi-byte values assembled in the wrong byte order: every got/want pair of a
    failing check where got, read as 16 bits, is exactly want with its two bytes swapped.
    An 8B model kept building LSB-first calibration words MSB-first and never noticed.

    When the swap is proven, also quote the driver's own MSB-first combine lines with their
    exact swapped replacement: bme280-20261115-040637 (mac, qwen3:4b) spent all 7 fix turns as
    focus turns (tools off, so 'check the datasheet' was unactionable), got this hint from
    attempt 5 on, and still resent `t1 = (buf[0] << 8) | buf[1];` unchanged in attempts 6-8
    (dig_T got 17775 want 28485). The WRONG_MARK lines are prose-flagged sections, which
    _fit_feedback drops last, so they survive a tight context window."""
    hits = []
    for line in test_output.splitlines():
        if "FAIL" not in line:
            continue
        for got, want in re.findall(r"got ((?:-?\d+[ ,]*)+?)[ ,]*want ((?:-?\d+[ ,]*)+)", line):
            g = [int(x) for x in re.findall(r"-?\d+", got)]
            w = [int(x) for x in re.findall(r"-?\d+", want)]
            for a, b in zip(g, w):
                if a != b and -32768 <= a <= 65535 and -32768 <= b <= 65535 \
                        and (a & 0xFFFF) != (b & 0xFFFF) and _swap16(a) == (b & 0xFFFF):
                    hits.append(f"got {a} (0x{a & 0xFFFF:04X}) want {b} (0x{b & 0xFFFF:04X})")
    if not hits:
        return ""
    text = ("BYTE ORDER: these values are exactly the expected ones with their two bytes swapped: "
            + "; ".join(list(dict.fromkeys(hits))[:4])
            + ". The first byte read (lowest register address) is the LSB here -- the hex pairs "
              "above prove it: got is want with its two bytes exchanged.")
    if code:
        lines = []
        for m in _SWAP_COMBINE.finditer(code):
            lhs, cast, a, b = m.group(1), m.group(2) or "", m.group(3), m.group(4)
            stmt = re.sub(r"\s+", " ", m.group(0)).strip()
            fix = f"{a} | ({b} << 8)"
            if cast:
                fix = f"{cast}({fix})"
            lines.append(f"- `{stmt}` {WRONG_MARK} -> `{lhs} = {fix}`")
        lines = list(dict.fromkeys(lines))
        if lines:
            text += ("\nSwap the operands in every one of your lines that builds a 16-bit word "
                     "MSB-first:\n" + "\n".join(lines[:6])
                     + (f"\n- ... and {len(lines) - 6} more like these." if len(lines) > 6 else ""))
    text += ("\nA 16-bit value read from consecutive registers is buf[i] | (buf[i+1] << 8), "
             "not (buf[i] << 8) | buf[i+1].\n")
    return text


_GOT_WANT = re.compile(r"=\s*(-?\d+)\s*,\s*want\s+(-?\d+)\b")
_ADDED_LITERAL = re.compile(r"(?:([-+])\s*)?\b(0[xX][0-9A-Fa-f]+|\d+)[uUlL]*\b(?!\s*[*/%<>.\[])")


def _offset_hints(test_output: str, code: str, contract: dict[str, str], component: str,
                  limit: int = 3) -> str:
    """A failing 'X = got, want W' check where got - want (exactly, or modulo 2^8 / 2^16 for a
    wrapped 8/16-bit result) is a constant the function under test adds or subtracts. In
    sx1272-20261112-122131 `rx->rssi = -157 + rssi_val;` gave 'rx rssi = 59, want -40' for
    attempts 2-8 (59 - -40 = 99 = -157 mod 256): the model reread the same datasheet page
    every attempt and never touched that line. Point at the line and its constant."""
    defs = _func_defs(re.sub(r"//[^\n]*|/\*.*?\*/", "", code, flags=re.S))
    lines = []
    for t, _, msg in _CHECK_FAIL.findall(test_output):
        m = _GOT_WANT.search(msg)
        cands = [c for c in contract if t[5:] == c or t[5:].startswith(c + "_")]
        if not m or not cands:
            continue
        got, want = int(m.group(1)), int(m.group(2))
        diffs = {got - want + k for k in (0, 256, -256, 65536, -65536)}
        fn = f"{component}_{max(cands, key=len)}"
        body = defs.get(fn, "")
        body += "".join(defs[c] for c in set(re.findall(r"\b(\w+)\s*\(", body)) - {fn} if c in defs)
        for stmt in re.findall(r"[^;{}]*[-+][^;{}]*;", body):
            if not re.search(r"[^=!<>]=[^=]|\breturn\b", stmt):
                continue
            for sign, lit in _ADDED_LITERAL.findall(stmt):
                c = int(lit, 0) * (-1 if sign == "-" else 1)
                if not sign and not re.search(r"\b" + lit + r"\w*\s*\+", stmt):
                    continue   # a literal that is not added or subtracted
                if abs(c) < 2 or c not in diffs:
                    continue
                src = re.sub(r"\s+", " ", stmt).strip()
                line = (f"- {fn}: {msg.strip()}: got - want = {got} - ({want}) = {got - want}"
                        + (f", which is {c} once wrapped to {8 if abs(c - got + want) == 256 else 16} bits"
                           if c != got - want else "")
                        + f": exactly the constant {sign}{lit} in `{src}`. The test expects the "
                          "value WITHOUT this term: check whether the register already holds the "
                          "final value, or whether this offset belongs to a different register.")
                if line not in lines:
                    lines.append(line)
    if not lines:
        return ""
    return ("CONSTANT OFFSET: these results are off by exactly a constant your code adds:\n"
            + "\n".join(lines[:limit]) + "\n")


_FAIL_RE = re.compile(r"^\s*FAIL [^\n]*", re.M)
_HEXADDR = re.compile(r"\bregisters?\s+0x([0-9A-Fa-f]{2})\b", re.I)


def _c_args(s: str, start: int) -> list[str] | None:
    """Split the top-level comma-separated arguments of the call whose '(' is at s[start]."""
    depth, cur, args = 0, "", []
    for ch in s[start:]:
        if ch == "(":
            depth += 1
            if depth == 1:
                continue
        elif ch == ")":
            depth -= 1
            if depth == 0:
                args.append(cur.strip())
                return args
        if ch == "," and depth == 1:
            args.append(cur.strip())
            cur = ""
        else:
            cur += ch
    return None


def _c_value(expr: str, defs: dict[str, str], arrays: dict[str, int]) -> int | None:
    """Evaluate a register/length argument: literal, #define/enum name, sizeof(array), or simple +."""
    expr = re.sub(r"\((?:u?int\d+_t|unsigned|int|size_t)\)", "", expr).strip().strip("()").strip()
    m = re.fullmatch(r"sizeof\s*\(?\s*(\w+)\s*\)?", expr)
    if m:
        return arrays.get(m.group(1))
    if "+" in expr:
        parts = [_c_value(x, defs, arrays) for x in expr.split("+")]
        return None if None in parts else sum(parts)
    for _ in range(4):
        if expr in defs:
            expr = defs[expr].strip().strip("()").strip()
    try:
        return int(re.sub(r"[uUlL]+$", "", expr), 0)
    except ValueError:
        return None


def _register_reads(code: str, header: str = "") -> list[tuple[int, int]]:
    """(start register, byte count) of every bus read in `code` whose arguments resolve.

    Follows one level of wrapper (static int rd(addr, reg, buf) { return hal_i2c_read(addr, reg, buf, 1); })."""
    src = header + "\n" + code
    defs = dict(re.findall(r"#define\s+(\w+)\s+([^\n/]+)", src))
    # identifiers only: a comment "// 0xA1 - 0x88 = 19, so buf1[19]" made 0x88 resolve to 19
    defs.update(re.findall(r"\b([A-Za-z_]\w*)\s*=\s*(0x[0-9A-Fa-f]+|\d+)\s*[,}]", src))
    arrays = {n: int(v, 0) for n, v in re.findall(r"\b(\w+)\s*\[\s*(0x[0-9A-Fa-f]+|\d+)\s*\]", code)}
    reads: list[tuple[int, int]] = []
    # wrappers: function name -> (param index of reg or literal, param index of len or literal)
    wrappers: dict[str, tuple[int | str, int | str]] = {}
    for m in re.finditer(r"\b(\w+)\s*\(([^()]*)\)\s*\{", code):
        name = m.group(1)
        if name in ("if", "for", "while", "switch"):
            continue
        params = [re.findall(r"\w+", x)[-1] for x in m.group(2).split(",") if re.findall(r"\w+", x)]
        depth, k = 1, m.end()
        while k < len(code) and depth:
            depth += {"{": 1, "}": -1}.get(code[k], 0)
            k += 1
        body = code[m.end():k]
        for c in re.finditer(r"hal_(?:i2c|spi)_read\s*(?=\()", body):
            a = _c_args(body, c.end())
            if not a or len(a) < 3:
                continue
            reg, ln = a[-3], a[-1]
            if reg in params:  # only functions that forward their own argument as the register
                wrappers[name] = (params.index(reg), params.index(ln) if ln in params else ln)
    for c in re.finditer(r"\b(hal_(?:i2c|spi)_read|\w+)\s*(?=\()", code):
        name = c.group(1)
        if name.startswith("hal_") and name.endswith("_read"):
            a = _c_args(code, c.end())
            if a and len(a) >= 3:
                reg, ln = a[-3], a[-1]
            else:
                continue
        elif name in wrappers:
            a = _c_args(code, c.end())
            if a is None:
                continue
            ri, li = wrappers[name]
            if (isinstance(ri, int) and ri >= len(a)) or (isinstance(li, int) and li >= len(a)):
                continue  # this is the wrapper definition itself or a mismatched call
            reg = a[ri] if isinstance(ri, int) else ri
            ln = a[li] if isinstance(li, int) else li
        else:
            continue
        r, n = _c_value(reg, defs, arrays), _c_value(ln, defs, arrays)
        if r is not None and n is not None and 0 < n <= 256:
            reads.append((r, n))
    return sorted(set(reads))


_C_SIZES = {"uint8_t": 1, "int8_t": 1, "char": 1, "uint16_t": 2, "int16_t": 2, "short": 2,
            "uint32_t": 4, "int32_t": 4, "int": 4, "long": 8, "uint64_t": 8, "int64_t": 8}


def _decl_size(name: str, src: str) -> int | None:
    """Byte size of variable/member `name` from its declaration in `src` (None if not found)."""
    types = "|".join(sorted(_C_SIZES, key=len, reverse=True))
    m = re.search(rf"\b({types})\s+(?:[\w\s,]*?,\s*)?\**\s*{re.escape(name)}\s*[,;=)\[]", src)
    return _C_SIZES[m.group(1)] if m else None


def _short_read_hints(test_output: str, code: str, component: str, header: str = "") -> str:
    """Flag 1-byte bus reads whose destination is wider than one byte.

    qwen3:4b read every 16-bit BME280 trimming word as rd(addr, reg, (uint8_t *)&word) and the
    8 data registers as rd(addr, reg, buf8): the helper reads ONE register, so only the low byte
    was filled (got 69, want 28485 = 0x6F45) and the 'one burst' check failed, for 8 attempts.

    A read into a local array also gets the exact call that fills what the driver uses of it
    (same arguments + the count of bytes indexed before the buffer is read again):
    bme280-20261115-013255 (mac) was told "make ONE call hal_i2c_read(dev_addr, first_reg,
    buf, N)" at all 7 fix turns and answered each time with rd(addr, reg, buf) into buf[26],
    buf2[9], buf3[7] (dig_T got 17664 = 0x4500 five times): it resized the arrays, never
    changed the call."""
    if "FAIL" not in test_output or test_output.startswith("COMPILATION FAILED"):
        return ""
    no_attr = lambda c: re.sub(r"__attribute__\s*\(\(.*?\)\)\s*", "", c)
    code = no_attr(code)
    src = no_attr(_inject_helpers(code, component))
    # 1-byte readers: function name -> (buffer parameter index, parameter count, HAL function,
    # thin: it passes its own parameters in order, so reader(args) == HAL(args, 1))
    readers: dict[str, tuple[int, int, str, bool]] = {}
    for name, body in _func_defs(src).items():
        head = body.split("{", 1)[0]
        params = [re.findall(r"\w+", x)[-1] for x in head[head.find("(") + 1:].split(",")
                  if re.findall(r"\w+", x)]
        for c in re.finditer(r"\b(hal_(?:i2c|spi)_read)\s*(?=\()", body):
            a = _c_args(body, c.end())
            buf = re.sub(r"^\([\w\s]+\*\s*\)\s*", "", a[-2]) if a and len(a) >= 3 else ""
            if a and len(a) >= 3 and a[-1] == "1" and buf in params:
                readers[name] = (params.index(buf), len(params), c.group(1), a[:-2] + [buf] == params)
    hal = next((r[2] for r in readers.values()), "hal_spi_read" if BUS.get(component) == "SPI"
               else "hal_i2c_read")
    hits, arr_hits = [], []   # whole-buffer reads first: they also break 'one burst' checks
    for fname, body in _func_defs(code).items():
        arrays = {n: int(v, 0) for n, v in re.findall(
            r"\b(?:u?int8_t|(?:unsigned\s+)?char)\s+(\w+)\s*\[\s*(0x[0-9A-Fa-f]+|\d+)\s*\]", body)}
        # calls: (call text, buffer, offset in body, the HAL call without its length or "")
        calls, multi = [], set()   # multi: buffers also filled by a multi-byte or offset read
        for c in re.finditer(r"\b(\w+)\s*(?=\()", body):
            name, a = c.group(1), _c_args(body, c.end())
            if not a or name == fname:
                continue
            if name in readers and readers[name][1] == len(a):
                buf = a[readers[name][0]]
                wide = f"{readers[name][2]}({', '.join(a)}, " if readers[name][3] else ""
            elif name.startswith("hal_") and name.endswith("_read") and len(a) >= 3:
                buf = a[-2]
                if a[-1] != "1":
                    multi.add(buf)
                    continue
                wide = f"{name}({', '.join(a[:-1])}, "
            else:
                continue
            multi.update(x for t in re.findall(r"&\s*(\w+)\s*\[\s*[^0\s]|\b(\w+)\s*\+", buf) for x in t if x)
            calls.append((f"{name}({', '.join(a)})", buf, c.start(), wide))
        for call, buf, pos, wide in calls:
            m = re.fullmatch(r"\(\s*(?:const\s+)?(?:uint8_t|unsigned\s+char|char)\s*\*\s*\)\s*&\s*\(?([\w.\->]+)\)?", buf)
            if m:
                var = re.findall(r"\w+", m.group(1))[-1]
                size = _decl_size(var, body) or _decl_size(var, header)
                if size != 1:
                    hits.append(f"- `{call}`: {var} is "
                                + (f"{size} bytes wide" if size else "wider than one byte")
                                + "; only its first byte is read.")
            elif arrays.get(buf, 1) > 1 and buf not in multi:
                rest = f"{buf}[1]" if arrays[buf] == 2 else f"{buf}[1..{arrays[buf] - 1}]"
                # bytes of buf the driver indexes before its next read into the same buffer
                end = min((p for _, b, p, _ in calls if b == buf and p > pos), default=len(body))
                used = [int(i, 0) for i in re.findall(
                    rf"\b{re.escape(buf)}\s*\[\s*(0[xX][0-9A-Fa-f]+|\d+)\s*\]", body[pos:end])]
                n = min(max(used) + 1, arrays[buf]) if used else arrays[buf]
                arr_hits.append(f"- `{call}`: {buf} has {arrays[buf]} bytes; only {buf}[0] is read, "
                                f"{rest} keep garbage."
                                + (f" Replace it by `{wide}{n})` (fills {buf}[0..{n - 1}])."
                                   if wide and n > 1 else ""))
    hits = list(dict.fromkeys(arr_hits + hits))
    if not hits:
        return ""
    who = ", ".join(f"{n}()" for n in readers) or f"{hal}(..., 1)"
    first = "first_reg, buf, N" if "spi" in hal else "dev_addr, first_reg, buf, N"
    return ("ONE-BYTE READS INTO WIDER DESTINATIONS: " + who + " reads exactly ONE register "
            f"(length 1 passed to {hal}), so:\n" + "\n".join(hits[:6])
            + (f"\n- ... and {len(hits) - 6} more like these." if len(hits) > 6 else "")
            + f"\nTo read N consecutive registers make ONE call {hal}({first}) into a uint8_t "
              "buf[N], then build each value from its bytes (byte order: see the datasheet "
              "register table).\n")


def _register_coverage_hints(test_output: str, code: str, header: str = "") -> str:
    """Tell the model which registers named by failing checks its code never reads.

    Generic: any FAIL line quoting register addresses (0xNN) is checked against the bus reads the
    code performs; a 'X..Y in ONE burst' requirement is checked against a single read."""
    fails = _FAIL_RE.findall(test_output)
    if not fails:
        return ""
    reads = _register_reads(code, header)
    covered = lambda a: any(r <= a < r + n for r, n in reads)
    span = ", ".join(f"0x{r:02X}..0x{r + n - 1:02X} ({n} B)" for r, n in reads) or "none found"
    notes: list[str] = []
    seen: set[int] = set()
    for line in fails:
        burst = re.search(r"0x([0-9A-Fa-f]{2})\s*\.\.\s*0x([0-9A-Fa-f]{2})[^\n]*\b(?:ONE|one|single|burst)\b", line)
        if burst:
            lo, hi = int(burst.group(1), 16), int(burst.group(2), 16)
            if not any(r <= lo and hi < r + n for r, n in reads):
                near = [f"0x{r:02X}+{n}" for r, n in reads if r <= hi and lo < r + n]
                notes.append(f"- The check needs registers 0x{lo:02X}..0x{hi:02X} in ONE read call: "
                             f"start at 0x{lo:02X} with length {hi - lo + 1}"
                             + (f" (your read(s) touching that range: {', '.join(near)})." if near else
                                " (no read of yours touches that range)."))
            continue
        for h in _HEXADDR.findall(line):
            a = int(h, 16)
            if a in seen or not reads:
                continue
            seen.add(a)
            if not covered(a):
                notes.append(f"- Register 0x{a:02X} (needed by: {line.strip()[5:90]}) is not inside any of these reads.")
    if not notes:
        return ""
    return ("REGISTER COVERAGE (from your code's bus reads: " + span + "):\n"
            + "\n".join(dict.fromkeys(notes)) + "\nAdd or extend a read so these registers are actually fetched.\n")


_QUANTITY_WORDS = re.compile(r"\b(temperature|pressure|humidity|t_fine|frequency|rssi|snr|power|"
                             r"current|voltage|altitude|compensat\w*|conversion)\b", re.I)
_CRASH_FN = re.compile(r"^Your driver crashed in (\w+)\(\)", re.M)


_LAYOUT_ROW = re.compile(r"(0x[0-9A-Fa-f]{2}(?:\[\d:\d\])?(?:\s*/\s*0x[0-9A-Fa-f]{2}(?:\[\d:\d\])?)?)\s*\n"
                         r"\s*([A-Za-z_]\w*)\s*([^\n]*)\n\s*((?:un)?signed (?:short|char)|u?int\d+_t)")


def _layout_table(component: str, cfg: Config | None) -> tuple[dict | None, list]:
    """The datasheet page with the largest register->field table (>= 4 rows), and its rows
    (address text, field, bits, C type)."""
    if cfg is None:
        return None, []
    try:
        pages = json.loads((cfg.path("data_dir") / "pages" / f"{component}.json").read_text())
    except (OSError, ValueError):
        return None, []
    best, rows = None, []
    for i, pg in enumerate(pages):
        if "appendix" in (pg.get("section") or "").lower():
            continue
        text = pg["text"] + "\n" + (pages[i + 1]["text"][:400] if i + 1 < len(pages) else "")
        r = _LAYOUT_ROW.findall(text)
        if len(r) >= 4 and len(r) > len(rows):
            best, rows = pg, r
    return best, rows


def _layout_hints(test_output: str, code: str, component: str, cfg: Config | None) -> str:
    """Quote the datasheet's register->field table when fields stored in it come out wrong.

    qwen3:14b read the BME280 trimming words as ONE 32-byte burst from 0x88 (they are two
    blocks, 0x88..0xA1 and 0xE1..0xE7), enlarged the buffer by one byte per attempt to dodge
    ASan (4 attempts) and combined MSB-first. Generic: the table rows are parsed from the
    page that lists the failing field names; contiguous addresses become burst reads."""
    best, rows = _layout_table(component, cfg)
    if not best:
        return ""
    bad = set()
    for l in _FAIL_RE.findall(test_output):
        bad |= set(re.findall(r"\b([A-Za-z_]\w*?\d*)\b", l))
    src = code.splitlines()
    for ln in re.findall(r"\.c:(\d+):\d+: runtime error: index \d+ out of bounds", test_output):
        if 0 < int(ln) <= len(src):
            bad |= set(re.findall(r"\b[A-Za-z_]\w*\b", src[int(ln) - 1]))
    names = {f for _, f, _, _ in rows}
    hit = {b for b in bad if b in names} | {f for f in names
                                            if any(b and f.startswith(b) for b in bad if re.match(r"\w+_[A-Z]$", b))}
    if not hit:
        return ""
    addrs = sorted({int(a, 16) for a0, *_ in rows for a in re.findall(r"0x([0-9A-Fa-f]{2})", a0)})
    blocks, s = [], addrs[0]
    for a, b in zip(addrs, addrs[1:] + [None]):
        if b is None or b - a > 2:
            blocks.append((s, a))
            s = b
    # Only the rows of the wrong fields when they are a minority: the full table cost 1.4k chars
    # and, under the context budget, pushed the REFERENCE FORMULAS listing out of every
    # feedback of bme280-20261113-165431 (mac, attempts 3-7: only dig_H1/H4/H5 wrong, the
    # 15 right rows quoted again each time; formulas never shown, t_fine 0 until the end).
    shown = [r for r in rows if r[1] in hit] if 2 * len(hit) < len(rows) else rows
    table = "\n".join(f"{a.replace(chr(10), ' ')}  {f} {bits.strip()}  ({t})" for a, f, bits, t in shown)
    return (f"REGISTER LAYOUT of {', '.join(sorted(hit)[:6])} (wrong in your driver) - datasheet "
            f"[{component} p. {best['number']} - {best.get('section', '')}"
            # after a [CRASH] the checks never ran: mac bme280-20261113-174734 attempt 8 was told
            # "your other 17 fields are right" while 11 of them were byte-swapped or never read
            + ((", only the rows of the field on the crashing line" if "[CRASH]" in test_output else
                f", only the rows of your wrong fields; your other {len(rows) - len(shown)} fields are right")
               if len(shown) < len(rows) else "")
            + f"]:\n```\n{table}\n```\n"
            + ("These addresses are NOT one contiguous block: read " if len(blocks) > 1 else "Read ")
            + " and ".join(f"0x{a:02X}..0x{b:02X} ({b - a + 1} bytes)" for a, b in blocks)
            + (" as separate burst reads into separate buffers" if len(blocks) > 1 else " in one burst read")
            + ", then take the field at register R "
              "from buf[R - start_of_its_block]. '[7:0] / [15:8]' means LSB at the lower address: "
              "word = buf[i] | (buf[i+1] << 8); cast to the listed signed/unsigned type.\n"
            # "dig_H2/H3: got 0 0 ..." names only dig_H2 as a token; catch the suffixed fields
            # too, so a dropped dig_H3 statement is reported next to dig_H2.
            + _index_map_hints(code, rows, component,
                               hit | {f for f in names for b in bad
                                      if len(b) >= 2 and f.endswith(b)}))


# rd(), hal_*_read() and the driver's own one-level wrappers (read_block, read_bytes, ...);
# the length may be `sizeof(buf)`: every out-of-bounds record of campaign #4 read its
# calibration block with `sizeof calib_data`, and the map below then never appeared
_BUS_FILL = re.compile(r"\b(?:rd|\w*[Rr]ead\w*)\s*\(\s*[^,()]+,\s*(\w+)\s*,\s*"
                       r"(&\s*)?(\w+)(?:\s*\[\s*(\d+)\s*\])?\s*"
                       r"(?:,\s*(\d+|sizeof\s*\(\s*\w+\s*\)|sizeof\s+\w+)\s*)?\)")
_FIELD_SET = re.compile(r"(?:->|\.)\s*(\w+)\s*=(?!=)([^;]*);")
_BYTE_ARRAY = re.compile(r"\b(?:u?int8_t|(?:unsigned\s+|signed\s+)?char)\s+(\w+)\s*\[\s*(\d+)\s*\]")


def _reg_consts(code: str, component: str) -> dict[str, int]:
    """#define NAME value from the component header and the driver (register addresses)."""
    hdr = ROOT / f"specs/{component}.h"
    text = (hdr.read_text() if component and hdr.exists() else "") + "\n" + code
    return {k: int(v, 0) for k, v in re.findall(
        r"^\s*#\s*define\s+(\w+)\s+\(?\s*(0x[0-9A-Fa-f]+|\d+)\s*\)?", text, re.M)}


def _buffer_regs(body: str, consts: dict[str, int],
                 reuse: bool = False) -> tuple[dict[str, dict[int, int]], dict[str, int]]:
    """For each buffer the bus reads in a function body fill: index -> register it holds, and
    the buffer's filled size. Buffers filled from two different registers at one index are
    left out, unless `reuse`: then the reads apply in source order and a later one overwrites
    the bytes it covers, as in C (pass the body up to the statement being explained)."""
    regs: dict[str, dict[int, int]] = {}
    sizes: dict[str, int] = {}
    clash = set()
    declared = {n: int(v) for n, v in _BYTE_ARRAY.findall(body)}
    for m in _BUS_FILL.finditer(body):
        reg, amp, var, off, n = m.groups()
        base = int(reg, 0) if re.fullmatch(r"0x[0-9A-Fa-f]+|\d+", reg) else consts.get(reg)
        if base is None:
            continue
        if n and n.startswith("sizeof"):   # sizeof(buf): the declared element count of buf
            name = re.search(r"(\w+)\s*\)?$", n).group(1)
            if name not in declared:
                continue
            n = declared[name]
        off, n = int(off or 0), int(n or 1)
        slot = regs.setdefault(var, {})
        for k in range(n):
            if off + k in slot and slot[off + k] != base + k and not reuse:
                clash.add(var)
            slot[off + k] = base + k
        sizes[var] = max(sizes.get(var, 0), off + n)
    for var in clash:
        regs.pop(var)
    return regs, sizes


def _buffer_spans(var: str, slot: dict[int, int]) -> str:
    """What a buffer holds, as register ranges: 'buf = 0x88..0xA1', or one indexed range per
    read still visible in it when it was refilled ('buf[0..9] = 0x8E..0x97, buf[10..25] = ...')."""
    runs: list[list[int]] = []   # [first index, last index]
    for i in sorted(slot):
        if runs and i == runs[-1][1] + 1 and slot[i] == slot[i - 1] + 1:
            runs[-1][1] = i
        else:
            runs.append([i, i])
    rng = lambda a, b, f: f.format(a) + ("" if a == b else ".." + f.format(b))
    if len(runs) == 1:
        return f"{var} = " + rng(slot[runs[0][0]], slot[runs[0][1]], "0x{:02X}")
    return ", ".join(f"{var}[{rng(a, b, '{}')}] = " + rng(slot[a], slot[b], "0x{:02X}") for a, b in runs)


_MAP_EXPLAINED = 3   # wrong-register notes of _index_map_hints written out in full
_BUF_REF = re.compile(r"\b(\w+)\b(?:\s*\[\s*([^\[\]]+?)\s*\])?")


def _const_index(expr: str) -> int | None:
    """Value of an array index made of integer literals, + and - ('0xA1 - 0x88' -> 25);
    an empty index (plain variable) is 0; None when it uses variables."""
    expr = (expr or "0").replace(" ", "")
    if not re.fullmatch(r"[-+]?(?:0[xX][0-9A-Fa-f]+|\d+)(?:[-+](?:0[xX][0-9A-Fa-f]+|\d+))*", expr):
        return None
    return sum(int(t, 0) * (-1 if sg == "-" else 1)
               for sg, t in re.findall(r"([-+]?)(0[xX][0-9A-Fa-f]+|\d+)", expr))


def _index_map_hints(code: str, rows: list, component: str, wrong: set | None = None) -> str:
    """The layout table plus 'buf[R - start]' was not enough: qwen3:4b kept taking fields
    from the wrong bytes (pc1050ti bme280-20261113-103323 attempts 4-7: dig_H1 = buf1[24],
    which is register 0xA0, after reading 0x88..0xA1; attempts 1 and 8 indexed buf[26] of
    a 26-byte read for a field at 0xE1). For each table field the driver assembles from a
    buffer its own bus reads filled, say which register every byte it uses really holds.

    A field named in `wrong` that the code never assigns at all gets its own note: mac
    bme280-20261115-114709 attempts 6-7 dropped the dig_H2/dig_H3 statements from
    bme280_init ("got 0 0 want 362 0" for three attempts) and no statement-based note
    could fire - there was no statement to map.

    The map follows the reads in source order: mac bme280-20261113-220058 refilled ONE buf
    from 0x88 (26 B), 0x8E (10 B) and 0xE1 (7 B) and took dig_P6..P9 from buf[10..17] of the
    10-byte read (attempts 3 and 7, its best ones); the reused buffer made the map vanish,
    so the same MSB-first words and stale bytes came back until attempt 8."""
    consts = _reg_consts(code, component)
    want = {f: {int(a, 16) for a in re.findall(r"0x([0-9A-Fa-f]{2})", a0)} for a0, f, _, _ in rows}
    layout = {f: (a0, bits, t) for a0, f, bits, t in rows}
    notes, explained = [], 0   # explained: wrong-register notes written out in full so far
    # Collect (priority, note) so fields currently failing (in `wrong`) appear first and survive clipping
    raw_notes: list[tuple[int, str]] = []
    for body in _func_defs(code).values():
        for m in _FIELD_SET.finditer(body):
            field, rhs = m.groups()
            if field not in want:
                continue
            # the buffers as they are AT this statement: one buffer refilled by several reads
            # used to be skipped as ambiguous, which silenced the whole map
            regs, sizes = _buffer_regs(body[:m.start()], consts, reuse=True)
            used = [(v, _const_index(i)) for v, i in _BUF_REF.findall(rhs) if v in regs]
            if not used or None in (i for _, i in used):
                continue
            got = {regs[v].get(i) for v, i in used}
            if got == want[field]:
                note = _bit_order_note(field, rhs, regs, layout[field])
                if note:
                    # bit-order notes are lower priority than wrong-register notes
                    raw_notes.append((1 if wrong and field in wrong else 0, note))
                continue
            parts = []
            for v, i in dict.fromkeys(used):
                r = regs[v].get(i)
                ref = f"{v}[{i}]" if sizes[v] > 1 or i else v
                parts.append(f"{ref} = register 0x{r:02X}" if r is not None else
                             f"{ref} = nothing (never read into)")
            spans = ", ".join(_buffer_spans(v, regs[v]) for v in dict.fromkeys(v for v, _ in used))
            # Where the table's registers really are: "The table puts dig_H1 at 0xA1" alone
            # left qwen3:4b guessing the index for 5 attempts (pc1050ti bme280-20261113-174734:
            # buf2[0], then buf1[0x8A - 0x88], while its own buf1 read covered 0xA1 at [25]).
            home, held = [], {}   # held: register -> the driver's own name for its byte
            for a in sorted(want[field]):
                at = sorted(((v != used[0][0], v, k) for v, ks in regs.items()
                             for k, r in ks.items() if r == a))
                if at:
                    _, v, k = at[0]
                    held[a] = f"{v}[{k}]" if sizes[v] > 1 or k else v
                home.append(f"0x{a:02X} = {at[0][1]}[{at[0][2]}]" if at else
                            f"0x{a:02X} = not fetched by any of your reads (extend or add a read)")
            # The bytes alone were not enough either: told "0x8E = buf1[6], 0x8F = buf1[7]", mac
            # bme280-20261114-022351 wrote dig_P1..P9 = (buf1[6] << 8) | buf1[5] (attempts 5-6),
            # then (buf1[6] << 8) | buf1[7] (attempts 7-8): right bytes at last, MSB-first, and
            # the rewrite of _bit_order_note only came after attempt 7 ("dig_P1..P9 mismatch"
            # from attempt 2 to the end). Give that expression now, from the same table row.
            lay = _layout_parts(layout[field])
            fix = (f" Write: {field} = {_field_expr(lay, layout[field][2], held)};"
                   if lay and {r for r, *_ in lay} == set(held) else "")
            said = f"- {field} = {' '.join(rhs.split())[:90]}; uses {'; '.join(parts)}"
            prio = 2 if wrong and field in wrong else 1
            if fix and explained >= _MAP_EXPLAINED:
                # same finding, same fix as the notes above: only what differs, so that EVERY
                # wrong statement gets its line (see the return below)
                raw_notes.append((prio, f"{said}, the table puts it at {', '.join(home)}.{fix}"))
                continue
            explained += 1
            raw_notes.append((prio, f"{said} (your reads: {spans}). The table puts {field} at "
                         + " / ".join(f"0x{a:02X}" for a in sorted(want[field]))
                         + f"; in your buffers: {', '.join(home)}.{fix}"))
    # Sort by priority (highest first) so failing fields survive feedback clipping
    raw_notes.sort(key=lambda x: -x[0])
    notes = [n for _, n in raw_notes]
    if wrong:
        assigned = {f for f, _ in _FIELD_SET.findall(code)}
        allregs: dict[str, dict[int, int]] = {}
        sizes: dict[str, int] = {}
        for body in _func_defs(code).values():
            r, s = _buffer_regs(body, consts, reuse=True)
            for v, slot in r.items():
                allregs.setdefault(v, {}).update(slot)
                sizes[v] = s.get(v, sizes.get(v, 1))
        for field in sorted(f for f in wrong if f in want and f not in assigned):
            home, held = [], {}
            for a in sorted(want[field]):
                at = sorted((v, k) for v, ks in allregs.items() for k, rr in ks.items() if rr == a)
                if at:
                    v, k = at[0]
                    held[a] = f"{v}[{k}]" if sizes.get(v, 1) > 1 or k else v
                    home.append(f"0x{a:02X} = {held[a]}")
                else:
                    home.append(f"0x{a:02X} = not fetched by any of your reads (extend or add a read)")
            lay = _layout_parts(layout[field])
            fix = (f" Write: {field} = {_field_expr(lay, layout[field][2], held)};"
                   if lay and {r for r, *_ in lay} == set(held) else "")
            notes.append(f"- {field}: your driver NEVER assigns it (no `-> {field} =` anywhere), "
                         "so it keeps its initial value 0. The table puts " + field + " at "
                         + " / ".join(f"0x{a:02X}" for a in sorted(want[field]))
                         + f"; in your buffers: {', '.join(home)}.{fix}")
    if not notes:
        return ""
    # WRONG_MARK: every line names a wrong statement of the driver, so _fit_feedback drops this
    # section last. Unmarked it went first as plain prose: replayed on mac
    # bme280-20261113-232148 attempts 3 and 7 (11k chars of feedback for a 6.7k budget), the
    # map was omitted both times and the model never saw which bytes its words were built from.
    # No cap on the notes (at most one per assignment of a table field): the first 12 only
    # were listed, and mac bme280-20261115-112420 attempt 5 had 15 wrong statements. The
    # model applied the 12 `Write:` lines verbatim at attempt 6; dig_H4/H5/H6, the 3 left
    # out, were first shown after attempt 7 and mistyped at attempt 8, the last one (6/8).
    return ("YOUR BYTE -> REGISTER MAP (from your own read calls; buf[k] holds register start + k). "
            f"Each statement below is in your driver {WRONG_MARK}:\n"
            + "\n".join(dict.fromkeys(notes))
            + "\nFix each listed field so it uses exactly the bytes of the table's registers.\n")


def _layout_blocks(rows: list) -> list[tuple[int, int]]:
    """Contiguous register blocks of a layout table (gaps of more than 2 registers split)."""
    addrs = sorted({int(a, 16) for a0, *_ in rows for a in re.findall(r"0x([0-9A-Fa-f]{2})", a0)})
    blocks, s = [], addrs[0] if addrs else None
    for a, b in zip(addrs, addrs[1:] + [None]):
        if b is None or b - a > 2:
            blocks.append((s, a))
            s = b
    return blocks


def _oob_map(line: str, body: str, idx: int, size: int, component: str, code: str,
             rows: list) -> tuple[str, bool]:
    """For an out-of-bounds index on `line` (in function text `body`, up to that line): the
    register each byte of the overrun buffer holds, and for a layout-table field assigned on
    the line, the (buffer, index) that holds its register. The flag is True when the right
    fix is to read the field's whole datasheet block (the read starts there, stops short)."""
    consts = _reg_consts(code, component)
    regs, sizes = _buffer_regs(body, consts, reuse=True)
    refs = [(v, _const_index(i)) for v, i in _BUF_REF.findall(line.split("=", 1)[-1]) if i]
    cand = [v for v, i in refs if v in regs and i == idx] or [v for v, _ in refs if v in regs]
    out = []
    if cand:
        v = cand[0]
        slot = regs[v]
        start = slot.get(0)
        if start is not None and all(slot.get(k) == start + k for k in range(sizes[v])):
            out.append(f"  `{v}` is filled by your read of {sizes[v]} bytes starting at register "
                       f"0x{start:02X}: {v}[i] = register 0x{start:02X}+i ({v}[0] = 0x{start:02X} .. "
                       f"{v}[{sizes[v] - 1}] = 0x{start + sizes[v] - 1:02X}). {v}[{idx}] would be "
                       f"register 0x{start + idx:02X}, which that read does not fetch.")
        else:
            out.append(f"  your reads fill {_buffer_spans(v, slot)}; {v}[{idx}] is not filled by any read.")
    fm = _FIELD_SET.search(line)
    want = {f: sorted(int(a, 16) for a in re.findall(r"0x([0-9A-Fa-f]{2})", a0)) for a0, f, _, _ in rows}
    if fm and fm.group(1) in want:
        field, places, missing = fm.group(1), [], []
        for a in want[field]:
            at = sorted((v != (cand[0] if cand else None), v, k)
                        for v, ks in regs.items() for k, r in ks.items() if r == a)
            if at:
                places.append(f"register 0x{a:02X} = {at[0][1]}[{at[0][2]}]")
            else:
                missing.append(a)
                places.append(f"register 0x{a:02X} = not fetched by any of your reads")
        out.append(f"  The datasheet table puts {field} at "
                   + " / ".join(f"0x{a:02X}" for a in want[field]) + f": {', '.join(places)}.")
        if missing:
            blk = next(((s, e) for s, e in _layout_blocks(rows) if s <= missing[0] <= e), None)
            if blk and cand and regs[cand[0]].get(0) == blk[0]:
                out.append(f"  `{cand[0]}` starts at the first register of the datasheet block "
                           f"0x{blk[0]:02X}..0x{blk[1]:02X} but stops short: read that whole block "
                           f"({blk[1] - blk[0] + 1} bytes, declare `{cand[0]}` with {blk[1] - blk[0] + 1} "
                           f"elements) - the datasheet length, not one more byte per crash - and take "
                           f"0x{missing[0]:02X} from {cand[0]}[{missing[0] - blk[0]}].")
                return "\n".join(out), True
            out.append("  Add a separate read for it" + (
                f": the datasheet block 0x{blk[0]:02X}..0x{blk[1]:02X} ({blk[1] - blk[0] + 1} bytes) into "
                f"its own buffer, indexed from 0 (buf[i] = register 0x{blk[0]:02X}+i)." if blk else "."))
        else:
            out.append(f"  Use exactly those elements for {field}.")
    return "\n".join(out), False


def _bounds_hints(test_output: str, code: str, component: str = "", cfg: Config | None = None) -> str:
    """Spell out a sanitizer out-of-bounds report: quote the offending line, give the
    register each byte of the buffer holds and, for a field of the datasheet's layout
    table, where its register really is. The raw UBSan line alone was ignored by an 8B
    model (it resent the same 24-byte burst read indexed up to [32] three times); the old
    "enlarge the buffer AND the read length" was followed one byte per crash in campaign
    #4 (dig_H3 = calib_data[25] of the 25-byte 0x88 read -> [26] -> [27], dig_H6 =
    calib2[7] of the 7-byte 0xE1 read, though 0xE7 already was calib2[6])."""
    lines = code.splitlines()
    rows = _layout_table(component, cfg)[1] if component else []
    funcs = [(code.find(t), t) for t in _func_defs(code).values()]
    found = re.findall(r"\.c:(\d+):\d+: runtime error: index (\d+) out of bounds for type "
                       r"'([^'\[]+)\[(\d+)\]'", test_output)
    for fn, ln in re.findall(r"^Your driver crashed in (\w+)\(\) at \w+\.c:(\d+)", test_output, re.M):
        src = lines[int(ln) - 1] if 0 < int(ln) <= len(lines) else ""
        body = _func_defs(code).get(fn, "")
        sizes = {n: int(v) for n, v in _ARRAY_DECL.findall(body)}
        for v, i in _BUF_REF.findall(src):
            k = _const_index(i) if i else None
            if v in sizes and k is not None and k >= sizes[v]:
                found.append((ln, str(k), "array", str(sizes[v])))
                break
    seen, hints = set(), []
    for ln, idx, typ, size in found:
        if ln in seen:
            continue
        seen.add(ln)
        no = int(ln)
        src = lines[no - 1].strip() if 0 < no <= len(lines) else ""
        h = (f"- Line {ln}: `{src}` uses index {idx} of an array of only {size} elements "
             f"(valid indexes 0..{int(size) - 1}).")
        pos = sum(len(l) + 1 for l in lines[:no - 1])
        body = next((t for s, t in funcs if s <= pos < s + len(t)), "")
        if body:
            upto = body[:pos - code.find(body)]
            m, whole_block = _oob_map(src, upto, int(idx), int(size), component, code, rows)
            if m:
                h += "\n" + m
            if whole_block:
                hints.append(h)
                continue
        h += (f"\n  Do NOT enlarge the buffer to make index {idx} valid: compute the index from the "
              "register address (index = register - first register of that read), and fetch a "
              "register that no read covers with its own read.")
        hints.append(h)
    return ("OUT-OF-BOUNDS ACCESS (this is what crashed):\n" + "\n".join(hints[:3]) + "\n") if hints else ""


_RAW_ROW = re.compile(r"(0x[0-9A-Fa-f]{2})(?:[ \t]*\(bits?([\d, ]+)\))?[ \t]*\n\s*\w+\[\d+:\d+\][ \t]*\n\s*"
                      r"(?:Contains the )?([^\n]*?\b\w+\[(\d+):(\d+)\] of the raw)\s+(\w+)")
_ASSIGN = re.compile(r"(?<![\w>.\]])(\w+)\s*[|+]?=(?!=)\s*([^;{}]*);")


def _raw_rows(component: str, cfg: Config | None) -> dict[int, tuple[str, str, int, int]]:
    """Datasheet output-data register descriptions: register -> (description, quantity,
    raw value bit the register's lowest used bit lands on, that lowest register bit),
    e.g. 0xF9 (bit 7, 6, 5, 4) 'XLSB part up[3:0] of the raw pressure' -> (.., 'pressure', 0, 4)."""
    if cfg is None:
        return {}
    try:
        pages = json.loads((cfg.path("data_dir") / "pages" / f"{component}.json").read_text())
    except (OSError, ValueError):
        return {}
    rows: dict[int, tuple[str, str, int, int]] = {}
    for pg in pages:
        if "appendix" in (pg.get("section") or "").lower():
            continue
        for addr, bits, desc, _hi, lo, qty in _RAW_ROW.findall(pg["text"]):
            reg_lo = min(int(b) for b in re.findall(r"\d", bits)) if bits else 0
            rows.setdefault(int(addr, 16), (f"{desc.strip()} {qty.lower()}", qty.lower(), int(lo), reg_lo))
    return rows if len(rows) >= 3 else {}


def _names_quantity(var: str, qty: str) -> bool:
    toks = [t for t in re.split(r"_|(?<=[a-z])(?=[A-Z])", var) if t]
    return any(t.lower() == qty[0] if len(t) == 1 else qty.startswith(t.lower()[:4]) and len(t) >= 3
               for t in toks)


def _raw_data_hints(test_output: str, code: str, component: str, cfg: Config | None) -> str:
    """Which raw-data registers each raw value of the driver is built from.

    qwen3:4b got the datasheet compensation code right but built the raw values from the
    wrong bytes of the 0xF7..0xFE burst: pc1050ti bme280-20261113-142556 attempts 6-8 took
    adc_T from buf[0..2] (0xF7..0xF9, the raw PRESSURE) and adc_P from buf[3..5], so t_fine
    stayed -66374 (want 104402) for three attempts; mac read 5 bytes from 0xFA and took
    'raw_press_lsb' from 0xFC. The feedback only showed wrong outputs. Generic: the register
    descriptions ('0xF7 ... MSB part up[19:12] of the raw pressure') come from the datasheet
    pages, the byte -> register map from the driver's own read calls."""
    fails = [l for l in _FAIL_RE.findall(test_output) if re.search(r"\bwant\b", l)]
    rows = _raw_rows(component, cfg) if fails else {}
    qtys = sorted({q for _, q, _, _ in rows.values()})
    if not rows or not any(q in l.lower() or "t_fine" in l for l in fails for q in qtys):
        return ""
    consts = _reg_consts(code, component)
    notes, read, wrong = [], set(), False
    where: dict[int, str] = {}
    for body in _func_defs(code).values():
        regs, sizes = _buffer_regs(body, consts)
        for v, slot in regs.items():
            for i, r in slot.items():
                if r in rows:
                    read.add(r)
                    where.setdefault(r, f"{v}[{i}]" if sizes[v] > 1 else v)
        for var, rhs in _ASSIGN.findall(body):
            used = [(v, int(i or 0)) for v, i in re.findall(r"\b(\w+)\b(?:\s*\[\s*(\d+)\s*\])?", rhs)
                    if v in regs and regs[v].get(int(i or 0)) in rows]
            if not used:
                continue
            parts, got = [], set()
            for v, i in dict.fromkeys(used):
                r = regs[v][i]
                got.add(rows[r][1])
                parts.append(f"{v}[{i}]" if sizes[v] > 1 or i else v)
                parts[-1] += f" = 0x{r:02X} ({rows[r][0]})"
            meant = [q for q in qtys if _names_quantity(var, q)]
            bad = len(meant) == 1 and meant[0] not in got
            wrong |= bad
            notes.append(f"- {var} = {' '.join(rhs.split())[:70]}: " + "; ".join(parts)
                         + (f"  {WRONG_MARK}: none of these bytes is the raw {meant[0]}" if bad else ""))
    unread = sorted(set(rows) - read)
    if not notes or not (wrong or unread):
        return ""
    lines = ["RAW DATA BYTES (datasheet output-data registers vs. the bytes your driver uses; "
             "buf[k] holds register start + k of its read):"]
    lines += [f"  0x{r:02X}{f' (bits {lo}..7)' if lo else ''}: {d}" for r, (d, _, _, lo) in sorted(rows.items())]
    lines += list(dict.fromkeys(notes))[:8]
    if unread:
        lines.append("Your reads never fill " + ", ".join(f"0x{r:02X}" for r in unread) + ".")
    def raw_expr(q: str, byte) -> str:
        terms = []
        for r in sorted((r for r in rows if rows[r][1] == q), key=lambda r: -rows[r][2]):
            _, _, raw_lo, reg_lo = rows[r]
            t = f"({byte(r)} >> {reg_lo})" if reg_lo else byte(r)
            terms.append(f"((int32_t){t} << {raw_lo})" if raw_lo else f"(int32_t){t}")
        return " | ".join(terms)

    missing = [q for q in qtys if any(r not in where for r in rows if rows[r][1] == q)]
    lines += [f"With your reads, the raw {q} = {raw_expr(q, where.get)};"
              for q in qtys if q not in missing]
    first, n = min(rows), len(rows)
    if missing and max(rows) - first + 1 == n:
        # The registers are not all read yet, so there is no expression to quote from the
        # driver's own bytes -- and that is the turn where the read gets rewritten. mac
        # bme280-20261115-103603 attempt 6 read one byte at 0xF7; the hint listed the
        # register table only, and attempt 7 came back with the burst read asked for but
        # adc_T from buf[0..2] (the raw pressure) and no >> 4 on the XLSB bytes, on the last
        # turn bme280_read got (7/8). Give the expressions for the one read that fills them.
        lines.append(f"After ONE read of {n} bytes starting at 0x{first:02X} into uint8_t buf[{n}] "
                     f"(buf[k] = register 0x{first:02X} + k):")
        lines += [f"  the raw {q} = {raw_expr(q, lambda r: f'buf[{r - first}]')};" for q in missing]
    return "\n".join(lines) + "\nBuild each raw value only from its own registers.\n"


_C_TYPES = {"signed short": "int16_t", "unsigned short": "uint16_t",
            "signed char": "int8_t", "unsigned char": "uint8_t"}


def _bit_span(mask: int) -> str:
    """The bits a byte mask keeps, as the datasheet writes them: 0x0F -> 'bits [3:0]'."""
    if not mask:
        return "no bit"
    hi, lo = mask.bit_length() - 1, (mask & -mask).bit_length() - 1
    return f"bits [{hi}:{lo}]" if mask == (1 << hi + 1) - (1 << lo) else f"the bits of mask 0x{mask:02X}"


def _layout_parts(layout: tuple[str, str, str]) -> list[tuple[int, int, int, int]]:
    """A layout row as (register, lowest register bit, width, lowest field bit) per register:
    '0xE5[7:4] / 0xE6', '[3:0] / [11:4]' -> [(0xE5, 4, 4, 0), (0xE6, 0, 8, 4)]; [] if unparsed."""
    addr_col, bits_col, _ = layout
    parts = []
    bits = [re.search(r"\[(\d+):(\d+)\]", b) for b in bits_col.split("/")]
    for k, a in enumerate(addr_col.split("/")):
        m = re.search(r"0x([0-9A-Fa-f]{2})(?:\[(\d):(\d)\])?", a)
        if not m:
            return []
        rhi, rlo = (int(m.group(2)), int(m.group(3))) if m.group(2) else (7, 0)
        b = bits[k] if k < len(bits) else None
        parts.append((int(m.group(1), 16), rlo, rhi - rlo + 1, int(b.group(2)) if b else 0))
    return parts


def _field_expr(parts: list[tuple[int, int, int, int]], ctype: str, refs: dict[int, str]) -> str:
    """The C expression the layout row implies, given the driver's own name for the byte of
    each register (refs: register -> 'buf[7]'), highest field bits first, cast to the row's type."""
    terms = []
    for reg, rlo, width, flo in sorted(parts, key=lambda p: -p[3]):
        term = refs[reg]
        if rlo:
            term = f"({term} >> {rlo})"
        if width < 8:
            term = f"({term} & 0x{(1 << width) - 1:X})"
        if flo:
            if ctype.startswith("signed") and width == 8 and flo + width < (16 if "short" in ctype else 8):
                # top byte of a narrower signed field: sign-extend (* not <<: no UB on negatives)
                term = f"((int8_t){term} * {1 << flo})"
            else:
                term = f"({term} << {flo})"
        terms.append(term)
    return f"({_C_TYPES.get(ctype, ctype)})({' | '.join(terms)})"


def _bit_order_note(field: str, rhs: str, regs: dict[str, dict[int, int]],
                    layout: tuple[str, str, str]) -> str:
    """The right registers, combined with the wrong shifts. qwen3:4b kept writing
    (buf[0] << 8) | buf[1] for LSB-first words (pc1050ti bme280-20261113-112436 attempts 6-8)
    and (h4_h << 8) | h4_l for a 12-bit nibble field (mac, same night), although the generic
    BYTE ORDER line and 'word = buf[i] | (buf[i+1] << 8)' were in every feedback. Compare
    the shift and mask the driver applies to each byte with the ones the table's bit ranges
    imply ('0x89 [15:8]' -> << 8, '0xE5[7:4] [3:0]' -> >> 4 & 0x0F) and spell out the
    expression in the driver's own variable names."""
    addr_col, bits_col, ctype = layout
    if "*" in rhs:
        return ""
    parts = _layout_parts(layout)
    if not parts:
        return ""
    refs = {}
    for m in _BUF_REF.finditer(rhs):
        v, i = m.group(1), _const_index(m.group(2))
        if v not in regs or i is None or regs[v].get(i) is None:
            continue
        reg = regs[v][i]
        if reg in refs:
            return ""   # same register used twice: not a plain combination
        t = re.match(r"\s*(?:>>\s*(\d+))?\s*(?:&\s*(0[xX][0-9A-Fa-f]+|\d+))?\s*\)*\s*(?:<<\s*(\d+))?",
                     rhs[m.end():])
        down = int(t.group(1) or 0)
        # the register bits this term keeps: '>> n' drops the low ones, '& mask' selects
        kept = ((int(t.group(2), 0) if t.group(2) else 0xFF) << down) & 0xFF & (0xFF << down)
        refs[reg] = (m.group(0).replace(" ", ""), int(t.group(3) or 0) - down, kept,
                     f"& {t.group(2)}" if t.group(2) and not down else "")
    if set(refs) != {r for r, *_ in parts}:
        return ""
    wrong, masks = False, []
    for reg, rlo, width, flo in sorted(parts, key=lambda p: -p[3]):
        ref, shift, kept, mask = refs[reg]
        need = flo - rlo
        # a mask keeping other bits than the table's is as wrong as a wrong shift: mac
        # bme280-20261114-000349 wrote dig_H4 = ((buf2[3] & 0x0F) << 4) | (buf2[4] & 0x0F) from
        # attempt 4 to 8 (0xE4 is a whole byte, [11:4]); the shifts matched, so no note came
        # and its searches about that field brought nothing ("dig_H4: got 57 want 313" x5)
        want = ((1 << width) - 1) << rlo
        wrong |= shift != need or kept != want
        if kept != want:
            # Name the faulty mask itself. Flagged with the rewrite alone, mac
            # bme280-20261114-013437 copied only the cast of 'Write: dig_H4 = ...' and kept its
            # '& 0x0F' on 0xE4 from attempt 4 to 8 (its comment: "0xE4[3:0]"; "dig_H4: got 57
            # want 313" x5): 'wrong bit positions' did not say which bits of which byte.
            masks.append(f"{ref} is register 0x{reg:02X}: the field takes its bits "
                         f"[{rlo + width - 1}:{rlo}]" + (" (the whole byte)" if width == 8 else "")
                         + f", your code keeps {'only ' if kept & want == kept else ''}"
                         + _bit_span(kept) + (f", so remove '{mask}'" if mask and width == 8 else ""))
    if not wrong:
        return ""
    return (f"- {field} = {' '.join(rhs.split())[:90]}: right registers, wrong bit positions "
            f"(table: {' '.join(addr_col.split())} = {' '.join(bits_col.split())}). "
            + "".join(m + ". " for m in masks) +
            f"Write: {field} = {_field_expr(parts, ctype, {r: v[0] for r, v in refs.items()})};")


_DS_INT_TYPE = re.compile(r"\b\w+_([SU])(8|16|32|64)_t\b")   # datasheet typedefs: BOSCH_S32_t, ..._U64_t
_C_LINE_END = re.compile(r"[;{}]\s*$")
_FN_HEAD = re.compile(r"^([A-Za-z_][\w \t\*]*?)\b(\w+)\s*\(([^;{}()]*)\)\s*\{?$")


def _struct_paths(header: str) -> tuple[dict[str, str], str]:
    """Header struct field -> C access path through the API's device pointer (`dig_T1` ->
    `dev->calib.dig_T1`, `t_fine` -> `dev->t_fine`), plus the `type *name` parameter itself."""
    for params in _header_protos_text(header).values():
        m = re.match(r"\s*(\w+)\s*\*\s*(\w+)", params)
        if not m or not _struct_fields(header, m.group(1)):
            continue
        typ, name = m.groups()
        paths = {}
        for ftype, f in _struct_fields(header, typ):
            sub = _struct_fields(header, ftype) if ftype else []
            paths.update({s: f"{name}->{f}.{s}" for _, s in sub})
            if not sub:
                paths[f] = f"{name}->{f}"
        return paths, f"{typ} *{name}"
    return {}, ""


def _c_listing(text: str, header: str) -> str:
    """Rewrite a datasheet reference-code listing as C that fits the driver's header: one line per
    statement (a wrapped line lost its `>> 12` tail in the 4B runs), prose dropped, datasheet
    integer typedefs -> <stdint.h> types, globals/calibration names -> the header's struct paths
    (with the device pointer added as first parameter). "" if the text holds no C function."""
    lines, cur = [], ""
    for raw in text.splitlines():
        s = raw.strip()
        if not s.startswith("//"):
            s = re.sub(r"\s*//.*$", "", s)  # `return 0; // note` would hide the `;`
        if not s:
            continue
        if cur.startswith("//"):          # a comment wrapped onto a prose-looking line
            if not (s.startswith("//") or _C_LINE_END.search(s) or _FN_HEAD.match(s)):
                cur += " " + s
                continue
            lines.append(cur)
            cur = ""
        if cur:                           # a statement wrapped onto several lines
            cur += " " + s
        elif s.startswith("//") or _C_LINE_END.search(s) or _FN_HEAD.match(s) or lines:
            cur = s                       # prose before the first code line is dropped
        if cur and not cur.startswith("//") and (_C_LINE_END.search(cur) or s == "{"):
            lines.append(cur)
            cur = ""
    if cur:
        lines.append(cur)
    # statements were joined up to their `{`, so a function definition is one `... f(...) {` line
    if not any(_FN_HEAD.match(l) and l.endswith("{") for l in lines):
        return ""
    start = next(i for i, l in enumerate(lines) if l.startswith("//") or _FN_HEAD.match(l)
                 or re.match(r"[A-Za-z_]\w*\s+\w+\s*;$", l))
    lines = lines[start:]
    paths, dev = _struct_paths(header)
    out = []
    for l in lines:
        l = _DS_INT_TYPE.sub(lambda m: ("u" if m.group(1) == "U" else "") + f"int{m.group(2)}_t", l)
        if l.startswith("//"):
            out.append(l)
            continue
        g = re.match(r"(?:\w+\s+)+(\w+)\s*;$", l)
        if g and g.group(1) in paths:     # `int32_t t_fine;` global -> lives in the struct now
            out.append(f"// ({g.group(1)} is {paths[g.group(1)]})")
            continue
        f = _FN_HEAD.match(l)
        if f and dev and any(re.search(rf"\b{re.escape(p)}\b", "\n".join(lines)) for p in paths):
            ps = f.group(3).strip()
            l = f"static {f.group(1).strip()} {f.group(2)}({dev}{', ' + ps if ps and ps != 'void' else ''})" \
                + (" {" if l.endswith("{") else "")
        else:
            l = re.sub(r"\b\w+\b", lambda m: paths.get(m.group(0), m.group(0)), l)
        out.append(l)
    return "\n".join(out)


_C_CAST = r"\(\s*((?:unsigned\s+|signed\s+)?(?:u?int\d+_t|int|long(?:\s+long)?|short|char))\s*\)"
_C_TOKEN = re.compile(_C_CAST + r"|([A-Za-z_]\w*(?:\s*(?:->|\.)\s*[A-Za-z_]\w*)*)"
                      r"|(0[xX][0-9A-Fa-f]+|\d+)[uUlL]*"
                      r"|(<<|>>|<=|>=|==|!=|&&|\|\||[-+*/%&|^~!<>?:()])|(\S)")
_C_PREC = {"*": 10, "/": 10, "%": 10, "+": 9, "-": 9, "<<": 8, ">>": 8, "<": 7, ">": 7, "<=": 7,
           ">=": 7, "==": 6, "!=": 6, "&": 5, "^": 4, "|": 3, "&&": 2, "||": 1}
_C_STMT = re.compile(r"(?<![\w>.\]])([A-Za-z_]\w*(?:(?:->|\.)\w+)*)\s*=(?!=)\s*([^;{}]*);")


def _canon_expr(expr: str, fields: set[str]) -> str:
    """A C integer expression in a form that only depends on what it computes: fully
    parenthesised by operator precedence (redundant parentheses and spacing vanish, a moved
    one does not), header struct fields kept by name however they are reached, every other
    identifier -> `v` (a renamed local is not a difference), a 32-bit cast of a literal
    dropped. An expression this small parser does not cover (calls, indexing) is returned
    with its whitespace removed."""
    toks = [m.groups() for m in _C_TOKEN.finditer(expr)]
    pos = 0

    def peek() -> str:
        return toks[pos][3] or "" if pos < len(toks) else ""

    def unary() -> str:
        nonlocal pos
        if pos >= len(toks):
            raise ValueError(expr)
        cast, ident, num, op, other = toks[pos]
        pos += 1
        if cast:
            x = unary()
            return x if cast == "int32_t" and x.isdigit() else f"({' '.join(cast.split())}){x}"
        if ident:
            last = re.split(r"->|\.", ident)[-1].strip()
            return last if last in fields else "v"
        if num:
            return str(int(num, 0))
        if op in ("-", "+", "~", "!"):
            return op + unary()
        if op == "(":
            x = ternary()
            if peek() != ")":
                raise ValueError(expr)
            pos += 1
            return x
        raise ValueError(expr)

    def binary(min_prec: int) -> str:
        nonlocal pos
        left = unary()
        while _C_PREC.get(peek(), 0) >= min_prec:
            op = peek()
            pos += 1
            left = f"({left}{op}{binary(_C_PREC[op] + 1)})"
        return left

    def ternary() -> str:
        nonlocal pos
        cond = binary(1)
        if peek() != "?":
            return cond
        pos += 1
        yes = ternary()
        if peek() != ":":
            raise ValueError(expr)
        pos += 1
        return f"({cond}?{yes}:{ternary()})"

    try:
        out = ternary()
        if pos == len(toks):
            return out
    except ValueError:
        pass
    return re.sub(r"\s+", "", expr)


def _canon_stmts(code: str, fields: set[str]) -> list[tuple[str, str]]:
    """(canonical form, source text) of each `x = expr;` statement of code, in order."""
    return [(_canon_expr(m.group(1), fields) + "=" + _canon_expr(m.group(2), fields),
             " ".join(m.group(0).split())) for m in _C_STMT.finditer(code)]


def _listing_functions(listing: str) -> list[tuple[str | None, str]]:
    """A _c_listing text cut into (function name, its lines with the comments above it)."""
    chunks: list[list[str]] = [[]]
    head = lambda l: bool(_FN_HEAD.match(l)) and l.endswith("{")
    for line in listing.split("\n"):
        cur = chunks[-1]
        if (line.startswith("//") or head(line)) and any(head(l) for l in cur) \
                and not cur[-1].startswith("//"):
            chunks.append([])
        chunks[-1].append(line)
    return [(next((_FN_HEAD.match(l).group(2) for l in c if head(l)), None), "\n".join(c))
            for c in chunks]


def _listing_diff(listing: str, code: str, header: str) -> tuple[list[str], str] | None:
    """Compare the driver with the datasheet reference code, function by function, on their
    assignment statements (_canon_stmts). Returns (one line per statement of a function the
    driver follows for at least half of its statements but changed, the listing of the
    functions it does not follow); None if it follows none, i.e. the full listing is needed.

    mac bme280-20261115-105645 (qwen3:4b, 7/8, 41/43 checks): given the full listing after
    attempt 4, the model retyped the humidity function with its 430-char statement split
    into four steps, a parenthesis lost on the way (`- ((int32_t)dig_H4) << 20`). The
    temperature and pressure code was right, and until attempt 8 no feedback said which
    statement differed from the datasheet: the next read turn had no room for the listing,
    and INTEGER OVERFLOW offered casts for the four wrong steps."""
    fields = set(_struct_paths(header)[0])
    mine = _canon_stmts(code, fields)
    bullets, rest, followed = [], [], 0
    for name, text in _listing_functions(listing):
        ref = _canon_stmts("\n".join(l for l in text.split("\n") if not l.startswith("//")), fields)
        ops = difflib.SequenceMatcher(None, [c for c, _ in ref], [c for c, _ in mine],
                                      autojunk=False).get_opcodes()
        same = sum(i2 - i1 for tag, i1, i2, _, _ in ops if tag == "equal")
        if not name or not ref or same * 2 < len(ref):
            rest.append(text)
            continue
        followed += 1
        for tag, i1, i2, j1, j2 in ops:
            if tag not in ("replace", "delete"):
                continue
            theirs = " ".join(f"`{src}`" for _, src in ref[i1:i2])
            n = "ONE statement" if i2 - i1 == 1 else f"{i2 - i1} statements"
            if tag == "replace" and 0 < i1 and i2 < len(ref) and j2 - j1 <= 4:
                yours = " ".join(f"`{_clip_stmt(src, 120)}`" for _, src in mine[j1:j2])
                bullets.append(f"- in {name}: {yours} {WRONG_MARK} -> the datasheet has {n} there: {theirs}")
            else:
                after = f" (it comes after `{_clip_stmt(ref[i1 - 1][1], 80)}`)" if i1 else ""
                bullets.append(f"- in {name}: your code lacks {n} of the datasheet{after}: {theirs}")
    return (bullets, "\n".join(rest)) if followed else None


def _formula_hints(test_output: str, component: str, cfg: Config | None, header: str = "",
                   code: str = "") -> str:
    """When computed physical values are wrong, quote the datasheet page with the reference formulas;
    for the functions the driver (`code`) already follows, only the statements it changed (_listing_diff).

    Generic: picks the page whose section title mentions formulas/compensation/conversion and whose
    text contains the most failing quantity names; quoted verbatim with its page number."""
    fails = [l for l in _FAIL_RE.findall(test_output) if re.search(r"\bwant\b", l)]
    # A crash (e.g. division by zero) inside a conversion helper aborts the run before any
    # value is compared, so no FAIL line names the quantity: use the crashing function's name.
    fails += [f.replace("_", " ") for f in _CRASH_FN.findall(test_output)]
    words = {w.lower() for l in fails for w in _QUANTITY_WORDS.findall(l)}
    words.discard("compensation")
    if not words or cfg is None:
        return ""
    try:
        pages = json.loads((cfg.path("data_dir") / "pages" / f"{component}.json").read_text())
    except (OSError, ValueError):
        return ""
    best, best_score = None, 0
    for pg in pages:
        sec = (pg.get("section") or "").lower()
        if not re.search(r"formula|compensat|conversion|calculat", sec) or "appendix" in sec:
            continue
        text = pg["text"].lower()
        score = sum(w in text for w in words) * 10 + text.count("=") // 4
        if score > best_score:
            best, best_score = pg, score
    if not best:
        return ""
    text = best["text"].strip()
    idx = pages.index(best)
    if idx + 1 < len(pages):  # a listing cut by the page break continues until the next heading
        nxt = re.split(r"\n(?=\d+(?:\.\d+)*\.?\s+[A-Z])", pages[idx + 1]["text"], maxsplit=1)[0]
        if not re.match(r"\s*\d+(?:\.\d+)*\.?\s+[A-Z]", nxt):
            text += "\n" + nxt.strip()
    text = text.replace("\u2013", "-").replace("\u2212", "-").replace("\u2019", "'")
    listing = _c_listing(text, header) if header else ""
    where = f"[{component} p. {best['number']} - {best['section']}]"
    diff = _listing_diff(listing, code, header) if listing and code else None
    if diff:
        changed, missing = diff
        out = "REFERENCE FORMULAS: your computed values are wrong. "
        if changed:
            out += (f"Your code follows the datasheet code {where} EXCEPT for the statements below, "
                    "and each of them changes the result. Put the datasheet statement back exactly "
                    "as written, as ONE statement (do not split it into steps, do not move or drop "
                    "a parenthesis or a cast; only your own variable names may differ):\n"
                    + "\n".join(changed) + "\n")
        elif not missing:
            out += (f"The assignments of your conversion code match the datasheet code {where}: "
                    "keep them. Check what is around them: the raw values and calibration fields "
                    "they are given, the types of their variables, and the order in which they "
                    "are called (a value one function stores is read by the next ones).\n")
        if missing:
            out += (f"Your code does not follow these datasheet functions {where}: paste them "
                    "EXACTLY as written (in place of your own version of them, if any) and call "
                    "them from your read function on the raw values.\n"
                    "```c\n" + missing[:4000] + "\n```\n")
        return out
    code = listing
    if code:
        return ("REFERENCE FORMULAS: your computed values are wrong. Below is the datasheet code "
                f"[{component} p. {best['number']} - {best['section']}], already converted to your "
                "header's types and struct fields. Paste these functions into your driver EXACTLY "
                "as written (do not retype, shorten or merge the statements) and call them from "
                "your read function on the raw values, in the order they are listed (a value one "
                "function stores is read by the next ones).\n```c\n" + code[:4000] + "\n```\n")
    return ("REFERENCE FORMULAS: your computed values are wrong. Copy the datasheet code below EXACTLY "
            "(same shifts, same casts, same operand order; use 64-bit where it does), only renaming "
            f"variables to your struct fields. [{component} p. {best['number']} - {best['section']}]\n"
            "```\n" + text[:4500] + "\n```\n")


def _prompt_budget(num_ctx: int, sent_chars: int = 0, sent_tokens: int = 0,
                   answer_tokens: int = 0) -> int:
    """Chars the next prompt may hold so that prompt + answer fit in num_ctx.

    sent_chars/sent_tokens: size of the previous request as built here and as counted by
    the server (its chars-per-token ratio replaces the CHARS_PER_TOKEN guess, never above
    it). answer_tokens: length of the model's latest complete driver; the next answer is a
    resend of that file, so that much room plus ANSWER_GROWTH_TOKENS is left free (at least
    GEN_RESERVE_TOKENS, at most what one answer may generate, NUM_PREDICT)."""
    ratio = CHARS_PER_TOKEN
    if sent_chars > 0 and sent_tokens > 0:
        ratio = min(CHARS_PER_TOKEN, max(MIN_CHARS_PER_TOKEN, sent_chars / sent_tokens))
    reserve = min(NUM_PREDICT, max(GEN_RESERVE_TOKENS, answer_tokens + ANSWER_GROWTH_TOKENS))
    return int((num_ctx - reserve) * ratio)


_COMMENT = re.compile(r'''"(?:\\.|[^"\\\n])*"|'(?:\\.|[^'\\\n])*'|//[^\n]*|/\*.*?\*/''', re.S)


def _strip_comments(code: str) -> str:
    """The driver without its comments (string/char literals untouched); lines left empty
    by the removal are dropped, the code lines themselves are unchanged.

    The driver is the largest thing the model re-reads and re-writes at every attempt, and
    a quarter of the 4B model's file was comments (bme280-20261114-213120 attempt 5: 5.7k
    chars, 4.5k without). It copies the style of its previous answer, so a comment-free
    history costs fewer tokens twice: in the prompt and in the next answer."""
    marked = _COMMENT.sub(lambda m: m.group(0) if m.group(0)[0] in "\"'" else "\0", code)
    out = []
    for line in marked.split("\n"):
        if "\0" not in line:
            out.append(line)
        elif line.replace("\0", "").strip():
            out.append(line.replace("\0", " ").rstrip())
    return "\n".join(out)


def _result_line(test_output: str) -> str:
    c = re.search(r"^\[(?:CRASH|HANG)\] .*?:[^,\n]*", test_output, re.M)
    if c:
        return c.group(0)
    m = re.search(r"RESULT .*", test_output)
    return m.group(0) if m else test_output.splitlines()[0] if test_output else "?"


def _compact_header(header: str) -> str:
    """The header without its standalone comment lines/blocks (the function docs are
    restated in the checklist); inline comments on declarations are kept."""
    return re.sub(r"\n{2,}", "\n", re.sub(r"^[ \t]*/\*.*?\*/[ \t]*\n", "", header, flags=re.S | re.M))


def _task_prompt(component: str, header: str, hal: str, contract: dict[str, str],
                 level: int = 0) -> str:
    """The task message. level 1 strips the header's standalone comments, level 2 also
    drops the ALLOWED CONSTANTS list (the same names are the header's #defines)."""
    consts = ("ALLOWED CONSTANTS (the ONLY register/bit/value names that exist; any other "
              "UPPER_CASE name is a hallucination and will be rejected):\n"
              + ", ".join(sorted(set(re.findall(r"^#define\s+(\w+)", header, re.M)))) + "\n"
              if level < 2 else
              "The header's #define names are the ONLY constants that exist; never invent others.\n")
    header = _compact_header(header) if level >= 1 else header
    return (
        f"Write the {component.upper()} driver ({component}.c) implementing this header:\n"
        f"```c\n{header}```\nHAL available:\n```c\n{hal}```\n"
        f"The {component.upper()} is wired on {BUS.get(component, 'I2C')}: use only the "
        f"{'hal_spi_*' if BUS.get(component) == 'SPI' else 'hal_i2c_*'} functions. "
        f"Your file must start with #include \"{component}.h\" and use the types it declares.\n"
        "For single-byte register access call these helpers; the harness already provides them, "
        "do NOT redefine them (never write &CONSTANT):\n"
        f"```c\n{_byte_helpers(component)}```\n"
        + consts +
        "IMPLEMENTATION CHECKLIST: each function must do exactly what its header comment says, "
        "every step, in that order:\n" + _checklist(contract, component) +
        "Start by searching the datasheet for what you need.")


def _elide(messages: list[dict]) -> None:
    """Shrink history: keep only the KEEP_TOOL_RESULTS latest datasheet results and the
    latest code version."""
    tool_idx = [i for i, m in enumerate(messages)
                if m["role"] == "tool" and m["content"] != DUP_CALL_MSG]
    for i in tool_idx[:-KEEP_TOOL_RESULTS]:
        if not messages[i]["content"].startswith("[elided"):
            messages[i]["content"] = "[elided: older datasheet excerpt, re-query if needed]"
    code_idx = [i for i, m in enumerate(messages)
                if m["role"] == "assistant" and CODE_BLOCK.search(m.get("content") or "")]
    for i in code_idx[:-1]:
        messages[i]["content"] = "[previous version of the driver, superseded]"


def _still_shown(tool_msg: dict | None) -> bool:
    """True if this earlier tool result is still in the history (not elided)."""
    return tool_msg is not None and not tool_msg["content"].startswith("[elided")


def _prompt_chars(messages: list[dict]) -> int:
    return sum(len(m.get("content") or "") + len(json.dumps(m.get("tool_calls", "")))
               for m in messages)


def _is_stub(m: dict) -> bool:
    """True for a message whose content was elided or superseded (nothing left to read)."""
    return (m.get("content") or "").startswith(("[elided", "[previous version", "[truncated answer"))


def _drop_stubs(messages: list[dict]) -> None:
    """Remove, in place, the dead history after the task message: elided feedback,
    superseded/elided answers, and tool calls whose results are all elided (the call goes
    with its results). Live excerpts, the latest driver and its feedback are kept.

    Each stub is short, but a late attempt carries dozens of them: mac
    bme280-20261114-102212 had ~20 elided tool calls (their query text included) and 6
    elided attempts before its attempt-7 driver, about 4k of a 16k-char budget. The feedback
    of every attempt from 3 to 7 was therefore shrunk by _fit_feedback (5.1k -> 0.7k chars
    at attempt 7) and lost its REFERENCE FORMULAS listing each time, so the model resent
    invented compensation formulas until the last attempt (temperature -3827, want 2039,
    from attempt 3 to 8)."""
    old, keep, i = messages[2:], [], 0
    while i < len(old):
        j = i + 1
        if old[i].get("tool_calls"):
            while j < len(old) and old[j]["role"] == "tool":
                j += 1
        if not all(_is_stub(m) for m in old[i + 1:j] or old[i:j]):
            keep += old[i:j]
        i = j
    messages[2:] = keep


def _fit_context(messages: list[dict], max_chars: int, compact, level: int) -> int:
    """Trim the history until it fits max_chars, least useful content first: harness
    feedback and model replies older than the latest driver, then the stubs left by earlier
    elisions (_drop_stubs), then the task message
    compacted one level at a time (compact(level) -> text, current level `level`, max 2),
    then datasheet excerpts oldest first, and as a last resort the prose around the latest
    driver's code and the middle of its feedback. The task message itself and the latest
    code are never removed. Returns the task compaction level now in use."""
    fits = lambda: _prompt_chars(messages) <= max_chars
    code_idx = [i for i, m in enumerate(messages)
                if m["role"] == "assistant" and CODE_BLOCK.search(m.get("content") or "")]
    for m in messages[2:code_idx[-1] if code_idx else 2]:
        if fits():
            return level
        if m["role"] == "user" and not m["content"].startswith("[elided"):
            m["content"] = "[elided: older harness feedback]"
        elif m["role"] == "assistant" and len(m["content"]) > 200:   # e.g. an unfenced driver
            m["content"] = "[elided: older answer]"
    if not fits():
        _drop_stubs(messages)
    while level < 2 and not fits():
        level += 1
        messages[1]["content"] = compact(level)
    for m in messages:
        if fits():
            break
        if m["role"] == "tool" and not m["content"].startswith("[elided"):
            m["content"] = "[elided: older datasheet excerpt, re-query if needed]"
    if fits() or not code_idx:
        return level
    _drop_stubs(messages)   # the excerpts elided just above
    if fits():
        return level
    code_idx = [i for i, m in enumerate(messages)
                if m["role"] == "assistant" and CODE_BLOCK.search(m.get("content") or "")]
    # Last resort: the latest driver and its feedback alone overflow the budget
    # (bme280-20261113-091843: rolled-back code + a regression note quoting the best run's
    # output and hints reached 23k chars; the server then refused the request or cut the
    # model's tool call to invalid JSON). Keep only the driver's code block, then shrink its
    # feedback section by section (_fit_feedback).
    drv = messages[code_idx[-1]]
    m = _main_block(drv["content"])
    if m and len(drv["content"]) > len(m.group(0)):
        drv["content"] = m.group(0)
    fb = max((x for x in messages[code_idx[-1] + 1:] if x["role"] == "user"),
             key=lambda x: len(x["content"]), default=None)
    over = _prompt_chars(messages) - max_chars
    if fb and over > 0:
        fb["content"] = _fit_feedback(fb["content"], len(fb["content"]) - over)
    return level


FIT_CUT = "\n[... harness feedback cut here to fit the context window ...]\n"


def _cut_middle(text: str, limit: int) -> str:
    """text shortened to about `limit` chars: its start up to a line end, a cut marker, and
    its last line (the request that closes every feedback message)."""
    if len(text) <= limit:
        return text
    head, _, tail = text.rstrip().rpartition("\n")
    keep = max(200, limit - len(tail) - len(FIT_CUT) - 4)
    head = head[:keep].rsplit("\n", 1)[0]
    if head.count("```") % 2:   # do not leave the closing request inside a code fence
        head += "\n```"
    return head + FIT_CUT + tail


# Start of a hint section in harness feedback: an all-caps title (REFERENCE FORMULAS:,
# REGISTER LAYOUT of ..., ONE-BYTE READS ..., YOUR BYTE -> REGISTER MAP ...).
_SECTION_HEAD = re.compile(r"[A-Z][A-Z0-9'/-]{2,}(?: (?:[A-Z0-9'/-]+|->))*(?=[:( ]|$)")
FIT_OMIT = "[omitted to fit the context window: {}]"
# Marks a hint line that names one concrete wrong statement of the driver (_raw_data_hints).
WRONG_MARK = "<- WRONG"
_MIN_TEST_OUTPUT = 600


def _feedback_sections(text: str) -> list[str]:
    """Split feedback into sections, each starting at an all-caps hint title found outside a
    code fence; section 0 is everything before the first title (the test output)."""
    sections, cur, fenced = [], [], False
    for line in text.split("\n"):
        if not fenced and cur and _SECTION_HEAD.match(line):
            sections.append("\n".join(cur))
            cur = []
        cur.append(line)
        if line.lstrip().startswith("```"):
            fenced = not fenced
    sections.append("\n".join(cur))
    return sections


_STATUS_LINE = re.compile(r"\[(?:PASS|FAIL|CRASH|HANG)\] |RESULT ")
_CHECK_LINE = re.compile(r"\s*FAIL (\w+):\d+:")


def _verdict_lines(lines: list[str]) -> set[int]:
    """Indexes of the lines that say WHAT fails: the title, the fences, each test's status
    line and the first failed check of each test function."""
    keep, seen = {0}, set()
    for i, line in enumerate(lines):
        m = _CHECK_LINE.match(line)
        if m and m.group(1) not in seen:
            seen.add(m.group(1))
            keep.add(i)
        elif _STATUS_LINE.match(line) or line.lstrip().startswith("```"):
            keep.add(i)
    return keep


def _digest_test_output(text: str, limit: int) -> str:
    """Test output shortened to about `limit` chars: the verdict lines of EVERY test first
    (_verdict_lines), then the remaining lines from the top while they fit; a marker stands
    for each run of lines left out.

    Keeping only the first lines hid every test after the first failing one: mac
    bme280-20261114-030946 got 11k chars of feedback for a 6k budget at each finished
    attempt (2, 3, 4, 8), its test output stopped after the calibration checks, and
    'ctrl_hum must be written BEFORE ctrl_meas' (two swapped lines) and 'must be read in ONE
    burst read' failed from attempt 2 to 8 without the model ever being shown them."""
    lines = text.split("\n")
    keep = _verdict_lines(lines)
    n = sum(len(lines[i]) + 1 for i in keep) + len(FIT_CUT)
    for i, line in enumerate(lines):
        if i in keep:
            continue
        if n + len(line) + 1 > limit:
            break
        keep.add(i)
        n += len(line) + 1
    out, cut = [], False
    for i, line in enumerate(lines):
        if i in keep:
            out.append(line)
        elif i - 1 in keep:
            out.append("  [...]" if cut else FIT_CUT.strip("\n"))
            cut = True
    return "\n".join(out)


def _fit_feedback(text: str, limit: int) -> str:
    """Shrink feedback to about `limit` chars without splitting a code block in half.

    The flat middle cut (_cut_middle) used to keep the head and drop whatever came after:
    bme280-20261113-132204 (mac) lost the whole REFERENCE FORMULAS listing at every attempt
    and the pc1050ti run got it cut off inside the humidity function, so the 4B model kept
    writing invented formulas (signed overflow 968083 * 968083, 36738 * 1000000). Now,
    until it fits: drop prose-only hint sections (last first), then shorten the raw test
    output (_digest_test_output: every test's verdict is kept), then drop hint sections holding a code block (last
    first). Each dropped title is named so the model knows something was left out, and
    the closing request is always kept.

    Prose sections that flag a concrete wrong statement of the driver (WRONG_MARK) go last,
    after the code-block hints: bme280-20261113-160030 (pc1050ti) built adc_T from the raw
    PRESSURE bytes at attempts 4, 6 and 8 (t_fine -66374, want 104402), and the RAW DATA BYTES
    hint saying so was dropped every time as a prose section, while the REFERENCE FORMULAS
    it kept were already in the driver. An upstream input error must be fixed before
    any formula can give the right value."""
    if len(text) <= limit:
        return text
    body, _, tail = text.rstrip().rpartition("\n")
    secs = _feedback_sections(body)
    head, hints = secs[0], secs[1:]
    dropped: list[str] = []

    def size() -> int:
        omit = len(FIT_OMIT) + sum(len(d) + 2 for d in dropped) if dropped else 0
        return len(head) + sum(len(h) + 1 for h in hints) + omit + len(tail) + 2

    def kind(h: str) -> str:
        return "flagged" if WRONG_MARK in h and "```" not in h else "code" if "```" in h else "prose"

    def drop(which: str) -> None:
        for i in range(len(hints) - 1, -1, -1):
            if size() <= limit:
                return
            if kind(hints[i]) == which:
                dropped.insert(0, _SECTION_HEAD.match(hints[i]).group(0))
                del hints[i]

    drop("prose")
    if size() > limit and len(head) > _MIN_TEST_OUTPUT:
        head = _digest_test_output(head, max(_MIN_TEST_OUTPUT, len(head) - (size() - limit)))
    drop("code")
    drop("flagged")
    parts = [head, *hints]
    if dropped:
        parts.append(FIT_OMIT.format(", ".join(dropped)))
    body = "\n".join(parts)
    if body.count("```") % 2:   # do not leave the closing request inside a code fence
        body += "\n```"
    out = body + "\n" + tail
    return out if len(out) <= limit else _cut_middle(out, limit)


def _focus_view(test_output: str, contract: dict[str, str],
                turns: dict[str, int] | None = None) -> tuple[str, str] | None:
    """(short name of the function to fix, the test output restricted to it): every test's
    status line and the RESULT line are kept, the failed checks of the other functions'
    tests and the sanitizer/compiler lines after RESULT are left out. The function is the
    one with a failing test that had the fewest one-function turns so far (`turns`), the
    first in test order among equals, so every failing function gets its share of the
    attempts. A test named after no function (calibration_words) goes with the function of
    the test run just before it. A crashed/hung run is returned whole; None if nothing ran."""
    def owner(test: str) -> str | None:
        cands = [n for n in contract if test == n or test.startswith(n + "_")]
        return max(cands, key=len) if cands else None

    if not re.search(r"^RESULT ", test_output, re.M):
        m = re.search(r"^\[(?:CRASH|HANG)\] (\w+)", test_output, re.M)
        return (owner(m.group(1)), test_output) if m and owner(m.group(1)) else None
    fn_of, last = {}, None
    for _, t in _TEST_STATUS.findall(test_output):
        fn_of[t] = last = owner(t) or last
    failing = [fn_of[t] for st, t in _TEST_STATUS.findall(test_output)
               if st == "FAIL" and fn_of[t]]
    if not failing:
        return None
    target = min(failing, key=lambda fn: (turns or {}).get(fn, 0))   # min keeps the first
    out, checks = [], []
    for line in test_output.split("\n"):
        m = _TEST_STATUS.match(line)
        if m:
            out += checks * (fn_of[m.group(2)] == target) + [line]
            checks = []
        elif _CHECK_LINE.match(line):
            checks.append(line)
        else:
            out.append(line)
            if line.startswith("RESULT "):
                break
    return target, "\n".join(out)


FOCUS_STUB = "/* {}(): unchanged, kept by the harness (not shown) */"


def _focus_code(code: str, contract: dict[str, str], component: str, fn: str,
                stub: str = "") -> str:
    """The driver without the definitions of the API functions other than `fn` (short name):
    what a one-function turn can change -- `fn` and the static helpers. Each definition left
    out is replaced by `stub` formatted with its function name (FOCUS_STUB: the driver as
    shown to the model in that turn; default: nothing).

    Hints that scan the whole driver filled a one-function turn with the statements of
    functions the model was told to leave alone: bme280-20261115-094555 (mac, qwen3:4b, 6/8)
    asked for bme280_read at attempts 4 and 6 with 1.4k chars of ONE-BYTE READS about the
    rd() calls of bme280_init in front, so REFERENCE FORMULAS was 'omitted to fit the
    context window' both times and the model resent an invented compensation formula.

    The history of such a turn showed the whole driver too: bme280-20261115-101056 (mac,
    qwen3:4b, 6/8) carried 3.2-3.5k chars of functions the model was told to leave alone at
    each bme280_read turn (attempts 4, 6, 8), which left 4.3-5.7k of room for 6.8-7.0k of
    feedback, and the 2.9k REFERENCE FORMULAS listing was the section omitted all three
    times while the cast advice on the invented formula (INTEGER OVERFLOW) was kept."""
    defs = _func_defs(code)
    for name in contract:
        body = defs.get(f"{component}_{name}")
        if body and name != fn:
            code = code.replace(body, stub.format(f"{component}_{name}"))
    return code


def _cap_bullets(text: str, keep: int = 2) -> str:
    """text with every run of consecutive '- ' lines cut to its first `keep` lines; one
    line stands for the others (they repeat the same finding for other statements)."""
    more = "- [... and {} more lines like these: same error, same fix ...]"
    out, run = [], 0
    for line in text.split("\n") + [""]:
        if line.startswith("- "):
            run += 1
            if run > keep:
                continue
        elif run > keep:
            out.append(more.format(run - keep))
        if not line.startswith("- "):
            run = 0
        out.append(line)
    return "\n".join(out[:-1])


def _focus_feedback(head: str, hints: list[str], closing: str, limit: int) -> str:
    """Feedback of a one-function turn within `limit` chars: head (test output), then each
    hint section in pipeline order while it fits, whole or with its bullet lists capped
    (_cap_bullets); a section that does not fit either way is named as omitted."""
    size, kept, omitted = len(head) + len(closing), [], []
    for h in hints:
        fit = next((c for c in (h, _cap_bullets(h)) if size + len(c) <= limit), None)
        if fit is None:
            omitted.append(m.group(0) if (m := _SECTION_HEAD.match(h)) else h[:30])
            size += len(omitted[-1]) + 2
        else:
            kept.append(fit)
            size += len(fit)
    return (head + "".join(kept)
            + (FIT_OMIT.format(", ".join(omitted)) + "\n" if omitted else "") + closing)


def run_agent(component: str, cfg: Config, run_name: str | None = None,
              verbose: bool = True) -> RunResult:
    # Unique per run: host tag + timestamp, and never reuse an existing dir (two
    # runs launched the same second on two machines once shared one dir/trace).
    host = re.sub(r"\W+", "_", re.sub(r"^https?://|:\d+$", "", str(cfg.ollama_host)))
    base = run_name or time.strftime(f"{component}-%Y%m%d-%H%M%S-{host}")
    root = cfg.path("workspace_dir")
    root.mkdir(parents=True, exist_ok=True)
    run_name, n = base, 1
    while True:
        run_dir = root / run_name
        try:
            run_dir.mkdir()
            break
        except FileExistsError:
            n += 1
            run_name = f"{base}-{n}"
    trace = (run_dir / "trace.jsonl").open("w")
    harness = Harness(component, run_dir)
    client = ollama.Client(host=cfg.ollama_host,
                           timeout=httpx.Timeout(HTTP_READ_TIMEOUT_S, connect=30))
    header = (ROOT / f"specs/{component}.h").read_text()
    hal = _hal_for_bus((ROOT / "hal/hal.h").read_text(), BUS.get(component, "I2C"))
    contract = _contract(header, component)

    def log(**kw):
        kw["t"] = round(time.perf_counter() - t0, 3)
        trace.write(json.dumps(kw, ensure_ascii=False) + "\n")
        trace.flush()

    def say(msg):
        if verbose:
            print(msg, flush=True)

    messages = [
        {"role": "system", "content": SYSTEM},
        {"role": "user", "content": _task_prompt(component, header, hal, contract)},
    ]
    task_level = 0
    t0 = time.perf_counter()
    res = RunResult(component, cfg.model, False, 0, 0, 0.0, "", str(run_dir))
    max_turns = cfg.max_iterations * 6
    nudged = False
    budget = RESEARCH_BUDGET
    seen_calls: dict[str, dict] = {}   # call key -> the tool message holding its result
    prev_truncated = ""
    prev_sig, prev_out, stalls = "", "", 0
    focused = False   # the last stall warning asked for one function only
    prev_code = ""
    best = None   # (score, attempt, code, output) of the best tested attempt so far
    broken_streak = 0   # consecutive attempts that did not compile or crashed
    streaks: dict[str, int] = {}   # failed check -> consecutive attempts failing
    passed: dict[str, tuple[int, str, str]] = {}   # test -> (attempt, fn, its passing code)
    guard_rounds = 0
    member_guard_rounds = 0
    sent_chars = sent_tokens = answer_tokens = 0   # measured inputs of _prompt_budget
    focus_tokens = 0   # answer size expected from a one-function turn (0: whole file)
    focus_turns: dict[str, int] = {}   # function short name -> one-function turns spent on it
    api = _header_protos(ROOT / f"specs/{component}.h")
    shown_att = 0   # the attempt whose test output is in prev_out / the feedback

    def tested() -> str:
        """The file of attempt shown_att as it was compiled. UBSan line numbers refer to it,
        not to prev_code: the harness adds the rd()/wr() helpers (and a missing #include)
        on top, so every line is shifted. mac bme280-20261115-092940 attempt 5: UBSan named
        bme280.c:25, 27, 38, 40; in prev_code those were other lines, one of them blank, and
        the run died on an IndexError while building the feedback."""
        f = run_dir / f"{component}.attempt{shown_att}.c"
        return f.read_text() if f.exists() else prev_code

    while res.turns < max_turns and res.attempts < cfg.max_iterations:
        res.turns += 1
        _elide(messages)
        tl = time.perf_counter()
        tools_now = TOOLS if budget > 0 else None
        if tools_now is None and messages[-1]["role"] == "tool":
            messages.append({"role": "user", "content":
                "Research budget used. Do not call tools. Write the COMPLETE driver now, "
                "in one ```c block, using what you found."})
        task_level = _fit_context(
            messages, _prompt_budget(cfg.num_ctx, sent_chars, sent_tokens,
                                     focus_tokens or answer_tokens),
            lambda lv: _task_prompt(component, header, hal, contract, lv), task_level)
        sent_chars = _prompt_chars(messages)
        content, calls, last, looped = "", [], None, False
        chunks, t_first, infra = 0, None, ""
        try:
            for ch in client.chat(model=cfg.model, messages=messages, tools=tools_now, stream=True,
                                  **_think_kw(cfg.model),
                                  options=_sampling_options(cfg, stalls)):
                last = ch
                chunks += 1
                t_first = t_first or time.perf_counter()
                content += ch.message.content or ""
                if ch.message.tool_calls:
                    calls.extend(ch.message.tool_calls)
                if len(content) % 400 < len(ch.message.content or "") and _looping(content):
                    looped = True
                    break
                infra = _too_slow(chunks, time.perf_counter() - t_first)
                if infra:
                    break
        except httpx.TimeoutException as e:
            infra = (f"LLM SERVER TIMEOUT: no data for {HTTP_READ_TIMEOUT_S} s after "
                     f"{chunks} tokens ({type(e).__name__}); check the Ollama host")
        except ollama.ResponseError as e:   # e.g. 400 context overflow: end with a result
            infra = f"LLM SERVER ERROR: {e.error} (status code: {e.status_code})"
        if infra:
            dt = time.perf_counter() - tl
            res.llm_seconds += dt
            res.tests = infra
            res.tool_calls["infra_aborts"] = 1
            log(turn=res.turns, kind="infra", seconds=round(dt, 2), chunks=chunks,
                prompt_chars=sum(len(m.get("content") or "") for m in messages), error=infra)
            say(f"turn {res.turns}: {dt:5.1f}s  {infra} -> aborting run")
            break
        dt = time.perf_counter() - tl
        pe = (last.prompt_eval_count or 0) if last and not looped else 0
        sent_tokens = pe   # 0 (no count for this request) -> default ratio next turn
        ec = (last.eval_count or 0) if last and not looped else len(content) // 3
        res.tokens_prompt += pe
        res.tokens_gen += ec
        res.llm_seconds += dt
        ed = (last.eval_duration or 0) if last and not looped else 0
        gen_tps = ec / (ed / 1e9) if ed else (ec / dt if dt else 0)
        msg = type("M", (), {"content": content, "tool_calls": calls})()
        log(turn=res.turns, kind="llm", seconds=round(dt, 2), prompt_tokens=pe, gen_tokens=ec,
            gen_tps=round(gen_tps, 1), looped=looped, prompt_chars=sent_chars,
            load_s=round(((last.load_duration or 0) if last and not looped else 0) / 1e9, 2),
            tool_calls=[tc.function.name for tc in calls], content=content[:4000])
        say(f"turn {res.turns}: {dt:5.1f}s  ctx {pe:5d} tok  gen {ec:4d} tok @ {gen_tps:4.1f} tok/s"
            + (f"  -> {', '.join(tc.function.name for tc in calls)}" if calls else "")
            + ("  [LOOP ABORTED]" if looped else ""))
        if looped:
            res.tool_calls["loop_aborts"] = res.tool_calls.get("loop_aborts", 0) + 1
            messages.append({"role": "user", "content":
                "Your previous answer was cut: you started repeating the same text in a loop. "
                "Start again: write the COMPLETE driver in one ```c block, formulas as C code "
                "only, no formulas in comments."})
            continue

        entry = {"role": "assistant", "content": msg.content or ""}
        if msg.tool_calls:
            entry["tool_calls"] = [{"function": {"name": tc.function.name,
                                                 "arguments": dict(tc.function.arguments)}}
                                   for tc in msg.tool_calls]
        messages.append(entry)

        if msg.tool_calls:
            for tc in msg.tool_calls:
                name, args = tc.function.name, dict(tc.function.arguments)
                res.tool_calls[name] = res.tool_calls.get(name, 0) + 1
                budget -= 1
                key = json.dumps([name, args], sort_keys=True)
                try:
                    if _still_shown(seen_calls.get(key)):
                        out = DUP_CALL_MSG
                    elif name == "search_datasheet":
                        hits = search(component, str(args.get("query", "")), cfg, k=4)
                        out = "\n\n".join(f"[{h.cite()}]\n{h.text[:700]}" for h in hits)
                    elif name == "read_page":
                        out = read_page(component, int(args.get("page", 1)), cfg)
                    else:
                        out = f"Unknown tool {name}."
                except Exception as e:  # surface tool errors to the model
                    out = f"Tool error: {e}"
                out = out[:MAX_TOOL_CHARS]
                log(turn=res.turns, kind="tool", name=name, args=args, chars=len(out))
                say(f"   {name}({json.dumps(args, ensure_ascii=False)}) -> {len(out)} chars")
                tool_msg = {"role": "tool", "content": out, "tool_name": name}
                messages.append(tool_msg)
                if out != DUP_CALL_MSG:
                    seen_calls[key] = tool_msg
            continue

        m = _main_block(msg.content or "")
        truncated = bool(last and getattr(last, "done_reason", None) == "length")
        if not m and truncated:
            # Hit num_predict without closing the code block. At temperature 0 the
            # same context gives the same output, so a repeat means a dead loop.
            if content == prev_truncated:
                res.tool_calls["truncation_aborts"] = 1
                say("   identical truncated output twice -> aborting run")
                break
            prev_truncated = content
            messages[-1]["content"] = "[truncated answer, discarded]"
            messages.append({"role": "user", "content":
                f"Your answer was cut at the {NUM_PREDICT}-token limit before the code block "
                "closed. Write a SHORTER complete driver: use loops/burst reads instead of "
                "repeating near-identical lines, no long comments, in one ```c block."})
            continue
        if not m:
            if nudged:
                messages.append({"role": "user", "content":
                    "Send the complete driver now in one ```c block."})
            else:
                messages.append({"role": "user", "content":
                    "Either call a tool, or send the complete driver in one ```c block."})
                nudged = True
            continue

        code, restored = _restore_missing(_strip_comments(m.group(1)), prev_code, list(api))
        code, retyped = _fix_signatures(code, api)
        code, grown = _grow_arrays(code)
        code, dropped = _drop_invented_stores(code, header)
        if not (truncated or restored):   # a complete file: the size of the next answer
            answer_tokens = ec
        # the history shows the file as tested (comment-free, complete, header prototypes),
        # so the next answer starts from it
        entry["content"] = entry["content"][:m.start(1)] + code + entry["content"][m.end(1):]
        sig = _submission_sig(code)
        if _resends(sig, prev_sig):
            # Same code as last attempt (comments aside): at temperature 0 the model is
            # stuck. Warn once with targeted hints, abort if it resends it again.
            stalls += 1
            res.tool_calls["stalls"] = stalls
            if stalls >= _stall_limit(cfg):
                say("   same code resent again after warning -> aborting run (stalled)")
                break
            say("   same code as previous attempt -> not re-tested, warning model")
            messages.append({"role": "user", "content":
                "You resent the SAME code as your previous attempt (only comments changed), "
                "so it fails with the SAME errors. You must change the code itself.\n"
                + ("\n".join(h for h in (_stall_hints(prev_out, component),
                                          _bounds_hints(prev_out, tested(), component, cfg).rstrip(),
                                          _short_read_hints(prev_out, prev_code, component, header).rstrip(),
                                          _byteswap_hints(prev_out, prev_code).rstrip(),
                                          _register_coverage_hints(prev_out, prev_code, header).rstrip(),
                                          _raw_data_hints(prev_out, prev_code, component, cfg).rstrip(),
                                          _layout_hints(prev_out, prev_code, component, cfg).rstrip(),
                                          _dig_h_hints(prev_out, component).rstrip(),
                                          _shift_overflow_hints(prev_out, prev_code).rstrip(),
                                          _formula_hints(prev_out, component, cfg, header, prev_code).rstrip(),
                                          _offset_hints(prev_out, prev_code, contract,
                                                        component).rstrip(),
                                          _overflow_hints(tested(), header, 3, prev_out).rstrip()) if h)
                   or "- Read each compiler error and fix that exact line.")
                + ("\n" + focus if (focus := _focus_request(prev_out, contract, component))
                   else "\nResend the COMPLETE fixed driver in one ```c block.")})
            focused = bool(focus)
            continue
        prev_sig, prev_code = sig, code
        unknown = _unknown_consts(code, header)
        if unknown:
            fixes = _sure_renames(unknown, header)
            if fixes:
                code = _apply_renames(code, fixes)
                entry["content"] = _apply_renames(entry["content"], fixes)
                prev_sig, prev_code = _submission_sig(code), code
                unknown = [n for n in unknown if n not in fixes]
        if unknown and guard_rounds < 2:
            guard_rounds += 1
            res.tool_calls["guard_rejects"] = guard_rounds
            say(f"   unknown constants {unknown} -> rejected before compile")
            messages.append({"role": "user", "content":
                "Rejected BEFORE compiling (no attempt used): these names are defined nowhere: "
                + ", ".join(unknown) + ".\n" + "\n".join(_header_names_for(unknown, header))
                + "\nUse only names from the header, then resend the COMPLETE driver in one ```c block."})
            continue
        unknown_m = _unknown_members(code, header, hal)
        if unknown_m:
            known_m = (_struct_member_names(header) | _struct_member_names(hal)
                       | _struct_member_names(code))
            fixes_m = _sure_member_renames(unknown_m, known_m)
            if fixes_m:
                code = _apply_renames(code, fixes_m)
                entry["content"] = _apply_renames(entry["content"], fixes_m)
                prev_sig, prev_code = _submission_sig(code), code
                unknown_m = [n for n in unknown_m if n not in fixes_m]
        if unknown_m and member_guard_rounds < 2:
            member_guard_rounds += 1
            res.tool_calls["guard_rejects"] = guard_rounds + member_guard_rounds
            say(f"   unknown struct members {unknown_m} -> rejected before compile")
            messages.append({"role": "user", "content":
                "Rejected BEFORE compiling (no attempt used): no struct in "
                f"{component}.h or hal.h declares these members: " + ", ".join(unknown_m) + ".\n"
                + "\n".join(_member_guard_lines(unknown_m, header, hal))
                + "\nUse only members the headers declare, then resend the COMPLETE driver in one ```c block."})
            continue
        res.attempts += 1
        ok, out = harness.check(code, res.attempts)
        if harness.renames:
            prev_code = _apply_renames(code, harness.renames)
            entry["content"] = _apply_renames(entry["content"], harness.renames)
        if restored and not focused:   # after the first line, the run's result signature
            head, _, rest = out.partition("\n")
            out = _clip(head + "\nNOTE: your answer left out " + ", ".join(restored) + "; the harness "
                   "kept your previous version of them (end of the file). Always resend the "
                   "COMPLETE file with every function of the header.\n" + rest, MAX_FEEDBACK_CHARS)
        if retyped:
            head, _, rest = out.partition("\n")
            out = _clip(head + "\nNOTE: the harness changed the return/parameter types of "
                   + ", ".join(retyped) + " to the exact header prototypes (your parameter names "
                   "kept). Copy the header prototypes exactly.\n" + rest, MAX_FEEDBACK_CHARS)
        if dropped:   # after the first line, the run's result signature
            head, _, rest = out.partition("\n")
            out = _clip(head + "\n" + _dropped_stores_note(dropped) + rest, MAX_FEEDBACK_CHARS)
        if grown:
            head, _, rest = out.partition("\n")
            out = _clip(head + "\nNOTE: these arrays were declared too small for your own code "
                   "(a crash); the harness enlarged them:\n  " + "\n  ".join(grown)
                   + "\nDeclare every array as large as the longest transfer into it and the "
                   "highest index you use.\n" + rest, MAX_FEEDBACK_CHARS)
        prev_out, focused, focus_tokens, shown_att = out, False, 0, res.attempts
        res.tests = _result_line(out)
        _record_passes(out, prev_code, res.attempts, contract, component, passed)
        log(turn=res.turns, kind="test", attempt=res.attempts, ok=ok, output=out)
        say(f"   attempt {res.attempts}: {res.tests}")
        if ok:
            res.success = True
            break
        budget = FIX_BUDGET
        score = _score(out)
        broken_streak = broken_streak + 1 if out.startswith(_BROKEN) else 0
        if _rolls_back(out, best and best[0], broken_streak):
            # Regression: roll the history back to the best code and its failures.
            _, best_att, best_code, best_out = best
            say(f"   regression vs attempt {best_att} -> rolled back to its code")
            res.tool_calls["rollbacks"] = res.tool_calls.get("rollbacks", 0) + 1
            entry["content"] = f"```c\n{best_code.rstrip()}\n```"
            prev_sig, prev_code, prev_out = _submission_sig(best_code), best_code, best_out
            head = lambda shown, bad=out: _regression_note(res.attempts, bad, best_att, shown)
            out, shown_att = best_out, best_att
            broken_streak = 0
        else:
            if not best or score >= best[0]:
                best = (score, res.attempts, prev_code, out)
            head = lambda shown: f"Test harness output for attempt {res.attempts}:\n```\n{shown}\n```\n"
        streaks = _fail_streaks(out, streaks)

        def hints(o: str, fn: str | None = None) -> list[str]:
            # fn: o is the view of that one function (_focus_view), which already lists its
            # failed checks; its contract is in the FOCUS request, and the hints that scan
            # the driver's bus reads only look at what the turn can change (_focus_code)
            whole = fn is None
            own_code = prev_code if whole else _focus_code(prev_code, contract, component, fn)
            pf = _persistent_fails(o, streaks, contract, component)
            hs = [h for h in (
                _lost_pass_hints(o, prev_code, passed),
                _bounds_hints(o, tested(), component, cfg),
                _short_read_hints(o, own_code, component, header),
                _byteswap_hints(o, prev_code),
                _register_coverage_hints(o, own_code, header),
                _raw_data_hints(o, prev_code, component, cfg),
                _layout_hints(o, prev_code, component, cfg),
                _dig_h_hints(o, component),
                _shift_overflow_hints(o, prev_code),
                _formula_hints(o, component, cfg, header, prev_code),
                _offset_hints(o, prev_code, contract, component),
                _overflow_hints(tested(), header, 3, out) if not whole else "",   # scan the FULL output: _focus_view cuts the UBSan lines that appear after RESULT
                _failing_contract(o, contract, component) if whole else "",
                _contract_reg_hints(o, prev_code, header, contract, component),
                _fail_const_hints(o, prev_code, header, contract, component),
                _store_hints(o, prev_code, header, contract, component),
                pf) if h]
            if not whole and pf:
                # Focus turns are where stalls happen (the whole-file answer did not fit), and
                # the STILL FAILING list is the one hint that counters resending code whose
                # checks failed again. It was whole-file-only, so a run that focused every
                # turn never saw it: mac bme280-20261115-003051 attempts 3-5 resent the same
                # calibration values (dig_T got 17664 28416 6144 three times) with focus on
                # init at every fix turn and no "failed N attempts in a row" section. It is
                # short, so put it first and let the room cap drop the big sections instead.
                hs.remove(pf)
                hs.insert(0, pf)
            return hs

        feedback = (head(out) + "".join(hints(out)) +
                    "Find the cause in the datasheet if needed, then resend the COMPLETE fixed "
                    "driver in one ```c block.")
        # Room left for feedback next to the system and task messages and the driver. When
        # the feedback does not fit beside a whole-file answer, _fit_context cuts it down to
        # the test verdicts (bme280-20261114-221815: 12.8k chars of feedback for 0.7k of room
        # at attempts 4, 6, 7 and 8 -> every hint dropped, the same 4/8 driver resent four
        # times). Ask for ONE function instead (_focus_view): its answer is shorter, so its
        # checks and hints fit; no datasheet excerpt would, so tools are off for that turn.
        fixed = (len(SYSTEM) + len(_task_prompt(component, header, hal, contract, 2))
                 + len(f"```c\n{prev_code}```") + FOCUS_MARGIN_CHARS)
        room = lambda tokens: _prompt_budget(cfg.num_ctx, sent_chars, sent_tokens, tokens) - fixed
        # Force focus if even minimal feedback won't fit with a whole-file answer:
        # the minimal prompt (system + task_level2 + driver) + whole-file answer > num_ctx.
        min_feedback_chars = 500  # minimum useful feedback (test verdicts)
        whole_file_fits = room(answer_tokens) >= min_feedback_chars
        # The one function is the failing one asked least often so far, not always the first:
        # mac bme280-20261115-015930 spent all 7 fix turns on bme280_init (calibration words
        # 6 -> 1 failed checks) while set_config (two writes in the wrong order) and read (no
        # datasheet formula at all) kept their attempt-2 code until the attempts ran out.
        view = (_focus_view(out, contract, focus_turns)
                if (not whole_file_fits or len(feedback) > room(answer_tokens)) else None)
        target = _func_defs(prev_code).get(f"{component}_{view[0]}") if view else None
        if target:
            ask = _focus_request(view[1], contract, component, view[0])
            tokens = int(len(target) / MIN_CHARS_PER_TOKEN)
            # the history shows the function to fix and the static helpers; the other API
            # functions are one line each (FOCUS_STUB) and their room goes to the hints
            shown = _focus_code(prev_code, contract, component, view[0], FOCUS_STUB)
            focus_room = room(tokens) + len(prev_code) - len(shown)
            if len(head(view[1])) + len(ask) <= focus_room:   # else even this cannot fit
                feedback = _focus_feedback(head(view[1]), hints(view[1], view[0]), ask, focus_room)
                entry["content"] = f"```c\n{shown.rstrip()}\n```"
                focused, focus_tokens, budget = True, tokens, 0
                focus_turns[view[0]] = focus_turns.get(view[0], 0) + 1
                res.tool_calls["focus_turns"] = res.tool_calls.get("focus_turns", 0) + 1
                say(f"   feedback too long for a whole-file turn -> asking for {component}_{view[0]} only")
        messages.append({"role": "user", "content": feedback})

    _keep_best(run_dir, component, res, best)
    res.seconds = round(time.perf_counter() - t0, 1)
    res.llm_seconds = round(res.llm_seconds, 1)
    (run_dir / "result.json").write_text(json.dumps(res.__dict__, indent=2))
    log(kind="end", **res.__dict__)
    trace.close()
    return res
