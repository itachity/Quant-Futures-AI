"""Check the catalogs before any research uses them (Phase 1 exit gate).

Checks: instrument specs, timestamps, duplicates, bar sanity, crossed quotes,
coverage of each contract's front-month window, unexplained gaps, and that
every download is accounted for. Writes data/manifests/validation_<catalog>.txt
and gaps_<catalog>.csv.

Usage:  python scripts/validate_catalog.py                 (main catalog)
        python scripts/validate_catalog.py --catalog proxy
        python scripts/validate_catalog.py --catalog pilot
        python scripts/validate_catalog.py --hashes        (also re-hash raw files; slower)
"""
from __future__ import annotations

import argparse
import datetime as dt
import os
from decimal import Decimal
from pathlib import Path
from zoneinfo import ZoneInfo

os.environ.setdefault("POLARS_UNKNOWN_EXTENSION_TYPE_BEHAVIOR", "load_as_storage")
import polars as pl  # noqa: E402
import yaml

from quant_futures.manifest import Manifest, sha256_file
from quant_futures.settings import load_data_config, path_from_config, repo_root, root_spec, to_date

CT = ZoneInfo("America/Chicago")


class Report:
    def __init__(self):
        self.lines, self.failures, self.warnings = [], 0, 0

    def ok(self, msg): self.lines.append(f"PASS  {msg}")
    def fail(self, msg): self.failures += 1; self.lines.append(f"FAIL  {msg}")
    def warn(self, msg): self.warnings += 1; self.lines.append(f"WARN  {msg}")
    def info(self, msg): self.lines.append(f"      {msg}")


def read_dir(path: Path) -> pl.DataFrame:
    files = sorted(path.glob("*.parquet"))
    return pl.concat([pl.read_parquet(f) for f in files], how="vertical_relaxed") if files else pl.DataFrame()


def classify_gap(a: dt.datetime, b: dt.datetime, known: set[str]) -> str:
    """Why is there no data between a and b? (exchange time)"""
    la, lb = a.astimezone(CT), b.astimezone(CT)
    if la.date().isoformat() in known or lb.date().isoformat() in known:
        return "known"
    # CME Globex: daily halt 16:00-17:00 CT; weekend Fri 16:00 to Sun 17:00 CT.
    if la.weekday() == 4 and lb.weekday() == 6 and la.hour >= 15 and lb.time() <= dt.time(17, 5):
        return "weekend"
    if la.date() == lb.date() and la.time() >= dt.time(15, 0) and lb.time() <= dt.time(17, 5):
        return "daily_halt"
    return "review"


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--catalog", choices=["main", "proxy", "pilot"], default="main")
    ap.add_argument("--hashes", action="store_true")
    args = ap.parse_args()

    cfg = load_data_config()
    manifest = Manifest(path_from_config(cfg, "manifest_path"))
    raw_dir = path_from_config(cfg, "raw_path")
    cat = {"main": path_from_config(cfg, "catalog_path"), "proxy": path_from_config(cfg, "proxy_catalog_path"),
           "pilot": repo_root() / "data" / "catalog_pilot"}[args.catalog]
    known = set((yaml.safe_load((repo_root() / "config" / "known_gaps.yaml").read_text()) or {}).keys())
    known = {str(k) for k in known}
    rep = Report()
    gap_rows = []

    built = manifest.built()
    entries = [e for e in manifest.verified().values()
               if (args.catalog == "pilot") == e["job"].startswith("pilot")
               and (args.catalog == "pilot" or root_spec(cfg, e["root"])["is_proxy"] == (args.catalog == "proxy"))]
    roots = sorted({e["root"] for e in entries})
    if not entries:
        rep.fail("no verified downloads for this catalog")

    # 1) Manifest: every bought file exists, is unchanged, and was converted.
    for e in entries:
        p = raw_dir / e["path"]
        if not p.exists():
            rep.fail(f"missing raw file {e['path']}")
        elif args.hashes and sha256_file(p) != e["sha256"]:
            rep.fail(f"checksum changed: {e['path']}")
        if e["sha256"] not in built:
            rep.fail(f"not converted into catalog: {e['path']} (run build_catalog.py)")
    rep.ok(f"{len(entries)} downloads recorded for {', '.join(roots) or '-'}"
           + (" (checksums verified)" if args.hashes else ""))

    # 2) Instruments match the contract specs.
    ins = read_dir_all(cat / "data" / "futures_contract")
    by_raw = {r["raw_symbol"]: r for r in ins.iter_rows(named=True)} if len(ins) else {}
    for root in roots:
        spec = root_spec(cfg, root)
        contracts = manifest.load_contracts(root)
        need = {e["raw_symbol"] for e in entries if e["root"] == root}
        bad = []
        for raw in sorted(need):
            r = by_raw.get(raw)
            if r is None:
                rep.fail(f"{raw}: no instrument definition in catalog")
                continue
            if Decimal(r["multiplier"]) != Decimal(str(spec["multiplier"])) or Decimal(r["price_increment"]) != Decimal(str(spec["tick"])):
                bad.append(f"{raw} mult={r['multiplier']} tick={r['price_increment']}")
        (rep.fail if bad else rep.ok)(f"{root}: contract specs (x{spec['multiplier']}, tick {spec['tick']})" + (f" mismatches: {bad}" if bad else ""))

        # 3) Bars per contract.
        for c in contracts:
            raw = c["raw_symbol"]
            if raw not in by_raw:
                continue
            iid = by_raw[raw]["id"]
            f0 = dt.datetime.combine(to_date(c["front_start"]), dt.time(), dt.timezone.utc)
            f1 = dt.datetime.combine(to_date(c["front_end"]), dt.time(), dt.timezone.utc)
            bdir = cat / "data" / "bars" / f"{iid}-1-MINUTE-LAST-EXTERNAL"
            if bdir.exists():
                check_bars(rep, gap_rows, root, iid, read_dir(bdir), f0, f1, spec, known)
            for kind in ("quotes", "trades"):
                d = cat / "data" / kind / iid
                if d.exists():
                    check_ticks(rep, iid, kind, read_dir(d))

    # Write outputs.
    out = manifest.dir
    pl.DataFrame(gap_rows or None, schema=["root", "instrument_id", "gap_start_utc", "gap_end_utc", "minutes", "reason"],
                 orient="row").write_csv(out / f"gaps_{args.catalog}.csv")
    review = [g for g in gap_rows if g[5] == "review"]
    if review:
        dates = sorted({g[2][:10] for g in review})
        rep.fail(f"{len(review)} unexplained gaps on {len(dates)} dates: {', '.join(dates[:12])}"
                 + (" ..." if len(dates) > 12 else "") + f"  (see gaps_{args.catalog}.csv; explain in config/known_gaps.yaml)")
    else:
        rep.ok("no unexplained gaps")
    summary = f"\n{rep.failures} failed, {rep.warnings} warnings"
    text = "\n".join(rep.lines) + summary + ("\nCATALOG VALID" if rep.failures == 0 else "\nCATALOG NOT VALID")
    (out / f"validation_{args.catalog}.txt").write_text(text, encoding="utf-8")
    print(text)
    raise SystemExit(0 if rep.failures == 0 else 1)


def read_dir_all(path: Path) -> pl.DataFrame:
    if not path.exists():
        return pl.DataFrame()
    frames = [read_dir(d) for d in sorted(path.iterdir()) if d.is_dir()]
    frames = [f for f in frames if len(f)]
    return pl.concat(frames, how="vertical_relaxed").unique(subset=["id"], keep="last") if frames else pl.DataFrame()


def check_bars(rep, gap_rows, root, iid, df, f0, f1, spec, known):
    if df.is_empty():
        rep.fail(f"{iid}: bar files are empty")
        return
    ts = df["ts_event"]
    if not ts.is_sorted():
        rep.fail(f"{iid}: bars out of time order")
        df = df.sort("ts_event")
    dupes = df.height - df["ts_event"].n_unique()
    bad = df.filter((pl.col("low") > pl.min_horizontal("open", "close")) | (pl.col("high") < pl.max_horizontal("open", "close"))
                    | (pl.col("low") <= 0) | (pl.col("volume") <= 0)).height
    front = df.filter((pl.col("ts_event") >= f0) & (pl.col("ts_event") < f1))
    msg = f"{iid}: {df.height} bars, {front.height} in front window {f0.date()}..{f1.date()}"
    problems = []
    if dupes:
        problems.append(f"{dupes} duplicate timestamps")
    if bad:
        problems.append(f"{bad} bars with impossible OHLC/volume")
    if front.is_empty():
        problems.append("no bars in front-month window")
    (rep.fail if problems else rep.ok)(msg + (f" -- {'; '.join(problems)}" if problems else ""))
    if front.height < 2:
        return
    t = front["ts_event"].to_list()
    limit = dt.timedelta(minutes=int(spec["max_gap_minutes"]))
    for a, b in zip(t, t[1:]):
        if b - a > limit:
            gap_rows.append((root, iid, a.isoformat(), b.isoformat(), int((b - a).total_seconds() // 60),
                             classify_gap(a, b, known)))
    first, last = t[0], t[-1]
    if first - f0 > dt.timedelta(days=4) or f1 - last > dt.timedelta(days=4):
        rep.warn(f"{iid}: front window starts/ends without data (first {first}, last {last})")


def check_ticks(rep, iid, kind, df):
    if df.is_empty():
        rep.warn(f"{iid}: {kind} files are empty")
        return
    problems = []
    if not df["ts_event"].is_sorted():
        problems.append("out of time order")
    exact_dupes = df.height - df.unique().height
    if exact_dupes:
        # Identical trades at the same nanosecond can be genuine; report, do not fail.
        rep.warn(f"{iid}: {exact_dupes} identical {kind} rows (check against Databento if large)")
    if kind == "quotes":
        crossed = df.filter(pl.col("bid_price") > pl.col("ask_price")).height
        if crossed:
            problems.append(f"{crossed} crossed quotes (bid > ask)")
    (rep.fail if problems else rep.ok)(f"{iid}: {df.height} {kind}" + (f" -- {'; '.join(problems)}" if problems else ""))


if __name__ == "__main__":
    main()
