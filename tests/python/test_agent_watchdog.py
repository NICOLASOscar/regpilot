

def test_safe_stream_shrinks_on_context_overflow():
    from regpilot.agent import _safe_stream

    class C:
        n = 0

        def chat(self, messages, stream, **kw):
            C.n += 1
            if C.n == 1:
                raise RuntimeError("request (8192 tokens) exceeds the available context size (8192 tokens)")
            yield "ok"

    msgs = [{"role": "system", "content": "s"}, {"role": "user", "content": "u"},
            {"role": "tool", "content": "x" * 5000}]
    assert list(_safe_stream(C(), msgs, model="m")) == ["ok"]
    assert msgs[2]["content"].startswith("[elided")
