"""Phase 0 smoke test: proves NautilusTrader is installed and a futures backtest runs.

Runs fully offline with made-up MES prices. Nothing is downloaded or paid for.
Usage:  python scripts/smoke_test.py
"""
from decimal import Decimal

import nautilus_trader
from nautilus_trader.backtest import BacktestEngine
from nautilus_trader.common import LogLevel
from nautilus_trader.config import BacktestEngineConfig, LoggerConfig, StrategyConfig
from nautilus_trader.execution import PerContractFeeModel
from nautilus_trader.model import (
    AccountType, AssetClass, Bar, BarType, Currency, FuturesContract, InstrumentId,
    Money, OmsType, OrderSide, Price, Quantity, Symbol, TraderId, Venue,
)
from nautilus_trader.trading import Strategy

NS = 1_000_000_000
START = 1_797_400_800 * NS  # 2026-12-16 14:00 UTC
VENUE = Venue("GLBX")
USD = Currency.from_str("USD")

MES = FuturesContract(
    instrument_id=InstrumentId.from_str("MESZ26.GLBX"),
    raw_symbol=Symbol("MESZ26"),
    asset_class=AssetClass.INDEX,
    underlying="MES",
    activation_ns=START - 90 * 86_400 * NS,
    expiration_ns=START + 2 * 86_400 * NS,
    currency=USD,
    price_precision=2,
    price_increment=Price.from_str("0.25"),
    multiplier=Quantity.from_int(5),
    lot_size=Quantity.from_int(1),
    ts_event=START,
    ts_init=START,
)
BAR_TYPE = BarType.from_str("MESZ26.GLBX-1-MINUTE-LAST-EXTERNAL")


def make_bars(n=60):
    bars, px = [], 6000.00
    for i in range(n):
        px += 0.25 if i % 3 else -0.25
        ts = START + (i + 1) * 60 * NS
        bars.append(Bar(BAR_TYPE, Price(px, 2), Price(px + 0.5, 2), Price(px - 0.5, 2),
                        Price(px + 0.25, 2), Quantity.from_int(100), ts, ts))
    return bars


class SmokeConfig(StrategyConfig):
    def __init__(self, *, instrument_id, bar_type, **_kwargs):
        super().__init__()
        self.instrument_id = instrument_id
        self.bar_type = bar_type


class SmokeStrategy(Strategy):
    """Buys 1 contract on bar 10 and closes it on bar 20."""

    def __init__(self, config):
        super().__init__(config)
        self.count = 0

    def on_start(self):
        self.subscribe_bars(self.config.bar_type)

    def on_bar(self, bar):
        self.count += 1
        if self.count == 10:
            order = self.order_factory.market(self.config.instrument_id, OrderSide.BUY, Quantity.from_int(1))
            self.submit_order(order)
        elif self.count == 20:
            self.close_all_positions(self.config.instrument_id)


def main():
    engine = BacktestEngine(config=BacktestEngineConfig(
        trader_id=TraderId("SMOKE-001"),
        logging=LoggerConfig(stdout_level=LogLevel.ERROR),
    ))
    engine.add_venue(
        venue=VENUE,
        oms_type=OmsType.NETTING,
        account_type=AccountType.MARGIN,
        base_currency=USD,
        starting_balances=[Money(25_000, USD)],
        fee_model=PerContractFeeModel(Money(0.62, USD)),  # placeholder all-in fee per contract per side
    )
    engine.add_instrument(MES)
    engine.add_data(make_bars())
    strategy = SmokeStrategy(SmokeConfig(instrument_id=MES.id, bar_type=BAR_TYPE))
    engine.add_strategy(strategy=strategy)
    engine.run()

    fills = engine.generate_order_fills_report()
    positions = engine.generate_positions_report()
    print(f"NautilusTrader {nautilus_trader.__version__}")
    print(f"bars seen: {strategy.count}, fills: {len(fills)}, positions: {len(positions)}")
    ok = strategy.count == 60 and len(fills) == 2 and len(positions) == 1
    engine.dispose()
    print("SMOKE TEST PASSED" if ok else "SMOKE TEST FAILED")
    raise SystemExit(0 if ok else 1)


if __name__ == "__main__":
    main()
