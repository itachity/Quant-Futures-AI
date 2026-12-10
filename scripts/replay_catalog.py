"""Replay catalog data through NautilusTrader's BacktestEngine (Phase 1 exit gate).

For each root, picks a front-month contract and a few days, loads the
instrument, bars and (if present) quotes/trades from the catalog, and replays
them through the engine. Passes when every event arrives once, in time order.

Usage:  python scripts/replay_catalog.py                         (MES, MNQ, MBT, last 5 days of data)
        python scripts/replay_catalog.py --catalog pilot --roots MES
        python scripts/replay_catalog.py --roots MES --start 2026-03-02 --end 2026-03-07
"""
from __future__ import annotations

import argparse
import datetime as dt

from nautilus_trader.backtest import BacktestEngine
from nautilus_trader.common import LogLevel
from nautilus_trader.config import BacktestEngineConfig, LoggerConfig, StrategyConfig
from nautilus_trader.execution import PerContractFeeModel
from nautilus_trader.model import AccountType, BarType, Currency, Money, NautilusDataType, OmsType, TraderId, Venue
from nautilus_trader.persistence import ParquetDataCatalog
from nautilus_trader.trading import Strategy

from quant_futures.settings import load_data_config, path_from_config, repo_root


class CounterConfig(StrategyConfig):
    def __init__(self, *, instrument_id, bar_type, ticks: bool, **_kwargs):
        super().__init__()
        self.instrument_id = instrument_id
        self.bar_type = bar_type
        self.ticks = ticks


class ReplayCounter(Strategy):
    """Counts events and checks they never go back in time. Places no orders."""

    def __init__(self, config):
        super().__init__(config)
        self.n = {"bars": 0, "quotes": 0, "trades": 0}
        self.last_ts = 0
        self.backwards = 0

    def on_start(self):
        self.subscribe_bars(self.config.bar_type)
        if self.config.ticks:
            self.subscribe_quotes(self.config.instrument_id)
            self.subscribe_trades(self.config.instrument_id)

    def _seen(self, kind, ts):
        self.n[kind] += 1
        if ts < self.last_ts:
            self.backwards += 1
        self.last_ts = max(self.last_ts, ts)

    def on_bar(self, bar): self._seen("bars", bar.ts_event)
    def on_quote(self, quote): self._seen("quotes", quote.ts_event)
    def on_trade(self, trade): self._seen("trades", trade.ts_event)


DAY = 86_400 * 10**9


def ns(d: dt.date) -> int:
    return int(dt.datetime.combine(d, dt.time(), dt.timezone.utc).timestamp()) * 10**9


def fmt(t: int) -> str:
    return dt.datetime.fromtimestamp(t / 1e9, dt.timezone.utc).strftime("%Y-%m-%d %H:%M")


def main() -> None:
    cfg = load_data_config()
    ap = argparse.ArgumentParser()
    ap.add_argument("--catalog", choices=["main", "proxy", "pilot"], default="main")
    ap.add_argument("--roots", nargs="*", default=list(cfg["markets"]))
    ap.add_argument("--start")
    ap.add_argument("--end")
    args = ap.parse_args()

    path = {"main": path_from_config(cfg, "catalog_path"), "proxy": path_from_config(cfg, "proxy_catalog_path"),
            "pilot": repo_root() / "data" / "catalog_pilot"}[args.catalog]
    catalog = ParquetDataCatalog(str(path))
    instruments = {str(i.id): i for i in catalog.instruments()}
    all_ok = True

    for root in args.roots:
        # Pick the contract with the most recent bars for this root.
        cands = [iid for iid, i in instruments.items() if str(i.underlying) == root]
        bar_ids = {iid: (path / "data" / "bars" / f"{iid}-1-MINUTE-LAST-EXTERNAL") for iid in cands}
        cands = [iid for iid in cands if bar_ids[iid].exists()]
        if not cands:
            print(f"FAIL  {root}: no bars in {args.catalog} catalog")
            all_ok = False
            continue
        iid = max(cands, key=lambda x: max(p.name for p in bar_ids[x].glob("*.parquet")))
        instrument = instruments[iid]
        bar_type = BarType.from_str(f"{iid}-1-MINUTE-LAST-EXTERNAL")

        if args.start and args.end:
            start, end = ns(dt.date.fromisoformat(args.start)), ns(dt.date.fromisoformat(args.end))
        else:
            last = catalog.query_last_timestamp(NautilusDataType.Bar, str(bar_type))
            start, end = last - 5 * DAY, last + 1

        bars = catalog.query_bars([str(bar_type)], start=start, end=end)
        quotes = catalog.query_quotes([iid], start=start, end=end)
        trades = catalog.query_trades([iid], start=start, end=end)
        ticks = bool(quotes or trades)

        engine = BacktestEngine(config=BacktestEngineConfig(
            trader_id=TraderId("REPLAY-001"), logging=LoggerConfig(stdout_level=LogLevel.ERROR)))
        usd = Currency.from_str("USD")
        engine.add_venue(venue=Venue("GLBX"), oms_type=OmsType.NETTING, account_type=AccountType.MARGIN,
                         base_currency=usd, starting_balances=[Money(25_000, usd)],
                         fee_model=PerContractFeeModel(Money(0, usd)))
        engine.add_instrument(instrument)
        for batch in (bars, quotes, trades):
            if batch:
                engine.add_data(batch)
        counter = ReplayCounter(CounterConfig(instrument_id=instrument.id, bar_type=bar_type, ticks=ticks))
        engine.add_strategy(strategy=counter)
        engine.run()
        engine.dispose()

        expected = {"bars": len(bars), "quotes": len(quotes), "trades": len(trades)}
        ok = counter.n == expected and counter.backwards == 0 and len(bars) > 0
        all_ok &= ok
        span = f"{fmt(start)} to {fmt(end)} UTC"
        print(f"{'PASS' if ok else 'FAIL'}  {root} {iid} {span}: replayed {counter.n} "
              f"(catalog {expected}), out-of-order {counter.backwards}")

    print("REPLAY OK" if all_ok else "REPLAY FAILED")
    raise SystemExit(0 if all_ok else 1)


if __name__ == "__main__":
    main()
