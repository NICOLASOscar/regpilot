from regpilot.config import Config, load_config
from regpilot.agent import _sampling_options


def test_default_is_greedy_fixed_seed():
    o = _sampling_options(Config())
    assert o["temperature"] == 0 and o["seed"] == 42 and "top_p" not in o


def test_env_overrides_seed_and_temperature(monkeypatch, tmp_path):
    cfg_file = tmp_path / "c.yaml"
    cfg_file.write_text("num_ctx: 4096\n")
    monkeypatch.setenv("REGPILOT_SEED", "3")
    monkeypatch.setenv("REGPILOT_TEMPERATURE", "0.7")
    cfg = load_config(cfg_file)
    o = _sampling_options(cfg)
    assert (o["seed"], o["temperature"], o["top_p"], o["top_k"], o["num_ctx"]) == (3, 0.7, 0.8, 20, 4096)
