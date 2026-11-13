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
