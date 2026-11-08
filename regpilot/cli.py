"""RegPilot command line."""
from __future__ import annotations

import time

import typer

from .config import load_config

app = typer.Typer(add_completion=False, help="Local datasheet-to-driver agent.")


@app.command()
def ingest(component: list[str] = typer.Argument(None, help="Components (default: all in config)")):
    """Index datasheets into ChromaDB (page-anchored chunks)."""
    from .ingest import ingest as run
    cfg = load_config()
    for c in component or cfg.components:
        t = time.perf_counter()
        r = run(c, cfg)
        typer.echo(f"{c}: {r['pages']} pages, {r['chunks']} chunks in {time.perf_counter() - t:.1f}s")


@app.command()
def search(component: str, query: str, k: int = 5):
    """Search a datasheet; prints cited passages."""
    from .retrieve import search as run
    for h in run(component, query, load_config(), k=k):
        typer.echo(f"── {h.cite()}  ({h.score:.4f})\n{h.text[:500]}\n")


@app.command()
def page(component: str, number: int):
    """Print one cleaned datasheet page."""
    from .retrieve import read_page
    typer.echo(read_page(component, number, load_config()))


if __name__ == "__main__":
    app()
