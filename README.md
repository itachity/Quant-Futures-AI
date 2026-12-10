# Quant-Futures-AI

Local-first futures research and paper trading platform (NautilusTrader + Databento).
Starting markets: MES, MNQ, MBT. Research proxies: ES, NQ, BTC.

## Status
- [ ] Phase 0: environment pinned, smoke test passes, keys protected
- [ ] Phase 1: data downloaded within budget, catalogs valid, replay passes

## Phase 0 and 1 commands (PowerShell, from the repository root)

```powershell
.venv\Scripts\Activate.ps1
python scripts/smoke_test.py          # offline engine check
python scripts/check_setup.py         # keys, Git safety, Databento login (free)
pytest -q                             # offline pipeline test with fake data

python scripts/resolve_contracts.py   # front-month contract map (free)
python scripts/estimate_cost.py --job pilot_definitions
python scripts/download_dbn.py  --job pilot_definitions --approve
python scripts/estimate_cost.py --job pilot_bars
python scripts/download_dbn.py  --job pilot_bars --approve
python scripts/build_catalog.py
python scripts/validate_catalog.py --catalog pilot
python scripts/replay_catalog.py   --catalog pilot --roots MES
# then the same estimate -> download for: definitions, bars_micro, bars_proxy, tbbo_recent
python scripts/build_catalog.py
python scripts/validate_catalog.py --hashes
python scripts/validate_catalog.py --catalog proxy
python scripts/replay_catalog.py
```

Never commit `config/api_keys.json` or anything under `data/`.
