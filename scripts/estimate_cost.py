"""Build a download plan for one job and price it, without buying anything.

get_cost is not billed. The plan is saved to data/manifests/plans/<job>.json
and is what download_dbn.py will buy after you approve it.

Usage:  python scripts/estimate_cost.py --job pilot_bars
        python scripts/estimate_cost.py --list
"""
from __future__ import annotations

import argparse
from collections import defaultdict

import databento as db

from quant_futures.manifest import Manifest, now_utc
from quant_futures.plans import budget_lines, build_requests
from quant_futures.settings import load_api_key, load_data_config, path_from_config


def main() -> None:
    cfg = load_data_config()
    ap = argparse.ArgumentParser()
    ap.add_argument("--job", choices=list(cfg["jobs"]))
    ap.add_argument("--list", action="store_true")
    args = ap.parse_args()
    if args.list or not args.job:
        for name, j in cfg["jobs"].items():
            print(f"{name:20s} {j['schema']:11s} {','.join(j['roots'])}")
        return

    manifest = Manifest(path_from_config(cfg, "manifest_path"))
    client = db.Historical(load_api_key("databento"))
    have = manifest.verified()
    reqs = build_requests(cfg, manifest, args.job)
    by_root: dict[str, list[float]] = defaultdict(lambda: [0.0, 0, 0])
    for i, r in enumerate(reqs, 1):
        if r["key"] in have:
            r["status"], r["est_cost_usd"], r["est_bytes"] = "have", 0.0, 0
        else:
            q = {k: r[k] for k in ("dataset", "schema", "stype_in", "symbols", "start", "end")}
            r["est_cost_usd"] = round(float(client.metadata.get_cost(**q)), 6)
            r["est_bytes"] = int(client.metadata.get_billable_size(**q))
            r["status"] = "to_buy"
        agg = by_root[r["root"]]
        agg[0] += r["est_cost_usd"]; agg[1] += r["est_bytes"]; agg[2] += r["status"] == "to_buy"
        print(f"\r  priced {i}/{len(reqs)}", end="", flush=True)
    print()

    total = round(sum(r["est_cost_usd"] for r in reqs), 4)
    plan = {"job": args.job, "created_at": now_utc(), "total_est_usd": total, "requests": reqs}
    path = manifest.save_plan(args.job, plan)

    print(f"\nPlan '{args.job}' ({cfg['jobs'][args.job]['schema']}):")
    for root, (cost, nbytes, n) in by_root.items():
        print(f"  {root:4s} {int(n):4d} requests to buy  {nbytes / 1e6:10.1f} MB  ${cost:8.4f}")
    already = sum(r["status"] == "have" for r in reqs)
    if already:
        print(f"  ({already} requests already downloaded, not counted)")
    ok, lines = budget_lines(cfg, manifest.spent_usd(), total)
    print("\n".join("  " + s for s in lines))
    print(f"\nSaved {path}")
    if ok:
        print(f"Next: python scripts/download_dbn.py --job {args.job} --approve")


if __name__ == "__main__":
    main()
