"""A stand-in for databento.Historical that serves synthetic CME-like data.

Lets the whole Phase 1 pipeline run offline in tests, with no key and no cost.
Prices are made up. Sessions follow CME Globex hours (Sun-Fri 17:00-16:00 CT).
"""
from __future__ import annotations

import datetime as dt
import hashlib
from zoneinfo import ZoneInfo

import databento_dbn as d
import zstandard
from databento_dbn import Schema, SType

CT = ZoneInfo("America/Chicago")
FIX = 10**9
NS = 10**9
MONTHS = "FGHJKMNQUVXZ"
SPECS = {  # root: (tick, multiplier, quarterly?, base price)
    "MES": (0.25, 5, True, 6000.0), "MNQ": (0.25, 2, True, 21000.0), "MBT": (5.0, 0.1, False, 90000.0),
    "ES": (0.25, 50, True, 2500.0), "NQ": (0.25, 20, True, 7000.0), "BTC": (5.0, 5, False, 9000.0),
}
CALLS = {"get_range": 0, "get_cost": 0}


def _ts(t: dt.datetime) -> int:
    return int(t.timestamp()) * NS


def _contracts(root: str, start: dt.date, end: dt.date):
    """(raw_symbol, instrument_id, front_start, front_end, expiration) for each contract."""
    quarterly = SPECS[root][2]
    out, y, m = [], start.year, start.month
    prev_roll = start
    while prev_roll < end:
        if quarterly and m % 3:
            m += 1
            if m > 12:
                y, m = y + 1, 1
            continue
        roll = dt.date(y, m, 10)
        exp = dt.date(y, m, 18)
        if roll > prev_roll:
            raw = f"{root}{MONTHS[m - 1]}{y % 10}"
            iid = int(hashlib.sha256(raw.encode()).hexdigest()[:7], 16)
            out.append((raw, iid, prev_roll, min(roll, end), exp))
            prev_roll = roll
        m += 1
        if m > 12:
            y, m = y + 1, 1
    return out


class _Metadata:
    def list_datasets(self):
        return ["GLBX.MDP3"]

    def get_dataset_range(self, dataset):
        return {"start": "2010-06-06T00:00:00Z", "end": "2026-12-09T00:00:00Z"}

    def list_publishers(self):
        return [{"publisher_id": 1, "dataset": "GLBX.MDP3", "venue": "GLBX", "description": "CME Globex MDP 3.0"}]

    def get_billable_size(self, dataset, start, end=None, symbols=None, schema="trades", stype_in="raw_symbol", **_):
        days = (dt.date.fromisoformat(end) - dt.date.fromisoformat(start)).days
        return days * {"definition": 500, "ohlcv-1m": 80_000, "tbbo": 2_000_000}[schema]

    def get_cost(self, **kw):
        CALLS["get_cost"] += 1
        return self.get_billable_size(**kw) / 1e9 * {"definition": 2.0, "ohlcv-1m": 1.0, "tbbo": 3.0}[kw["schema"]]


class _Symbology:
    def resolve(self, dataset, symbols, stype_in, stype_out, start_date, end_date=None):
        s, e = dt.date.fromisoformat(str(start_date)), dt.date.fromisoformat(str(end_date))
        result = {}
        if stype_in == "continuous":
            for sym in symbols:
                root = sym.split(".")[0]
                result[sym] = [{"d0": a.isoformat(), "d1": b.isoformat(), "s": str(iid)}
                               for _, iid, a, b, _ in _contracts(root, s, e)]
        else:
            lookup = {str(iid): raw for root in SPECS for raw, iid, *_ in _contracts(root, s, e)}
            for sym in symbols:
                result[str(sym)] = [{"d0": s.isoformat(), "d1": e.isoformat(), "s": lookup[str(sym)]}]
        return {"result": result, "not_found": [], "partial": [], "message": "OK", "status": 0}


class _Timeseries:
    def get_range(self, dataset, schema, stype_in, symbols, start, end, path, **_):
        CALLS["get_range"] += 1
        raw = symbols[0]
        root = raw[:-2]
        tick, mult, _, base = SPECS[root]
        s, e = dt.date.fromisoformat(start), dt.date.fromisoformat(end)
        con = {c[0]: c for c in _contracts(root, s - dt.timedelta(days=120), e + dt.timedelta(days=120))}[raw]
        iid, exp = con[1], con[4]
        t0 = _ts(dt.datetime.combine(s, dt.time(), dt.timezone.utc))
        t1 = _ts(dt.datetime.combine(e, dt.time(), dt.timezone.utc))
        recs = []
        if schema == "definition":
            recs.append(d.InstrumentDefMsg(
                publisher_id=1, instrument_id=iid, ts_event=t0, ts_recv=t0,
                min_price_increment=int(tick * FIX), display_factor=FIX, raw_symbol=raw, asset=root,
                security_type="FUT", instrument_class=d.InstrumentClass.FUTURE,
                security_update_action=d.SecurityUpdateAction.ADD,
                expiration=_ts(dt.datetime.combine(exp, dt.time(14, 30), dt.timezone.utc)),
                activation=_ts(dt.datetime(2019, 1, 1, tzinfo=dt.timezone.utc)), currency="USD", exchange="XCME",
                unit_of_measure_qty=int(mult * FIX), min_lot_size_round_lot=1, cfi="FFICSX", group=root[:2],
                underlying=root, unit_of_measure="IPNT"))
        else:
            step = 60 if schema == "ohlcv-1m" else 600
            px = base
            t = dt.datetime.combine(s, dt.time(), dt.timezone.utc)
            t_end = dt.datetime.combine(e, dt.time(), dt.timezone.utc)
            while t + dt.timedelta(seconds=step) < t_end:
                t += dt.timedelta(seconds=step)
                lt = t.astimezone(CT)
                closed = (lt.weekday() == 5 or (lt.weekday() == 4 and lt.hour >= 16)
                          or (lt.weekday() == 6 and lt.hour < 17) or lt.hour == 16)
                if closed:
                    continue
                px += tick if (t.minute % 3) else -tick
                P = int(round(px / tick) * tick * FIX)
                if schema == "ohlcv-1m":
                    recs.append(d.OHLCVMsg(rtype=d.RType.OHLCV_1M, publisher_id=1, instrument_id=iid,
                                           ts_event=_ts(t) - 60 * NS, open=P, high=P + int(tick * FIX),
                                           low=P - int(tick * FIX), close=P, volume=7))
                else:
                    recs.append(d.MBP1Msg(publisher_id=1, instrument_id=iid, ts_event=_ts(t), price=P, size=1,
                                          action=d.Action.TRADE, side=d.Side.ASK, depth=0, ts_recv=_ts(t), flags=128,
                                          levels=d.BidAskPair(bid_px=P - int(tick * FIX), ask_px=P, bid_sz=4,
                                                              ask_sz=2, bid_ct=1, ask_ct=1)))
        mapping = [_N(raw_symbol=raw, intervals=[_N(start_date=s, end_date=e, symbol=str(iid))])]
        meta = d.Metadata(dataset=dataset, start=t0, end=t1, stype_in=SType.RAW_SYMBOL, stype_out=SType.INSTRUMENT_ID,
                          schema=Schema(schema), symbols=[raw], mappings=mapping)
        blob = bytes(meta.encode()) + b"".join(bytes(r) for r in recs)
        with open(path, "wb") as f:
            f.write(zstandard.ZstdCompressor().compress(blob))


class _N:
    def __init__(self, **kw):
        self.__dict__.update(kw)


class FakeHistorical:
    def __init__(self, key=None, *_, **__):
        assert key and key.startswith("db-"), "fake client still requires a key-shaped string"
        self.metadata, self.symbology, self.timeseries = _Metadata(), _Symbology(), _Timeseries()
