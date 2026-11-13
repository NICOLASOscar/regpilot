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
    assert fb.split(FIT_CUT)[0].count("```") % 2 == 0   # closing request not inside a fence


def test_fitting_history_untouched():
    msgs = _msgs(1000, 500)
    before = [m["content"] for m in msgs]
    _fit_context(msgs, 100000, lambda lv: "t", 0)
    assert [m["content"] for m in msgs] == before
