"""Configuration loading (config.yaml, falling back to config.example.yaml)."""
from __future__ import annotations

from dataclasses import dataclass, field
import os
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent


@dataclass
class Config:
    model: str = "qwen3:4b-instruct-2507-q4_K_M"
    embed_model: str = "nomic-embed-text"
    ollama_host: str = "http://localhost:11434"
    num_ctx: int = 8192
    max_iterations: int = 8
    # Sampling. Default = deterministic protocol (greedy, fixed seed). Success-rate
    # campaigns set temperature > 0 and vary the seed per repetition.
    temperature: float = 0.0
    seed: int = 42
    chroma_dir: str = ".chroma"
    workspace_dir: str = "workspace"
    datasheet_dir: str = "datasheets"
    data_dir: str = "data"
    components: list[str] = field(default_factory=lambda: ["sx1272", "bme280"])

    def path(self, name: str) -> Path:
        p = Path(getattr(self, name))
        return p if p.is_absolute() else ROOT / p


_ENV = {"REGPILOT_OLLAMA_HOST": ("ollama_host", str),
        "REGPILOT_MODEL": ("model", str),
        "REGPILOT_NUM_CTX": ("num_ctx", int),
        "REGPILOT_TEMPERATURE": ("temperature", float),
        "REGPILOT_SEED": ("seed", int)}


def load_config(path: str | Path | None = None) -> Config:
    """Load YAML config; REGPILOT_* env vars override it (per-platform bench runs)."""
    path = path or os.environ.get("REGPILOT_CONFIG")
    candidates = [Path(path)] if path else [ROOT / "config.yaml", ROOT / "config.example.yaml"]
    cfg = Config()
    for c in candidates:
        if c.exists():
            raw = yaml.safe_load(c.read_text()) or {}
            known = {k: v for k, v in raw.items() if k in Config.__dataclass_fields__}
            cfg = Config(**known)
            break
    for var, (attr, cast) in _ENV.items():
        if os.environ.get(var):
            setattr(cfg, attr, cast(os.environ[var]))
    return cfg
