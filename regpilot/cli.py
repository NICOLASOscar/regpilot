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


@app.command()
def generate(component: str, model: str = typer.Option(None, help="Override the Ollama model"),
             iterations: int = typer.Option(None, help="Max compile/test attempts")):
    """Run the agent: datasheet -> driver -> compile -> tests -> fix."""
    from .agent import run_agent
    cfg = load_config()
    if model:
        cfg.model = model
    if iterations:
        cfg.max_iterations = iterations
    r = run_agent(component, cfg)
    typer.echo(f"\n{'SUCCESS' if r.success else 'FAILED'}: {r.tests} | {r.attempts} attempt(s), "
               f"{r.turns} turns, {r.seconds}s total ({r.llm_seconds}s LLM), "
               f"{r.tokens_gen} tokens generated | tools {r.tool_calls}\n-> {r.run_dir}")
    raise typer.Exit(0 if r.success else 1)


if __name__ == "__main__":
    app()
