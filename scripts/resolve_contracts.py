"""Find which dated contract was the front month on each day (free).

Uses Databento symbology.resolve (not billed) on the volume-ranked continuous
symbol <ROOT>.v.0, then maps each instrument id back to its real contract code.
Writes data/manifests/contracts_<ROOT>.csv, which later jobs use so that every
download is for a real dated contract (e.g. MESZ6), never a continuous symbol.

Usage:  python scripts/resolve_contracts.py              (all roots)
        python scripts/resolve_contracts.py --roots MES
"""
from __future__ import annotations

import argparse
import datetime as dt

import databento as db

from quant_futures.manifest import Manifest
from quant_futures.settings import load_api_key, load_data_config, path_from_config, root_spec, to_date


def _intervals(resp: dict, symbol: str) -> list[dict]:
    result = resp.get("result", {})
    if symbol not in result:
        raise RuntimeError(f"Databento could not resolve {symbol}: not_found={resp.get('not_found')} "
                           f"message={resp.get('message')}")
    return result[symbol]


def resolve_root(client: db.Historical, dataset: str, root: str, start: dt.date, end: dt.date) -> list[dict]:
    cont = f"{root}.v.0"
    resp = client.symbology.resolve(dataset=dataset, symbols=[cont], stype_in="continuous",
                                    stype_out="instrument_id", start_date=start, end_date=end)
    windows: dict[str, list[dt.date]] = {}
    for iv in _intervals(resp, cont):
        if not iv.get("s"):
            continue
        d0, d1 = to_date(iv["d0"]), to_date(iv["d1"])
        w = windows.setdefault(str(iv["s"]), [d0, d1])
        w[0], w[1] = min(w[0], d0), max(w[1], d1)

    ids = sorted(windows, key=lambda i: windows[i][0])
    resp2 = client.symbology.resolve(dataset=dataset, symbols=ids, stype_in="instrument_id",
                                     stype_out="raw_symbol", start_date=start, end_date=end)
    rows = []
    for iid in ids:
        f0, f1 = windows[iid]
        raw = None
        for iv in _intervals(resp2, iid):
            if to_date(iv["d0"]) < f1 and to_date(iv["d1"]) > f0:
                raw = iv["s"]
                break
        if not raw:
            raise RuntimeError(f"No contract code found for instrument id {iid} ({root}) in {f0}..{f1}")
        if not raw.startswith(root) or "-" in raw or " " in raw:
            raise RuntimeError(f"Unexpected contract code {raw!r} for {root}; stop and check.")
        rows.append({"root": root, "raw_symbol": raw, "instrument_id": iid,
                     "front_start": f0.isoformat(), "front_end": f1.isoformat()})
    return rows


def main() -> None:
    cfg = load_data_config()
    ap = argparse.ArgumentParser()
    ap.add_argument("--roots", nargs="*", default=[*cfg["markets"], *cfg["proxies"]])
    args = ap.parse_args()

    client = db.Historical(load_api_key("databento"))
    manifest = Manifest(path_from_config(cfg, "manifest_path"))
    for root in args.roots:
        spec = root_spec(cfg, root)
        rows = resolve_root(client, cfg["dataset"], root, spec["start"], spec["end"])
        p = manifest.save_contracts(root, rows)
        print(f"{root}: {len(rows)} contracts, {rows[0]['raw_symbol']} ({rows[0]['front_start']}) "
              f"to {rows[-1]['raw_symbol']} ({rows[-1]['front_end']}) -> {p.name}")
        dupes = {r["raw_symbol"] for r in rows if sum(x["raw_symbol"] == r["raw_symbol"] for x in rows) > 1}
        if dupes:
            print(f"  WARNING: contract code reused by several ids: {sorted(dupes)}. Check before downloading.")


if __name__ == "__main__":
    main()
