from regpilot.agent import DUP_CALL_MSG, KEEP_TOOL_RESULTS, _elide, _still_shown


def _tool(text):
    return {"role": "tool", "content": text, "tool_name": "read_page"}


def test_duplicate_replies_do_not_evict_datasheet_excerpts():
    excerpts = [_tool(f"page {i} text") for i in range(KEEP_TOOL_RESULTS)]
    msgs = [{"role": "system", "content": "s"}, {"role": "user", "content": "task"},
            *excerpts, *[_tool(DUP_CALL_MSG) for _ in range(3)]]
    _elide(msgs)
    assert all(_still_shown(m) for m in excerpts)


def test_repeated_call_is_refused_only_while_its_result_is_shown():
    shown = _tool("page 93 text")
    assert _still_shown(shown)
    msgs = [{"role": "system", "content": "s"}, {"role": "user", "content": "task"}, shown,
            *[_tool(f"page {i}") for i in range(KEEP_TOOL_RESULTS)]]
    _elide(msgs)                    # older than the keep window: elided in place
    assert not _still_shown(shown)  # so the same call must be executed again
    assert not _still_shown(None)
