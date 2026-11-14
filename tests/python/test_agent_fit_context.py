from regpilot.agent import FIT_CUT, _fit_context, _prompt_chars


def _msgs(code_len: int, fb_len: int) -> list[dict]:
    code = "int f(void) {\n" + "    x = 1;\n" * (code_len // 11) + "}\n"
    fb = ("Test harness output for attempt 7:\n```\n" + "  FAIL check line\n" * (fb_len // 18)
          + "```\nREGRESSION ...\n```\n" + "RESULT 3/8\n" * 50
          + "\nFind the cause in the datasheet if needed, then resend the COMPLETE fixed driver in one ```c block.")
    return [{"role": "system", "content": "s" * 1000},
            {"role": "user", "content": "task" * 900},
            {"role": "assistant", "content": "Long explanation. " * 100 + "```c\n" + code + "```\nMore prose."},
            {"role": "user", "content": fb}]


def test_protected_tail_is_cut_to_fit():
    msgs = _msgs(5500, 9000)
    _fit_context(msgs, 12000, lambda lv: "task" * 800, 0)
    assert _prompt_chars(msgs) <= 12000
    assert msgs[2]["content"].startswith("```c\n") and "int f(void)" in msgs[2]["content"]
    fb = msgs[3]["content"]
    assert FIT_CUT in fb and fb.startswith("Test harness output for attempt 7:")
    assert fb.endswith("resend the COMPLETE fixed driver in one ```c block.")
    assert fb.rpartition("\n")[0].count("```") % 2 == 0   # closing request not inside a fence


def test_fitting_history_untouched():
    msgs = _msgs(1000, 500)
    before = [m["content"] for m in msgs]
    _fit_context(msgs, 100000, lambda lv: "t", 0)
    assert [m["content"] for m in msgs] == before


def _hinted_feedback() -> str:
    test_out = "\n".join(f"  FAIL check_measurement:{i}: value got {i}, want {i + 1}" for i in range(60))
    listing = "\n".join(f"var{i} = (var{i - 1} * {i}) >> 3;" for i in range(1, 60))
    return ("Test harness output for attempt 2:\n```\n" + test_out + "\nRESULT 4/8 tests passed\n```\n"
            "ONE-BYTE READS INTO WIDER DESTINATIONS: rd() reads exactly ONE register:\n"
            + "- `rd(dev, 0x88, &x)`: x is 2 bytes wide.\n" * 20
            + "REFERENCE FORMULAS: your computed values are wrong. Paste these:\n```c\n"
            + listing + "\n```\n"
            "REQUIRED BEHAVIOUR of the failing functions:\n" + "- step\n" * 30
            + "Find the cause in the datasheet if needed, then resend the COMPLETE fixed driver "
              "in one ```c block.")


def test_feedback_cut_keeps_code_blocks_whole():
    from regpilot.agent import _fit_feedback
    fb = _hinted_feedback()
    listing_start, listing_end = "var1 = (var0 * 1) >> 3;", "var59 = (var58 * 59) >> 3;"
    out = _fit_feedback(fb, len(fb) - 2000)
    assert len(out) <= len(fb) - 2000
    assert listing_start in out and listing_end in out          # code block never split
    assert "ONE-BYTE READS" not in out.split("[omitted")[0]     # prose hints go first
    assert "[omitted to fit the context window: ONE-BYTE READS INTO WIDER DESTINATIONS, " \
           "REQUIRED BEHAVIOUR]" in out
    assert out.startswith("Test harness output for attempt 2:\n```\n  FAIL check_measurement:0:")
    assert out.endswith("resend the COMPLETE fixed driver in one ```c block.")
    assert out.count("\n```") % 2 == 0                          # every fence closed


def test_feedback_cut_shortens_test_output_before_code_hints():
    from regpilot.agent import _fit_feedback
    fb = _hinted_feedback()
    out = _fit_feedback(fb, 3200)
    assert len(out) <= 3200
    assert "var59 = (var58 * 59) >> 3;" in out
    assert FIT_CUT.strip() in out and "FAIL check_measurement:0:" in out
    assert "FAIL check_measurement:59:" not in out
    assert out.count("\n```") % 2 == 0


def test_feedback_cut_drops_code_hint_last():
    from regpilot.agent import _fit_feedback
    fb = _hinted_feedback()
    out = _fit_feedback(fb, 1200)
    assert len(out) <= 1200
    assert "REFERENCE FORMULAS" in out.split("[omitted")[1]     # named, not silently lost
    assert out.endswith("resend the COMPLETE fixed driver in one ```c block.")


def test_feedback_cut_keeps_flagged_wrong_line_hint_last():
    """A prose hint naming a wrong driver statement (WRONG_MARK) outlives code-block hints:
    bme280-20261113-160030 (pc1050ti) lost RAW DATA BYTES ('adc_T ... <- WRONG') every time."""
    from regpilot.agent import WRONG_MARK, _fit_feedback
    fb = _hinted_feedback().replace(
        "REQUIRED BEHAVIOUR",
        "RAW DATA BYTES (registers vs. your bytes):\n"
        f"- adc_T = (buf[0] << 12): buf[0] = 0xF7 (raw pressure)  {WRONG_MARK}: not the raw temperature\n"
        "REQUIRED BEHAVIOUR")
    out = _fit_feedback(fb, 1500)
    assert len(out) <= 1500
    kept, _, omitted = out.partition("[omitted")
    assert WRONG_MARK in kept and "RAW DATA BYTES" not in omitted
    assert "REFERENCE FORMULAS" in omitted and "ONE-BYTE READS" in omitted
    assert out.endswith("resend the COMPLETE fixed driver in one ```c block.")
    assert out.count("\n```") % 2 == 0


def test_byte_register_map_survives_the_feedback_cut():
    """The per-field map names wrong driver statements, so it is flagged like RAW DATA BYTES:
    bme280-20261113-232148 (mac) attempts 3 and 7 would have lost it as plain prose."""
    from regpilot.agent import WRONG_MARK, _fit_feedback, _index_map_hints
    rows = [("0x88 / 0x89", "dig_T1", "[7:0] / [15:8]", "unsigned short")]
    code = ("int f(dev_t *dev) {\n  uint8_t buf[2];\n  hal_i2c_read(dev->addr, 0x88, buf, 2);\n"
            "  dev->calib.dig_T1 = (buf[0] << 8) | buf[1];\n  return 0;\n}\n")
    hint = _index_map_hints(code, rows, "")
    assert WRONG_MARK in hint.splitlines()[0]
    out = _fit_feedback(_hinted_feedback().replace("REQUIRED BEHAVIOUR", hint + "REQUIRED BEHAVIOUR"), 1800)
    kept, _, omitted = out.partition("[omitted")
    assert "Write: dig_T1 = (uint16_t)((buf[1] << 8) | buf[0]);" in kept
    assert "YOUR BYTE" not in omitted and "REFERENCE FORMULAS" in omitted


def test_feedback_cut_keeps_a_verdict_for_every_failing_test():
    """mac bme280-20261114-030946: the shortened test output stopped after the first failing
    test at every finished attempt, so the model never saw the checks of the later tests."""
    from regpilot.agent import _fit_feedback
    out_txt = ("[PASS] init_ok\n"
               + "".join(f"  FAIL test_words:{k}: word {k}: got 1 want 2\n" for k in range(30))
               + "[FAIL] words\n"
               "  FAIL test_config_order:108: A must be written BEFORE B\n"
               "  FAIL test_config_order:110: never became effective\n"
               "[FAIL] config_order\n"
               + "".join(f"  FAIL check_value:{k}: got 1, want 2\n" for k in range(30))
               + "[FAIL] read_values\n"
               "  FAIL test_read_burst:171: must be read in ONE burst read\n"
               "[FAIL] read_burst\n"
               "RESULT 1/5 tests passed (3/66 checks)\n"
               + "x.c:9:1: runtime error: signed integer overflow\n" * 20)
    fb = (f"Test harness output for attempt 2:\n```\n{out_txt}```\n"
          "YOUR MAP (statements of your driver <- WRONG):\n" + "- a = b; <- WRONG\n" * 40
          + "Find the cause in the datasheet if needed, then resend the COMPLETE fixed driver "
          "in one ```c block.")
    out = _fit_feedback(fb, 1800)
    assert len(out) <= 1800
    for line in ("FAIL test_words:0:", "[FAIL] words", "A must be written BEFORE B",
                 "FAIL check_value:0:", "[FAIL] read_values", "must be read in ONE burst read",
                 "RESULT 1/5 tests passed"):
        assert line in out
    assert "FAIL test_words:29:" not in out and "runtime error" not in out
    assert FIT_CUT.strip() in out and out.count("\n```") % 2 == 0
    assert "- a = b; <- WRONG" in out


def _rollback_feedback() -> str:
    from regpilot.agent import _regression_note
    checks = "\n".join(f"  FAIL check_measurement:{i}: raw T={i}: temperature {i}, want {i + 1} (0.01 degC)"
                       for i in range(30))
    best = ("[PASS] init_ok\n  FAIL test_words:9: dig_H4: got 1 want 2\n[FAIL] words\n" + checks
            + "\n[FAIL] read_compensation\n[PASS] soft_reset\nRESULT 2/4 tests passed (9/43 checks)\n"
            + "drv.c:9:1: runtime error: signed integer overflow\n" * 4)
    worse = ("[PASS] init_ok\n  FAIL test_reset:5: reset value never written\n[FAIL] soft_reset\n"
             + checks + "\nRESULT 1/4 tests passed (5/43 checks)")
    listing = "\n".join(f"var{i} = (var{i - 1} * {i}) >> 3;" for i in range(1, 80))
    return (_regression_note(7, worse, 5, best)
            + "REFERENCE FORMULAS: your computed values are wrong. Paste these:\n```c\n"
            + listing + "\n```\n"
            "REQUIRED BEHAVIOUR of the failing functions:\n" + "- step\n" * 30
            + "Find the cause in the datasheet if needed, then resend the COMPLETE fixed driver "
              "in one ```c block.")


def test_rollback_feedback_shortens_quoted_best_output_before_dropping_formulas():
    """mac bme280-20261114-110656: after each rollback the REGRESSION note's quoted best
    output stayed whole and the REFERENCE FORMULAS listing was dropped instead."""
    from regpilot.agent import _fit_feedback
    fb = _rollback_feedback()
    limit = len(fb) - 2600
    out = _fit_feedback(fb, limit)
    assert len(out) <= limit
    assert "var1 = (var0 * 1) >> 3;" in out and "var79 = (var78 * 79) >> 3;" in out
    assert "REFERENCE FORMULAS" not in out.split("[omitted")[-1]
    assert "REGRESSION: attempt 7" in out and "Start from THAT code" in out
    # the best run keeps a verdict for every test, the discarded one its first lines
    for line in ("[FAIL] words", "FAIL test_words:9: dig_H4: got 1 want 2", "[FAIL] read_compensation",
                 "[PASS] soft_reset", "RESULT 2/4 tests passed (9/43 checks)",
                 "Test harness output for attempt 7:", "[FAIL] soft_reset"):
        assert line in out
    assert "runtime error" not in out
    assert out.count("\n```") % 2 == 0
    assert out.endswith("resend the COMPLETE fixed driver in one ```c block.")


def test_digest_counts_its_cut_markers():
    from regpilot.agent import _digest_test_output
    text = "Test harness output for attempt 2:\n```\n" + "\n".join(
        f"  FAIL test_{t}:{i}: value got {i}, want {i + 1}\n" * 6 + f"[FAIL] {t}"
        for i, t in enumerate("abcdefgh")) + "\nRESULT 0/8 tests passed (0/48 checks)\n```"
    for limit in range(900, len(text), 97):
        assert len(_digest_test_output(text, limit)) <= limit
