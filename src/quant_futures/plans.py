"""Turn a job in config/data.yaml into concrete per-contract Databento requests."""
from __future__ import annotations

import datetime as dt

from quant_futures.manifest import Manifest, request_key
from quant_futures.settings import root_spec, to_date


def build_requests(cfg: dict, manifest: Manifest, job_name: str) -> list[dict]:
    job = cfg["jobs"][job_name]
    schema = job["schema"]
    lead = dt.timedelta(days=int(cfg.get("roll_lead_days", 5)))
    cutoff = to_date(cfg["cutoff"])
    chunk = dt.timedelta(days=int(job.get("chunk_days", 100_000)))
    reqs = []
    for root in job["roots"]:
        spec = root_spec(cfg, root)
        job_start = max(to_date(job.get("start", spec["start"])), spec["start"])
        job_end = min(to_date(job.get("end", spec["end"])), spec["end"], cutoff)
        for c in manifest.load_contracts(root):
            f0, f1 = to_date(c["front_start"]), to_date(c["front_end"])
            s, e = max(f0 - lead, job_start), min(f1, job_end)
            if s >= e:
                continue
            if schema == "definition":
                # One week is enough to capture the contract's definition record.
                spans = [(s, min(s + dt.timedelta(days=7), cutoff))]
            else:
                spans, a = [], s
                while a < e:
                    b = min(a + chunk, e)
                    spans.append((a, b))
                    a = b
            for a, b in spans:
                r = {"dataset": cfg["dataset"], "schema": schema, "stype_in": "raw_symbol",
                     "symbols": [c["raw_symbol"]], "start": a.isoformat(), "end": b.isoformat(),
                     "root": root, "raw_symbol": c["raw_symbol"], "job": job_name}
                r["key"] = request_key(r)
                reqs.append(r)
    return reqs


def budget_lines(cfg: dict, spent: float, plan_total: float) -> tuple[bool, list[str]]:
    b = cfg["budget"]
    available = b["credit_usd"] - b["reserve_usd"] - spent
    ok = plan_total <= available and plan_total <= b["max_plan_usd"]
    lines = [f"Credit ${b['credit_usd']:.2f}, reserve ${b['reserve_usd']:.2f}, already spent ${spent:.2f}",
             f"Available now ${available:.2f}; this plan ${plan_total:.2f}; per-plan limit ${b['max_plan_usd']:.2f}",
             "WITHIN BUDGET" if ok else "OVER BUDGET: shorten the job dates or raise the limit on purpose"]
    return ok, lines
