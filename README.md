# RegPilot

> Le copilote local qui lit les registres à ta place : une datasheet en entrée, un driver C qui compile et passe ses tests en sortie — avec les pages citées. 100 % local, aucune API cloud.

🚧 En développement pour l'ASUS Agent Computer Challenge (catégorie Developer).

## Installation (cible)

```bash
pip install -e .
ollama pull qwen3:4b && ollama pull nomic-embed-text
regpilot demo
```

## Structure

- `regpilot/` — agent, outils, ingestion, RAG, compilation
- `hal/` — HAL minimale + mocks SX1272 / BME280
- `tests/` — tests C écrits à la main (jamais par l'agent)
- `bench/` — tâches et résultats de benchmark
- `docs/` — architecture, plan

## Licence

MIT

## Étude matérielle

Voir [docs/hardware-study.pdf](docs/hardware-study.pdf) (source LaTeX : `docs/hardware-study.tex`, compilable avec `tectonic`).
