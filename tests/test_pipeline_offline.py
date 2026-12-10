"""End-to-end Phase 1 pipeline test against a fake Databento (no key, no cost).

Runs: check_setup -> resolve_contracts -> pilot (estimate, download, build,
validate, replay) -> definitions -> bars -> tbbo -> build -> validate -> replay,
then re-runs downloads and the build to prove nothing is bought or written twice.
"""
from __future__ import annotations

import builtins
import json
import runpy
import shutil
import subprocess
import sys
from pathlib import Path

import databento
import pytest
import yaml

sys.path.insert(0, str(Path(__file__).parent))
import fake_databento  # noqa: E402

REPO = Path(__file__).resolve().parents[1]


@pytest.fixture()
def sandbox(tmp_path, monkeypatch):
    root = tmp_path / "qfa"
    (root / "config").mkdir(parents=True)
    shutil.copy(REPO / "pyproject.toml", root)
    shutil.copy(REPO / ".gitignore", root)
    shutil.copy(REPO / "config" / "known_gaps.yaml", root / "config")
    cfg = yaml.safe_load((REPO / "config" / "data.yaml").read_text())
    # Shrink history so the test runs in seconds.
    cfg["markets"]["MES"]["start"] = cfg["markets"]["MNQ"]["start"] = "2026-08-01"
    cfg["markets"]["MBT"]["start"] = "2026-10-01"
    for p, s in (("ES", "2019-03-01"), ("NQ", "2019-03-01"), ("BTC", "2021-04-01")):
        cfg["proxies"][p]["start"] = s
    cfg["jobs"]["bars_micro"]["start"] = "2026-10-01"
    cfg["jobs"]["tbbo_recent"]["start"] = "2026-11-15"
    (root / "config" / "data.yaml").write_text(yaml.safe_dump(cfg))
    (root / "config" / "api_keys.json").write_text(json.dumps({"databento": {"enabled": True, "api_key": "db-TESTKEYTESTKEY"}}))
    subprocess.run(["git", "init", "-q"], cwd=root, check=True)
    monkeypatch.setenv("QFA_ROOT", str(root))
    monkeypatch.chdir(root)
    monkeypatch.setattr(databento, "Historical", fake_databento.FakeHistorical)
    return root


def run(script: str, *args: str, answer: str | None = None, monkeypatch=None) -> int:
    if answer is not None:
        monkeypatch.setattr(builtins, "input", lambda _prompt="": answer)
    sys.argv = [script, *args]
    try:
        runpy.run_path(str(REPO / "scripts" / script), run_name="__main__")
    except SystemExit as e:
        return int(e.code or 0)
    return 0


def buy(job, monkeypatch, capsys):
    assert run("estimate_cost.py", "--job", job) == 0
    out = capsys.readouterr().out
    total = json.loads((Path("data/manifests/plans") / f"{job}.json").read_text())["total_est_usd"]
    assert run("download_dbn.py", "--job", job, "--approve", answer=f"{total:.2f}", monkeypatch=monkeypatch) == 0
    return out


def test_full_phase1_pipeline(sandbox, monkeypatch, capsys):
    assert run("check_setup.py") == 0, capsys.readouterr().out
    assert run("resolve_contracts.py") == 0
    assert "MESZ6" in Path("data/manifests/contracts_MES.csv").read_text()

    # Dry run buys nothing; a wrong confirmation buys nothing.
    assert run("estimate_cost.py", "--job", "pilot_bars") == 0
    assert run("download_dbn.py", "--job", "pilot_bars") == 0
    assert run("download_dbn.py", "--job", "pilot_bars", "--approve", answer="nope", monkeypatch=monkeypatch) == 1
    assert fake_databento.CALLS["get_range"] == 0

    buy("pilot_definitions", monkeypatch, capsys)
    buy("pilot_bars", monkeypatch, capsys)
    assert run("build_catalog.py") == 0
    assert run("validate_catalog.py", "--catalog", "pilot") == 0, capsys.readouterr().out
    assert run("replay_catalog.py", "--catalog", "pilot", "--roots", "MES") == 0, capsys.readouterr().out

    for job in ("definitions", "bars_micro", "bars_proxy", "tbbo_recent"):
        buy(job, monkeypatch, capsys)
    capsys.readouterr()
    assert run("build_catalog.py") == 0
    out = capsys.readouterr().out
    assert "MESZ26.GLBX" in out and "ESM19.GLBX" in out
    assert run("validate_catalog.py", "--hashes") == 0, capsys.readouterr().out
    assert run("validate_catalog.py", "--catalog", "proxy") == 0, capsys.readouterr().out
    capsys.readouterr()
    assert run("replay_catalog.py") == 0
    out = capsys.readouterr().out
    assert "quotes" in out and out.count("PASS") == 3

    # Idempotency: nothing is bought or converted twice.
    calls = fake_databento.CALLS["get_range"]
    for job in ("definitions", "bars_micro", "tbbo_recent"):
        assert run("estimate_cost.py", "--job", job) == 0
        assert run("download_dbn.py", "--job", job, "--approve", answer="0.00", monkeypatch=monkeypatch) == 0
    assert fake_databento.CALLS["get_range"] == calls
    capsys.readouterr()
    assert run("build_catalog.py") == 0
    assert "already up to date" in capsys.readouterr().out
    # Proxy data never lands in the main catalog.
    assert not list(Path("data/catalog/data/bars").glob("ES*"))


def test_api_key_errors(sandbox):
    from quant_futures.settings import ApiKeyError, load_api_key

    p = sandbox / "config" / "api_keys.json"
    for content, msg in [('{"databento": {"enabled": true, "api_key": ""}}', "empty"),
                         ('{"databento": {"enabled": false, "api_key": "db-x"}}', "disabled"),
                         ("{not json", "not valid JSON")]:
        p.write_text(content)
        with pytest.raises(ApiKeyError, match=msg):
            load_api_key()
