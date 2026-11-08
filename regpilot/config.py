"""Configuration loading (config.yaml, falling back to config.example.yaml)."""
from __future__ import annotations

from dataclasses import dataclass, field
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
    chroma_dir: str = ".chroma"
    workspace_dir: str = "workspace"
    datasheet_dir: str = "datasheets"
    data_dir: str = "data"
    components: list[str] = field(default_factory=lambda: ["sx1272", "bme280"])

    def path(self, name: str) -> Path:
        p = Path(getattr(self, name))
        return p if p.is_absolute() else ROOT / p


def load_config(path: str | Path | None = None) -> Config:
    candidates = [Path(path)] if path else [ROOT / "config.yaml", ROOT / "config.example.yaml"]
    for c in candidates:
        if c.exists():
            raw = yaml.safe_load(c.read_text()) or {}
            known = {k: v for k, v in raw.items() if k in Config.__dataclass_fields__}
            return Config(**known)
    return Config()
