"""Buy and verify the requests in a priced plan. Dry run unless --approve.

Every file is checked (schema, symbol, dates, record count), hashed, and recorded
in data/manifests/downloads.jsonl. A request already recorded there is never
bought again, so re-running after an interruption is safe.

Usage:  python scripts/download_dbn.py --job pilot_bars            (dry run)
        python scripts/download_dbn.py --job pilot_bars --approve  (buys, asks you to confirm)
"""
from __future__ import annotations

import argparse
import datetime as dt
import os
from pathlib import Path

import databento as db

from quant_futures.manifest import Manifest, now_utc, sha256_file
from quant_futures.plans import budget_lines
from quant_futures.settings import fmt_local, load_api_key, load_data_config, path_from_config, to_date


def raw_file_path(raw_dir: Path, r: dict) -> Path:
    return raw_dir / r["schema"] / r["root"] / f"{r['raw_symbol']}_{r['start']}_{r['end']}.{r['schema']}.dbn.zst"


def verify_file(path: Path, r: dict) -> dict:
    """Open the DBN file and confirm it is exactly what was requested."""
    store = db.DBNStore.from_file(path)
    problems = []
    if str(store.schema) != r["schema"]:
        problems.append(f"schema {store.schema} != {r['schema']}")
    if str(store.stype_in) != "raw_symbol" or list(store.symbols) != r["symbols"]:
        problems.append(f"symbols {store.symbols} ({store.stype_in}) != {r['symbols']}")
    if store.start.date() != to_date(r["start"]) or (store.end and store.end.date() != to_date(r["end"])):
        problems.append(f"range {store.start}..{store.end} != {r['start']}..{r['end']}")
    arr = store.to_ndarray()
    n = len(arr)
    first = last = None
    if n:
        ts = arr["ts_event"]
        first = dt.datetime.fromtimestamp(int(ts.min()) / 1e9, dt.timezone.utc).isoformat()
        last = dt.datetime.fromtimestamp(int(ts.max()) / 1e9, dt.timezone.utc).isoformat()
        if r["schema"] != "definition" and int(ts.max()) >= int(store.end.value) + 60 * 10**9:
            problems.append(f"records after requested end ({last})")
    if problems:
        raise ValueError("; ".join(problems))
    return {"records": n, "first_ts": first, "last_ts": last}


def main() -> None:
    cfg = load_data_config()
    ap = argparse.ArgumentParser()
    ap.add_argument("--job", required=True, choices=list(cfg["jobs"]))
    ap.add_argument("--approve", action="store_true", help="actually buy (you will be asked to confirm)")
    ap.add_argument("--retry-failed", action="store_true", help="re-buy requests that failed verification")
    args = ap.parse_args()

    manifest = Manifest(path_from_config(cfg, "manifest_path"))
    raw_dir = path_from_config(cfg, "raw_path")
    plan = manifest.load_plan(args.job)
    have = manifest.verified()
    failed = {d["key"] for d in manifest.downloads() if d.get("status") == "failed"}
    todo = [r for r in plan["requests"] if r["key"] not in have]
    stuck = [r for r in todo if r["key"] in failed]
    if stuck and not args.retry_failed:
        print(f"{len(stuck)} request(s) were bought before but failed verification "
              f"(e.g. {stuck[0]['raw_symbol']} {stuck[0]['start']}). Inspect the .part file, then re-run with --retry-failed.")
        raise SystemExit(1)
    total = round(sum(r["est_cost_usd"] for r in todo), 4)
    age = dt.datetime.now(dt.timezone.utc) - dt.datetime.fromisoformat(plan["created_at"])

    print(f"Plan '{args.job}' priced {fmt_local(plan['created_at'], cfg)} ({age.days} days ago)")
    print(f"  {len(todo)} requests to buy, estimated ${total:.4f}; {len(plan['requests']) - len(todo)} already have")
    ok, lines = budget_lines(cfg, manifest.spent_usd(), total)
    print("\n".join("  " + s for s in lines))
    if age.days >= 3:
        print("  Plan is older than 3 days. Re-run estimate_cost.py first.")
        ok = False
    if not todo:
        print("Nothing to buy.")
        return
    if not ok or not args.approve:
        print("\nDRY RUN: nothing bought." if ok else "\nRefused: nothing bought.")
        raise SystemExit(0 if ok else 1)

    typed = input(f"\nThis spends about ${total:.2f} of Databento credit. Type {total:.2f} to confirm: ").strip()
    if typed != f"{total:.2f}":
        print("Not confirmed. Nothing bought.")
        raise SystemExit(1)

    client = db.Historical(load_api_key("databento"))
    for i, r in enumerate(todo, 1):
        final = raw_file_path(raw_dir, r)
        final.parent.mkdir(parents=True, exist_ok=True)
        tmp = final.with_name(final.name + ".part")
        q = {k: r[k] for k in ("dataset", "schema", "stype_in", "symbols", "start", "end")}
        print(f"[{i}/{len(todo)}] {r['raw_symbol']} {r['schema']} {r['start']}..{r['end']} (${r['est_cost_usd']:.4f})")
        client.timeseries.get_range(**q, path=tmp)
        try:
            info = verify_file(tmp, r)
        except Exception as e:
            print(f"  VERIFY FAILED: {e}\n  Kept as {tmp.name} for inspection. Stopping.")
            manifest.add_download({**r, "status": "failed", "error": str(e), "downloaded_at": now_utc()})
            raise SystemExit(1)
        os.replace(tmp, final)
        entry = {**r, **info, "status": "verified", "path": final.relative_to(raw_dir).as_posix(),
                 "sha256": sha256_file(final), "bytes": final.stat().st_size, "downloaded_at": now_utc()}
        manifest.add_download(entry)
        if info["records"] == 0:
            print("  note: 0 records (no data in this window)")
    print(f"\nDone. Recorded spend so far: ${manifest.spent_usd():.4f} (estimates; check the Databento portal for billed amounts)")


if __name__ == "__main__":
    main()
