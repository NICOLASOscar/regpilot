from regpilot.agent import DUP_CALL_MSG, _drop_stubs, _fit_context, _prompt_chars

ELIDED_TOOL = "[elided: older datasheet excerpt, re-query if needed]"
REQUEST = "Find the cause in the datasheet if needed, then resend the COMPLETE fixed driver in one ```c block."


def _call(query: str, result: str) -> list[dict]:
    return [{"role": "assistant", "content": "",
             "tool_calls": [{"function": {"name": "search_datasheet", "arguments": {"query": query}}}]},
            {"role": "tool", "content": result, "tool_name": "search_datasheet"}]


def _feedback() -> str:
    listing = "\n".join(f"var{i} = (var{i - 1} * {i}) >> 3;" for i in range(1, 60))
    return ("Test harness output for attempt 7:\n```\n  FAIL check:1: temperature 1, want 2\n"
            "RESULT 7/8 tests passed\n```\n"
            "REFERENCE FORMULAS: your computed values are wrong. Paste these:\n```c\n"
            + listing + "\n```\n" + REQUEST)


def _late_history() -> list[dict]:
    """A late attempt: 20 elided searches and 6 superseded attempts before the latest driver."""
    msgs = [{"role": "system", "content": "s" * 1000}, {"role": "user", "content": "task " * 600}]
    for a in range(6):
        for q in range(3):
            msgs += _call(f"register layout and bit fields of calibration word {a}.{q} with pages", ELIDED_TOOL)
        msgs += [{"role": "assistant", "content": "[previous version of the driver, superseded]"},
                 {"role": "user", "content": "[elided: older harness feedback]"}]
    msgs += [{"role": "assistant", "content": "```c\nint f(void) {\n" + "    x = 1;\n" * 500 + "}\n```"},
             {"role": "user", "content": _feedback()}]
    return msgs


def test_dead_history_is_dropped_before_the_feedback_is_cut():
    msgs = _late_history()
    live = sum(len(m["content"]) for m in msgs[:2] + msgs[-2:])
    assert _prompt_chars(msgs) > live + 3000          # the stubs alone weigh > 3k chars
    _fit_context(msgs, live + 200, lambda lv: "task " * 600, 0)
    assert _prompt_chars(msgs) <= live + 200
    assert [m["role"] for m in msgs] == ["system", "user", "assistant", "user"]
    assert msgs[3]["content"] == _feedback()          # REFERENCE FORMULAS still complete
    assert msgs[1]["content"] == "task " * 600        # task not compacted either


def test_live_messages_are_kept():
    live_call = _call("compensation formulas", "[p. 25]\nvar1 = adc_T >> 3;")
    dup_call = _call("compensation formulas", DUP_CALL_MSG)
    nudge = {"role": "user", "content": "Research budget used. Do not call tools."}
    head = [{"role": "system", "content": "s"}, {"role": "user", "content": "task"}]
    tail = [{"role": "assistant", "content": "```c\nint f(void) { return 0; }\n```"},
            {"role": "user", "content": _feedback()}]
    msgs = (head + _call("old query", ELIDED_TOOL) + live_call
            + [{"role": "assistant", "content": "[elided: older answer]"},
               {"role": "assistant", "content": "[truncated answer, discarded]"}]
            + tail + _call("fresh but elided", ELIDED_TOOL) + dup_call + [nudge])
    _drop_stubs(msgs)
    assert msgs == head + live_call + tail + dup_call + [nudge]


def test_call_with_one_live_result_is_kept_whole():
    two = {"role": "assistant", "content": "", "tool_calls": [
        {"function": {"name": "search_datasheet", "arguments": {"query": "a"}}},
        {"function": {"name": "read_page", "arguments": {"page": 3}}}]}
    msgs = [{"role": "system", "content": "s"}, {"role": "user", "content": "task"}, two,
            {"role": "tool", "content": ELIDED_TOOL, "tool_name": "search_datasheet"},
            {"role": "tool", "content": "[bme280 p. 3]\ntext", "tool_name": "read_page"}]
    before = [dict(m) for m in msgs]
    _drop_stubs(msgs)
    assert msgs == before


def test_fitting_history_keeps_its_stubs():
    msgs = _late_history()
    before = [dict(m) for m in msgs]
    _fit_context(msgs, 10 ** 6, lambda lv: "t", 0)
    assert msgs == before
