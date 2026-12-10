"""Repository paths, config loading and API key access.

The API key is read from config/api_keys.json and is never printed or logged.
"""
from __future__ import annotations

import datetime as dt
import json
import os
from pathlib import Path

import yaml


def repo_root() -> Path:
    """The folder that holds pyproject.toml (the Git repository root)."""
    env = os.environ.get("QFA_ROOT")
    if env:
        return Path(env).resolve()
    here = Path(__file__).resolve()
    for parent in [Path.cwd().resolve(), *here.parents]:
        if (parent / "pyproject.toml").exists() and (parent / "config").is_dir():
            return parent
    raise RuntimeError("Run this from inside the Quant-Futures-AI folder.")


def load_data_config() -> dict:
    with open(repo_root() / "config" / "data.yaml", encoding="utf-8") as f:
        return yaml.safe_load(f)


def display_tz(cfg: dict | None = None):
    """Time zone for showing times to you (config: display_timezone). Data stays in UTC."""
    from zoneinfo import ZoneInfo
    cfg = cfg or load_data_config()
    return ZoneInfo(cfg.get("display_timezone", "America/Los_Angeles"))


def fmt_local(t, cfg: dict | None = None) -> str:
    """Format a UTC time (datetime, ISO string or Unix nanoseconds) in the display time zone."""
    if isinstance(t, int):
        t = dt.datetime.fromtimestamp(t / 1e9, dt.timezone.utc)
    elif isinstance(t, str):
        t = dt.datetime.fromisoformat(t)
    if t.tzinfo is None:
        t = t.replace(tzinfo=dt.timezone.utc)
    return t.astimezone(display_tz(cfg)).strftime("%Y-%m-%d %H:%M %Z")


def path_from_config(cfg: dict, key: str) -> Path:
    p = repo_root() / cfg["storage"][key]
    if key.endswith("_file"):
        p.parent.mkdir(parents=True, exist_ok=True)
    else:
        p.mkdir(parents=True, exist_ok=True)
    return p


class ApiKeyError(RuntimeError):
    pass


def load_api_key(provider: str = "databento") -> str:
    """Return the key for `provider` from config/api_keys.json.

    Expected format: {"databento": {"enabled": true, "api_key": "db-..."}}
    """
    path = repo_root() / "config" / "api_keys.json"
    if not path.exists():
        raise ApiKeyError(
            f"{path} not found. Copy config/api_keys.example.json to config/api_keys.json and add your key."
        )
    try:
        with open(path, encoding="utf-8-sig") as f:  # -sig tolerates Notepad's BOM
            data = json.load(f)
    except json.JSONDecodeError as e:
        raise ApiKeyError(f"{path} is not valid JSON (line {e.lineno}).") from None
    entry = data.get(provider)
    if not isinstance(entry, dict):
        raise ApiKeyError(f'No "{provider}" section in {path}.')
    if not entry.get("enabled", False):
        raise ApiKeyError(f'"{provider}" is disabled in {path} (set "enabled": true).')
    key = str(entry.get("api_key", "")).strip()
    if not key:
        raise ApiKeyError(f'"{provider}.api_key" is empty in {path}.')
    if provider == "databento" and not key.startswith("db-"):
        raise ApiKeyError("The Databento key should start with 'db-'. Check you pasted the whole key.")
    return key


def masked(key: str) -> str:
    return f"{key[:3]}...{key[-4:]}" if len(key) > 8 else "***"


def to_date(s: str | dt.date) -> dt.date:
    return s if isinstance(s, dt.date) else dt.date.fromisoformat(str(s))


def root_spec(cfg: dict, root: str) -> dict:
    """Spec for a root plus whether it is a proxy (full-size research) market."""
    if root in cfg["markets"]:
        spec = dict(cfg["markets"][root])
        spec.setdefault("end", cfg["cutoff"])
        spec["is_proxy"] = False
    elif root in cfg["proxies"]:
        spec = dict(cfg["proxies"][root])
        spec["is_proxy"] = True
    else:
        raise KeyError(f"{root} is not in config/data.yaml markets or proxies")
    spec["start"], spec["end"] = to_date(spec["start"]), to_date(spec["end"])
    return spec
