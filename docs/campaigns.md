# Campagnes de mesure (RTX 5080 louée)

Toutes les campagnes tournent sur la même carte (RTX 5080 16 Go, Qwen3 Q4_K_M via Ollama). Chaque ligne est une version de la boucle agent ; le modèle ne change pas entre les lignes.

| Campagne | Commit | Modèles | Runs | Réussites | Remarque |
|---|---|---|---|---|---|
| 1–2 | ancienne boucle | 4B / 8B / 14B | 18 | 0 | la limite venait de la boucle, pas du matériel |
| 3 | `851e10f` (T=0,7, 11 graines) | 4B / 8B / 14B | 66 | 0 | médiane tests passés BME280/SX1272 : 4B 6/5, 8B 4/0, 14B 0/0 — le 4B n'est pas battu |
| 4 | `b64a9c7` (Lot A) | 4B / 8B / 14B | 66 | 0 | |
| 5 | `65cc595` (Lots A + B) | 4B / 8B | 44 | **1** | Qwen3 4B, BME280 8/8 en 148 s : premier driver complet sur la RTX 5080 |
| 6 | `965cdc8` (banc SX1272 corrigé) | 4B / 8B | 17 / 24 | 0 | arrêtée au plafond de 3 h de pod ; 4B au mieux 6/14, 8B aucun driver qui compile |

Les deux succès à T=0 sur le MacBook Air M2 (SX1272 14/14 sur l'ancien banc, BME280 8/8) ne disent rien de la robustesse de la boucle : ce sont des premiers succès, pas des taux de réussite.

## Détail

Sur la RTX 5080, les trois modèles tiennent entièrement en VRAM. Une campagne de 18 runs (4B/8B/14B × 2 composants × 3) lancée avec une version plus ancienne de la boucle agent n'a produit aucun driver complet : la limite venait de la boucle, pas du matériel. Une troisième campagne sur la même carte, avec la boucle du commit `851e10f` à T=0,7 et 11 graines par configuration (3 modèles × 2 composants, 66 runs valides), n'en a produit aucun non plus : 0 réussite sur 66, et le 4B n'y est pas battu par le 8B ni le 14B (tests passés, médiane par configuration BME280/SX1272 : 4B 6/5, 8B 4/0, 14B 0/0). Les deux succès à T=0 sur le M2 (SX1272 14/14, BME280 8/8) ne disent donc rien de la robustesse de la boucle. Deux campagnes ont ensuite mesuré les correctifs de la boucle sur la même carte : avec le Lot A (commit `b64a9c7`, 66 runs), 0 réussite ; avec les Lots A et B (commit `65cc595`, 4B et 8B, 44 runs), 1 réussite : Qwen3 4B produit un driver BME280 qui passe 8 tests sur 8. C'est le premier driver complet obtenu sur la RTX 5080. Le SX1272 reste bloqué (au plus 9 tests sur 14 sur l'ancien banc, qui vérifiait des registres du SX1276). Sur le banc SX1272 corrigé, une sixième campagne (commit `965cdc8`, 4B et 8B, 17 runs sur 24 prévus, arrêtée au plafond de 3 h de pod) donne 0 réussite : au mieux 6 tests sur 14 avec le 4B ; le 8B ne livre aucun driver qui compile. Données par run : [campagne 3](data/rtx5080_campaign3.csv), [campagne 4](data/rtx5080_campaign4.csv), [campagne 5](data/rtx5080_campaign5.csv), [campagne 6](data/rtx5080_campaign6.csv). Rapport complet : [hardware-study.pdf](hardware-study.pdf) (source `hardware-study.tex`, compilable avec `tectonic`).

## Données

- Données par run : [campagne 3](data/rtx5080_campaign3.csv), [campagne 4](data/rtx5080_campaign4.csv), [campagne 5](data/rtx5080_campaign5.csv), [campagne 6](data/rtx5080_campaign6.csv)
- Rapport complet : [hardware-study.pdf](hardware-study.pdf) (source `hardware-study.tex`, compilable avec `tectonic`)
