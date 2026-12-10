"""Convert verified DBN downloads into NautilusTrader ParquetDataCatalogs.

  data/catalog        MES, MNQ, MBT (real micro contracts, used for simulated trading)
  data/catalog_proxy  ES, NQ, BTC   (research history only)
  data/catalog_pilot  anything from pilot_* jobs (throwaway test)

Each DBN file is converted once (tracked by checksum in catalog_built.jsonl).
Every record must belong to the dated contract that was requested.

Usage:  python scripts/build_catalog.py
"""
from __future__ import annotations

from collections import defaultdict
from pathlib import Path

from nautilus_trader.adapters.databento import DatabentoDataLoader
from nautilus_trader.model import FuturesContract
from nautilus_trader.persistence import ParquetDataCatalog

from quant_futures.manifest import Manifest, now_utc
from quant_futures.settings import load_data_config, path_from_config, repo_root, root_spec

MARKET_SCHEMAS = ("ohlcv-1m", "tbbo")


def catalog_name(cfg: dict, entry: dict) -> str:
    if entry["job"].startswith("pilot"):
        return "pilot"
    return "proxy" if root_spec(cfg, entry["root"])["is_proxy"] else "main"


def catalog_path(cfg: dict, name: str) -> Path:
    if name == "pilot":
        p = repo_root() / "data" / "catalog_pilot"
        p.mkdir(parents=True, exist_ok=True)
        return p
    return path_from_config(cfg, "proxy_catalog_path" if name == "proxy" else "catalog_path")


def load_market_file(loader: DatabentoDataLoader, path: Path, schema: str) -> dict[str, list]:
    if schema == "ohlcv-1m":
        return {"bars": loader.load_bars(path)}
    if schema == "tbbo":
        # One TBBO file gives both the trade and the best bid/ask just before it.
        return {"quotes": loader.load_quotes(path), "trades": loader.load_tbbo_trades(path)}
    raise ValueError(f"Unsupported schema {schema}")


def main() -> None:
    cfg = load_data_config()
    manifest = Manifest(path_from_config(cfg, "manifest_path"))
    raw_dir = path_from_config(cfg, "raw_path")
    pub = path_from_config(cfg, "publishers_file")
    if not pub.exists():
        raise SystemExit(f"{pub} missing. Run: python scripts/check_setup.py")

    groups: dict[str, list[dict]] = defaultdict(list)
    for e in manifest.verified().values():
        groups[catalog_name(cfg, e)].append(e)
    built = manifest.built()

    for name, entries in groups.items():
        cat_dir = catalog_path(cfg, name)
        catalog = ParquetDataCatalog(str(cat_dir))
        loader = DatabentoDataLoader(publishers_filepath=str(pub))

        # 1) Definitions first: the loader needs them for price precision and contract years.
        latest: dict[str, FuturesContract] = {}
        for e in sorted((e for e in entries if e["schema"] == "definition"), key=lambda e: e["start"]):
            for ins in loader.load_instruments(raw_dir / e["path"], use_exchange_as_venue=False):
                if isinstance(ins, FuturesContract):
                    latest[str(ins.raw_symbol)] = ins
        # Only contracts with market data need a definition; a definition-only gap is just reported.
        wanted = {e["raw_symbol"] for e in entries if e["schema"] in MARKET_SCHEMAS}
        missing = sorted(s for s in wanted if s not in latest)
        if missing:
            raise SystemExit(f"[{name}] no definition for {missing}, which have market data. "
                             "Re-run the definitions job for them before building.")
        no_def = sorted({e["raw_symbol"] for e in entries if e["schema"] == "definition"} - set(latest))
        if no_def:
            print(f"[{name}] note: Databento returned no definition for {no_def} "
                  "(fine while you have no market data for them)")
        instruments = [latest[s] for s in sorted(set(latest) & ({e["raw_symbol"] for e in entries}))]
        if instruments and any(e["sha256"] not in built for e in entries if e["schema"] == "definition"):
            catalog.write_instruments(instruments)
            for e in entries:
                if e["schema"] == "definition" and e["sha256"] not in built:
                    manifest.add_built({"sha256": e["sha256"], "path": e["path"], "catalog": name, "at": now_utc()})
            print(f"[{name}] wrote {len(instruments)} instrument definitions")

        # 2) Market data, one DBN file at a time.
        todo = [e for e in entries if e["schema"] in MARKET_SCHEMAS and e["sha256"] not in built]
        for i, e in enumerate(sorted(todo, key=lambda e: (e["raw_symbol"], e["start"])), 1):
            expected = str(latest[e["raw_symbol"]].id)
            data = load_market_file(loader, raw_dir / e["path"], e["schema"])
            counts = {}
            for kind, items in data.items():
                ids = {str(x.bar_type.instrument_id) if kind == "bars" else str(x.instrument_id) for x in items}
                if ids - {expected}:
                    raise SystemExit(f"{e['path']}: found {sorted(ids)} but expected only {expected}. Stopping.")
                if items:
                    getattr(catalog, f"write_{kind}")(items)
                counts[kind] = len(items)
            manifest.add_built({"sha256": e["sha256"], "path": e["path"], "catalog": name,
                                "instrument_id": expected, "counts": counts, "at": now_utc()})
            print(f"[{name}] {i}/{len(todo)} {expected} {e['schema']} {e['start']}..{e['end']} {counts}")
        if not todo:
            print(f"[{name}] market data already up to date")


if __name__ == "__main__":
    main()
