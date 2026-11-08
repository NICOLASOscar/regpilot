# Datasheets

Les PDF ne sont pas versionnés (copyright Semtech / Bosch). Télécharger depuis les sites officiels :

- **SX1272** (Semtech) — https://www.semtech.com/products/wireless-rf/lora-connect/sx1272
- **BME280** (Bosch Sensortec) — https://www.bosch-sensortec.com/products/environmental-sensors/humidity-sensors-bme280/

Placer les fichiers ici sous `sx1272.pdf` et `bme280.pdf`.

## Versions used (reproducibility)

| File | Document | Pages | SHA-256 |
|---|---|---|---|
| `sx1272.pdf` | Semtech SX1272/73 datasheet Rev. 4, Jan 2019 | 129 | `a0d4ffd52cbfed95ee6614a91c2c590fededbc08eaa3c248ae158b6b3dd5f02b` |
| `bme280.pdf` | Bosch BME280 datasheet rev. 1.24, Feb 2024 | 60 | `a2ccdb449fec94380742fe8eec851a11d9bd4142252d332b34682b4deecd7d89` |

Then: `regpilot ingest` (index), `regpilot search sx1272 "RegFrf"`, `python bench/eval_retrieval.py`.
