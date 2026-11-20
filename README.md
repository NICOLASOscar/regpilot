# RegPilot

[![Vidéo de présentation RegPilot (1:57)](docs/img/video-thumb.jpg)](https://github.com/NICOLASOscar/regpilot/releases/download/video-pitch/regpilot-pitch.mp4)

🎬 **[Vidéo de présentation (1:57, sous-titres FR)](https://github.com/NICOLASOscar/regpilot/releases/download/video-pitch/regpilot-pitch.mp4)** · [page de la release](https://github.com/NICOLASOscar/regpilot/releases/tag/video-pitch)

> Le copilote local qui lit les registres à ta place : une datasheet en entrée, un driver C qui compile et passe ses tests en sortie, avec les pages citées. 100 % local, aucune API cloud.

Projet pour l'ASUS Agent Computer Challenge (catégorie Developer).

![Démo : run BME280 réel, accéléré](docs/img/demo-bme280.gif)

*Rejeu accéléré d'un run réel (campagne 5, 16/11, RTX 5080 louée) : 6 recherches dans la datasheet, 7 tentatives, 8/8 tests en 148 s. Chaque ligne vient du `trace.jsonl` du run ; GIF généré par `bench/replay_gif.py`, sans appel au LLM.*

## Pourquoi

Écrire un driver, c'est passer des heures dans une datasheet de 130 pages à chercher des adresses de registres, des masques de bits et des formules de conversion. En entreprise, ce firmware est souvent confidentiel : pas question de l'envoyer à une API cloud. RegPilot fait tourner tout l'agent sur la machine du développeur.

## Fonctionnement

```
datasheets (PDF) ──► 1. INGESTION  PyMuPDF → chunks + n° de page → embeddings (Ollama) → ChromaDB
demande ─────────► 2. AGENT      LLM local (Ollama), appel d'outils natif, boucle écrite à la main
                      outils : search_datasheet · read_page · write_file · compile (gcc) · run_tests · finish
                      erreurs de compilation / tests ──► retour au LLM ──► correction (N tentatives max)
                   3. SORTIE     .c / .h + rapport (pages citées, tests, tentatives)
```

Les tests C sont écrits à la main, jamais par l'agent. Ils tournent contre un mock qui simule la carte des registres du composant (valeurs de reset de la datasheet, journal des écritures SPI/I²C) et sont compilés avec `-fsanitize=address,undefined`. Détails : [docs/architecture.md](docs/architecture.md).

## Résultats

| Composant | Bus | Meilleur résultat | Modèle | Machine |
|---|---|---|---|---|
| Semtech SX1272 (LoRa), banc corrigé | SPI | ❌ 0 réussite sur 17 runs, au mieux 6/14 tests (130/169 vérifications) | Qwen3 4B Q4_K_M | RTX 5080 16 Go (louée) |
| Semtech SX1272 (LoRa), ancien banc ⚠️ | SPI | 14/14 tests (90/90 vérifications), 7 tentatives, 38 min — banc qui vérifiait des registres du SX1276, voir l'erratum | Qwen3 4B Q4_K_M | MacBook Air M2 8 Go |
| Bosch BME280 (capteur) | I²C | ✅ **8/8 tests (43/43 vérifications)**, 7 tentatives, 17 min | Qwen3 4B Q4_K_M | MacBook Air M2 8 Go |
| Bosch BME280 (capteur) | I²C | ✅ **8/8 tests (43/43 vérifications)**, 7 tentatives, 2 min 30 (1 réussite sur 44 runs, campagne 5) | Qwen3 4B Q4_K_M | RTX 5080 16 Go (louée) |

Ces résultats viennent de la branche `autoloop`. Une boucle d'amélioration y relance l'agent et corrige la boucle agent ou le harnais après chaque série d'échecs, sans changer le modèle. Le run SX1272 réussi a été lancé au commit `a3ed24e`, après 43 runs en échec ; le run BME280 réussi au commit `1c65b7b`, après 104 runs en échec. Ce sont des premiers succès, pas encore des taux de réussite. Le 18 novembre, le banc SX1272 s'est révélé reprendre des registres du SX1276 ; il a été réécrit d'après la datasheet SX1272 (14 tests, 169 vérifications, la référence écrite à la main les passe tous), et le driver du 12 novembre ne compile pas avec le banc corrigé (erratum, section 2 de [l'étude](docs/hardware-study.pdf)).

### Étude matérielle

Débit de génération de Qwen3 (Q4_K_M, Ollama), mesuré par `bench/speed.py` :

| Machine | Qwen3 4B | Qwen3 8B | Qwen3 14B |
|---|---|---|---|
| GTX 1050 Ti 4 Go | 4–11 tok/s (VRAM partielle) | — | — |
| MacBook Air M2 8 Go | 19–27 tok/s | — | — |
| RTX 3060 12 Go (prêtée) | ~88 tok/s | ~53 tok/s | ~33 tok/s (20–25 en run complet) |
| RTX 5080 16 Go (louée) | 171–197 tok/s | ~96 tok/s | ~80 tok/s |

Sur la RTX 5080, les trois modèles tiennent entièrement en VRAM. Une campagne de 18 runs (4B/8B/14B × 2 composants × 3) lancée avec une version plus ancienne de la boucle agent n'a produit aucun driver complet : la limite venait de la boucle, pas du matériel. Une troisième campagne sur la même carte, avec la boucle du commit `851e10f` à T=0,7 et 11 graines par configuration (3 modèles × 2 composants, 66 runs valides), n'en a produit aucun non plus : 0 réussite sur 66, et le 4B n'y est pas battu par le 8B ni le 14B (tests passés, médiane par configuration BME280/SX1272 : 4B 6/5, 8B 4/0, 14B 0/0). Les deux succès à T=0 sur le M2 (SX1272 14/14, BME280 8/8) ne disent donc rien de la robustesse de la boucle. Deux campagnes ont ensuite mesuré les correctifs de la boucle sur la même carte : avec le Lot A (commit `b64a9c7`, 66 runs), 0 réussite ; avec les Lots A et B (commit `65cc595`, 4B et 8B, 44 runs), 1 réussite : Qwen3 4B produit un driver BME280 qui passe 8 tests sur 8. C'est le premier driver complet obtenu sur la RTX 5080. Le SX1272 reste bloqué (au plus 9 tests sur 14 sur l'ancien banc, qui vérifiait des registres du SX1276). Sur le banc SX1272 corrigé, une sixième campagne (commit `965cdc8`, 4B et 8B, 17 runs sur 24 prévus, arrêtée au plafond de 3 h de pod) donne 0 réussite : au mieux 6 tests sur 14 avec le 4B ; le 8B ne livre aucun driver qui compile. Données par run : [campagne 3](docs/data/rtx5080_campaign3.csv), [campagne 4](docs/data/rtx5080_campaign4.csv), [campagne 5](docs/data/rtx5080_campaign5.csv), [campagne 6](docs/data/rtx5080_campaign6.csv). Rapport complet : [docs/hardware-study.pdf](docs/hardware-study.pdf) (source `docs/hardware-study.tex`, compilable avec `tectonic`).

## Installation

Prérequis : Python ≥ 3.10, gcc, [Ollama](https://ollama.com).

```bash
pip install -e .
ollama pull qwen3:4b-instruct-2507-q4_K_M && ollama pull nomic-embed-text
cp config.example.yaml config.yaml   # modèle, hôte Ollama, num_ctx, tentatives
```

Les datasheets ne sont pas versionnées (copyright). Téléchargez-les et placez-les dans `datasheets/` (voir [datasheets/README.md](datasheets/README.md) pour les versions et les SHA-256).

## Utilisation

```bash
regpilot ingest                       # indexe les datasheets
regpilot search sx1272 "RegFrf"       # recherche dans la datasheet (pages citées)
regpilot page sx1272 85               # affiche une page
regpilot generate sx1272              # agent : driver → compilation → tests → correction
regpilot generate bme280 --model qwen3:8b --iterations 12
```

Le driver, les journaux et le rapport du run sont écrits dans `workspace/`.

## Structure

- `regpilot/` : agent, outils, ingestion, RAG, CLI
- `specs/` : en-têtes `.h` imposés au driver (API à implémenter)
- `hal/` : HAL minimale + mocks SX1272 / BME280
- `tests/` : tests C écrits à la main
- `bench/` : mesures de débit, évaluation du RAG, résultats (`bench/results/`)
- `docs/` : architecture, étude matérielle

## Limites connues

- Un seul run réussi par composant pour l'instant : le taux de réussite reste à mesurer.
- BME280 : les formules de compensation (entiers signés 32/64 bits) et l'indexation des octets de calibration restent le point dur (104 runs en échec avant le premier 8/8).
- Deux composants seulement, testés contre des mocks, pas encore sur carte réelle.
- Un run complet prend 30 à 40 min sur un M2 8 Go avec le modèle 4B.

## Licence

MIT
