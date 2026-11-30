# RegPilot

https://github.com/user-attachments/assets/28d3d246-0e2b-41ce-b2ae-1de21ba65a2a

🎬 Vidéo de présentation (1:57, sous-titres FR) · [▶ sur YouTube](https://youtu.be/scYObd496xw) · [version pleine qualité + SRT (release)](https://github.com/NICOLASOscar/regpilot/releases/tag/video-pitch)

> Le copilote local qui lit les registres à ta place : une datasheet en entrée, un driver C qui compile et passe ses tests en sortie, avec les pages citées. 100 % local, aucune API cloud.

Projet pour l'ASUS Agent Computer Challenge (catégorie Developer).

[![CI](https://github.com/NICOLASOscar/regpilot/actions/workflows/ci.yml/badge.svg)](https://github.com/NICOLASOscar/regpilot/actions/workflows/ci.yml)

**En bref**

- **Ce que ça fait** : un agent local lit la datasheet (RAG avec n° de page), écrit le driver C, le compile avec gcc + sanitizers, le teste contre un mock des registres et se corrige seul.
- **Ce qui marche** : un driver BME280 complet (8/8 tests) écrit par Qwen3 4B, sur un MacBook Air M2 8 Go comme sur une RTX 5080. Le SX1272 (LoRa, 169 vérifications) n'est pas encore résolu.
- **Ce qu'on a appris** : sur plus de 200 runs mesurés, le modèle 4B fait aussi bien ou mieux que 8B et 14B ; c'est la boucle agent qui limite, pas la taille du modèle.
- **À vérifier en 1 minute, sans GPU** : `make check` recompile le driver écrit par l'agent et rejoue ses tests (voir [Vérifier sans GPU](#vérifier-sans-gpu)).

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

Sur la RTX 5080, les trois modèles tiennent en VRAM, et **le 4B n'est battu ni par le 8B ni par le 14B** : sur 66 runs à T=0,7, médiane de tests passés 6/5 (BME280/SX1272) pour le 4B, 4/0 pour le 8B, 0/0 pour le 14B. Plus gros ne veut pas dire meilleur : la limite vient de la boucle agent, pas du matériel. 6 campagnes (plus de 200 runs) ont mesuré les versions successives de la boucle : 0 réussite jusqu'à la campagne 4, puis 1 sur 44 avec les Lots A + B (BME280 8/8 en 148 s), 0 sur 17 sur le banc SX1272 corrigé.

Tableau des campagnes : [docs/campaigns.md](docs/campaigns.md) · données par run : [docs/data/](docs/data/) · rapport complet : [docs/hardware-study.pdf](docs/hardware-study.pdf).

## Installation

Prérequis : Python ≥ 3.10, gcc, [Ollama](https://ollama.com).

```bash
pip install -e .
ollama pull qwen3:4b-instruct-2507-q4_K_M && ollama pull nomic-embed-text
cp config.example.yaml config.yaml   # modèle, hôte Ollama, num_ctx, tentatives
```

Les datasheets ne sont pas versionnées (copyright). Téléchargez-les et placez-les dans `datasheets/` (voir [datasheets/README.md](datasheets/README.md) pour les versions et les SHA-256).

## Vérifier sans GPU

Sans Ollama ni datasheet, avec seulement Python et gcc :

```bash
pip install -e . pytest
make check
```

`make check` lance les tests Python de la boucle agent, compile les bancs de test C et les mocks, puis recompile le driver BME280 **écrit par l'agent** ([examples/bme280-m2/](examples/bme280-m2/) : code, `result.json` et `trace.jsonl` du run du 15/11 sur le M2) et rejoue ses tests sous AddressSanitizer/UBSan : `RESULT 8/8 tests passed (43/43 checks)`. La même vérification tourne en CI à chaque push.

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
- `examples/` : driver BME280 écrit par l'agent, avec sa trace complète
- `docs/` : architecture, campagnes, étude matérielle

## Limites connues

- Taux de réussite encore faible : BME280 réussi 1 fois sur 44 runs sur RTX 5080 (et 1 fois sur le M2) ; SX1272 0 réussite sur 17 runs sur le banc corrigé (au mieux 6/14 tests). Le seul succès SX1272 date de l'ancien banc, qui vérifiait des registres du SX1276.
- BME280 : les formules de compensation (entiers signés 32/64 bits) et l'indexation des octets de calibration restent le point dur (104 runs en échec avant le premier 8/8).
- Deux composants seulement, testés contre des mocks, pas encore sur carte réelle.
- Un run complet prend 30 à 40 min sur un M2 8 Go avec le modèle 4B.

## Licence

MIT
