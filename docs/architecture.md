# Architecture

```
datasheets (PDF) ──► 1. INGESTION  PyMuPDF → chunks + n° de page → embeddings (Ollama) → ChromaDB
demande ─────────► 2. AGENT      LLM local (Ollama), appel d'outils natif, boucle écrite à la main
                      outils : search_datasheet · read_page · write_file · compile (gcc) · run_tests (mock SPI/I2C) · finish
                      erreurs de compilation / tests ──► retour au LLM ──► correction (N itérations max)
                   3. SORTIE     .c / .h + rapport (pages citées, tests, itérations)
```

Principe : aucune API cloud. Les tests C sont écrits à la main et exécutés contre un mock
qui simule la carte des registres du composant (valeurs de reset de la datasheet + journal des écritures).
