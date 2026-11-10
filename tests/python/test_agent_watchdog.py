"""LLM server watchdog: a stalled/crawling Ollama host ends the run with a diagnosis."""
import json

import httpx

from regpilot import agent
from regpilot.config import Config


def test_too_slow_thresholds():
    assert agent._too_slow(10, agent.STREAM_GRACE_S - 1) == ""          # still in grace
    assert agent._too_slow(4000, 240) == ""                              # healthy (16 tok/s)
    assert agent._too_slow(int(3.9 * 600), 600) == ""                   # slowest real host seen
    diag = agent._too_slow(48, 540)                                      # observed hang
    assert diag.startswith("LLM SERVER TOO SLOW") and "0.09 tok/s" in diag


def test_server_timeout_ends_run_with_result(tmp_path, monkeypatch):
    class StalledClient:
        def __init__(self, **kw):
            assert kw["timeout"].read == agent.HTTP_READ_TIMEOUT_S      # never wait forever

        def chat(self, **kw):
            raise httpx.ReadTimeout("no data")
            yield

    monkeypatch.setattr(agent.ollama, "Client", StalledClient)
    cfg = Config(workspace_dir=str(tmp_path))
    res = agent.run_agent("sx1272", cfg, run_name="stall", verbose=False)
    assert not res.success and res.attempts == 0 and res.turns == 1
    assert res.tests.startswith("LLM SERVER TIMEOUT")
    saved = json.loads((tmp_path / "stall" / "result.json").read_text())
    assert saved["tool_calls"] == {"infra_aborts": 1}
    kinds = [json.loads(l)["kind"] for l in (tmp_path / "stall" / "trace.jsonl").open()]
    assert kinds == ["infra", "end"]
