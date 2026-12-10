"""Candlestick + volume chart of bars in a catalog. Opens in your browser.

Usage:  python scripts/plot_catalog.py --catalog pilot --contract MESZ26.GLBX
        python scripts/plot_catalog.py --catalog pilot --contract MESZ26.GLBX --minutes 15
        python scripts/plot_catalog.py --contract MESZ26.GLBX --start 2026-11-02 --end 2026-11-04
Times are shown in display_timezone from config/data.yaml (default California time).
--start/--end are dates in that same time zone.
"""
from __future__ import annotations

import argparse
import datetime as dt
import os
import webbrowser

os.environ.setdefault("POLARS_UNKNOWN_EXTENSION_TYPE_BEHAVIOR", "load_as_storage")
import plotly.graph_objects as go  # noqa: E402
import polars as pl  # noqa: E402
from plotly.subplots import make_subplots  # noqa: E402

from quant_futures.settings import display_tz, load_data_config, path_from_config, repo_root  # noqa: E402


def main() -> None:
    cfg = load_data_config()
    ap = argparse.ArgumentParser()
    ap.add_argument("--catalog", choices=["main", "proxy", "pilot"], default="main")
    ap.add_argument("--contract", required=True, help="e.g. MESZ26.GLBX")
    ap.add_argument("--minutes", type=int, default=5, help="bar size to plot (1, 5, 15, 60...)")
    ap.add_argument("--start", help="YYYY-MM-DD in your display time zone, optional")
    ap.add_argument("--end", help="YYYY-MM-DD in your display time zone (exclusive), optional")
    ap.add_argument("--tz", help="override display_timezone for this chart, e.g. America/Chicago")
    args = ap.parse_args()
    tz = display_tz({"display_timezone": args.tz} if args.tz else cfg)
    tz_name = str(tz.key)

    cat = {"main": path_from_config(cfg, "catalog_path"), "proxy": path_from_config(cfg, "proxy_catalog_path"),
           "pilot": repo_root() / "data" / "catalog_pilot"}[args.catalog]
    bar_dir = cat / "data" / "bars" / f"{args.contract}-1-MINUTE-LAST-EXTERNAL"
    files = sorted(bar_dir.glob("*.parquet"))
    if not files:
        have = sorted(p.name.split("-")[0] for p in (cat / "data" / "bars").glob("*"))
        raise SystemExit(f"No 1-minute bars for {args.contract} in the {args.catalog} catalog. Available: {have}")

    df = (pl.concat([pl.read_parquet(f) for f in files], how="vertical_relaxed")
          .with_columns(pl.col(["open", "high", "low", "close", "volume"]).cast(pl.Float64))
          .sort("ts_event"))
    if args.start:
        df = df.filter(pl.col("ts_event") > dt.datetime.fromisoformat(args.start).replace(tzinfo=tz).astimezone(dt.timezone.utc))
    if args.end:
        df = df.filter(pl.col("ts_event") <= dt.datetime.fromisoformat(args.end).replace(tzinfo=tz).astimezone(dt.timezone.utc))

    # (Filters above use the bar close time, so a bar opening at --start is included.)
    # Bars are stamped at their close. Shift to the open time, convert to display time, then resample.
    df = (df.with_columns((pl.col("ts_event") - pl.duration(minutes=1)).dt.convert_time_zone(tz_name).alias("t"))
          .group_by_dynamic("t", every=f"{args.minutes}m")
          .agg(pl.col("open").first(), pl.col("high").max(), pl.col("low").min(),
               pl.col("close").last(), pl.col("volume").sum()))
    if df.is_empty():
        raise SystemExit("No bars in that date range.")

    t = df["t"].dt.replace_time_zone(None).to_list()  # plot local wall-clock time
    fig = make_subplots(rows=2, cols=1, shared_xaxes=True, row_heights=[0.75, 0.25], vertical_spacing=0.03)
    fig.add_trace(go.Candlestick(x=t, open=df["open"], high=df["high"], low=df["low"], close=df["close"],
                                 name="price"), row=1, col=1)
    fig.add_trace(go.Bar(x=t, y=df["volume"], name="volume", marker_color="#8a94a6"), row=2, col=1)
    fig.update_layout(title=f"{args.contract} ({args.catalog} catalog), {args.minutes}-minute bars, {tz_name} time",
                      xaxis_rangeslider_visible=False, showlegend=False, height=750)
    # Hide closed periods (daily halt, weekend, holidays) so sessions sit next to each other.
    step = dt.timedelta(minutes=args.minutes)
    breaks = [dict(bounds=[a + step, b]) for a, b in zip(t, t[1:]) if b - a > max(step * 2, dt.timedelta(minutes=30))]
    fig.update_xaxes(rangebreaks=breaks)
    fig.update_yaxes(title_text="price", row=1, col=1)
    fig.update_yaxes(title_text="contracts", row=2, col=1)

    out = repo_root() / "reports" / "generated" / f"{args.contract}_{args.catalog}_{args.minutes}m.html"
    out.parent.mkdir(parents=True, exist_ok=True)
    fig.write_html(out, include_plotlyjs=True)
    print(f"{df.height} bars ({df['t'].min():%Y-%m-%d %H:%M} to {df['t'].max():%Y-%m-%d %H:%M} {df['t'].max():%Z}) -> {out}")
    webbrowser.open(out.as_uri())


if __name__ == "__main__":
    main()
