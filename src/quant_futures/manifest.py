"""Download manifest: every paid request is recorded once, with cost and checksum.

data/manifests/downloads.jsonl  one JSON line per verified download
data/manifests/plans/<job>.json  cost-estimated request list waiting for approval
data/manifests/contracts_<ROOT>.csv  front-month windows from resolve_contracts.py
"""
from __future__ import annotations

import csv
import datetime as dt
import hashlib
import json
from pathlib import Path


def request_key(req: dict) -> str:
    """Stable id for a request, so the same purchase is never made twice."""
    core = {k: req[k] for k in ("dataset", "schema", "stype_in", "symbols", "start", "end")}
    return hashlib.sha256(json.dumps(core, sort_keys=True).encode()).hexdigest()[:20]


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


class Manifest:
    def __init__(self, manifest_dir: Path):
        self.dir = manifest_dir
        self.dir.mkdir(parents=True, exist_ok=True)
        (self.dir / "plans").mkdir(exist_ok=True)
        self.downloads_path = self.dir / "downloads.jsonl"
        self.catalog_log_path = self.dir / "catalog_built.jsonl"

    # ---- downloads -------------------------------------------------------
    def downloads(self) -> list[dict]:
        return _read_jsonl(self.downloads_path)

    def verified(self) -> dict[str, dict]:
        return {d["key"]: d for d in self.downloads() if d.get("status") == "verified"}

    def add_download(self, entry: dict) -> None:
        _append_jsonl(self.downloads_path, entry)

    def spent_usd(self) -> float:
        """Estimated spend of everything bought, including files that failed verification."""
        bought = [d for d in self.downloads() if d.get("status") in ("verified", "failed")]
        return round(sum(float(d.get("est_cost_usd", 0)) for d in bought), 4)

    # ---- plans -----------------------------------------------------------
    def plan_path(self, job: str) -> Path:
        return self.dir / "plans" / f"{job}.json"

    def save_plan(self, job: str, plan: dict) -> Path:
        p = self.plan_path(job)
        p.write_text(json.dumps(plan, indent=2), encoding="utf-8")
        return p

    def load_plan(self, job: str) -> dict:
        p = self.plan_path(job)
        if not p.exists():
            raise FileNotFoundError(f"No plan for '{job}'. Run: python scripts/estimate_cost.py --job {job}")
        return json.loads(p.read_text(encoding="utf-8"))

    # ---- contracts -------------------------------------------------------
    def contracts_path(self, root: str) -> Path:
        return self.dir / f"contracts_{root}.csv"

    def save_contracts(self, root: str, rows: list[dict]) -> Path:
        p = self.contracts_path(root)
        with open(p, "w", newline="", encoding="utf-8") as f:
            w = csv.DictWriter(f, fieldnames=["root", "raw_symbol", "instrument_id", "front_start", "front_end"])
            w.writeheader()
            w.writerows(rows)
        return p

    def load_contracts(self, root: str) -> list[dict]:
        p = self.contracts_path(root)
        if not p.exists():
            raise FileNotFoundError(f"No contract map for {root}. Run: python scripts/resolve_contracts.py")
        with open(p, newline="", encoding="utf-8") as f:
            return list(csv.DictReader(f))

    # ---- catalog build log -----------------------------------------------
    def built(self) -> dict[str, dict]:
        return {d["sha256"]: d for d in _read_jsonl(self.catalog_log_path)}

    def add_built(self, entry: dict) -> None:
        _append_jsonl(self.catalog_log_path, entry)


def now_utc() -> str:
    return dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")


def _read_jsonl(path: Path) -> list[dict]:
    if not path.exists():
        return []
    with open(path, encoding="utf-8") as f:
        return [json.loads(line) for line in f if line.strip()]


def _append_jsonl(path: Path, entry: dict) -> None:
    with open(path, "a", encoding="utf-8") as f:
        f.write(json.dumps(entry, sort_keys=True) + "\n")
