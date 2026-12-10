"""Phase 0 check: Python, packages, API key, Git safety and Databento login.

Free: uses only Databento metadata endpoints, which are not billed.
Usage:  python scripts/check_setup.py           (full check, needs internet)
        python scripts/check_setup.py --offline (skip the Databento login)
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys

from quant_futures.settings import ApiKeyError, load_api_key, load_data_config, masked, path_from_config, repo_root

results: list[tuple[bool, str]] = []


def check(ok: bool, msg: str) -> bool:
    results.append((ok, msg))
    print(("PASS  " if ok else "FAIL  ") + msg)
    return ok


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--offline", action="store_true")
    args = ap.parse_args()

    root = repo_root()
    cfg = load_data_config()
    print(f"Repository: {root}")
    check(sys.version_info[:2] == (3, 13), f"Python {sys.version.split()[0]} (expected 3.13.x)")
    if "onedrive" in str(root).lower():
        check(False, "Repository is inside OneDrive. Move it (sync locks break Parquet writes).")

    import databento
    import nautilus_trader
    import polars

    check(nautilus_trader.__version__ == "2.0.0rc10", f"nautilus_trader {nautilus_trader.__version__} (pinned 2.0.0rc10)")
    check(databento.__version__ == "0.92.0", f"databento {databento.__version__} (pinned 0.92.0)")
    check(True, f"polars {polars.__version__}")

    # Secrets must never reach Git.
    try:
        r = subprocess.run(["git", "check-ignore", "-q", "config/api_keys.json"], cwd=root)
        check(r.returncode == 0, "config/api_keys.json is ignored by Git")
        tracked = subprocess.run(["git", "ls-files", "config/api_keys.json"], cwd=root,
                                 capture_output=True, text=True).stdout.strip()
        check(tracked == "", "config/api_keys.json is not tracked by Git")
    except FileNotFoundError:
        check(False, "git not found on PATH")

    try:
        key = load_api_key("databento")
        check(True, f"Databento key loaded ({masked(key)})")
    except ApiKeyError as e:
        check(False, str(e))
        key = None

    if key and not args.offline:
        client = databento.Historical(key)
        try:
            datasets = client.metadata.list_datasets()
            check(cfg["dataset"] in datasets, f"Databento login works; {cfg['dataset']} is available")
            rng = client.metadata.get_dataset_range(dataset=cfg["dataset"])
            print(f"      {cfg['dataset']} available from {rng.get('start')} to {rng.get('end')}")
            pubs = [p for p in client.metadata.list_publishers() if p["dataset"] == cfg["dataset"]]
            pub_file = path_from_config(cfg, "publishers_file")
            pub_file.write_text(json.dumps(pubs, indent=2), encoding="utf-8")
            check(len(pubs) > 0, f"Wrote {len(pubs)} publisher(s) to {pub_file.relative_to(root)}")
        except Exception as e:  # noqa: BLE001
            check(False, f"Databento request failed: {type(e).__name__}: {e}")

    failed = [m for ok, m in results if not ok]
    print("\nSETUP OK" if not failed else f"\n{len(failed)} check(s) failed")
    raise SystemExit(0 if not failed else 1)


if __name__ == "__main__":
    main()
