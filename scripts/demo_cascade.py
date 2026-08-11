"""
Live demonstration of the cascade.

Shows the one thing that is new: the models producing satellite observations for months
no satellite has seen. Everything printed is computed in the room from the SEAS5 GRIB and
the trained bridges, and each synthesised value is placed beside the 1991-2024 average for
the same calendar month so the audience has a reference.

    python -m scripts.demo_cascade
    python -m scripts.demo_cascade --region asal_north
"""

import argparse
import logging
import time

import pandas as pd

from inference.cascade_bridge import CascadeBridgeInference
from inference.data_loader import REGIONS, load_historical_parquet
from inference.forecast_runner import OBSERVATION_COLS

MONTHS = ["", "January", "February", "March", "April", "May", "June",
          "July", "August", "September", "October", "November", "December"]

BAR_W = 26


def bar(value, lo, hi, width=BAR_W):
    if value is None or pd.isna(value):
        return " " * width
    frac = 0.0 if hi == lo else max(0.0, min(1.0, (value - lo) / (hi - lo)))
    n = int(round(frac * width))
    return "#" * n + "." * (width - n)


def rule(char="-", n=78):
    print(char * n)


def show(region, forecast_df, history):
    hist_era5 = history.drop(columns=[c for c in OBSERVATION_COLS if c in history.columns],
                             errors="ignore")
    combined = pd.concat([hist_era5, forecast_df], ignore_index=True)
    combined = combined.drop_duplicates(subset=["year", "month"], keep="last")
    combined = combined.sort_values(["year", "month"]).reset_index(drop=True)

    t0 = time.time()
    bridged = CascadeBridgeInference(region).predict(combined)
    elapsed = time.time() - t0

    print()
    rule("=")
    print(f"  {region.replace('asal_', 'ASAL ').upper()}")
    rule("=")
    print("  The satellite has not seen these months. The models draw them from the weather.")
    print()

    for _, row in forecast_df.iterrows():
        y, m = int(row["year"]), int(row["month"])
        got = bridged[(bridged["year"] == y) & (bridged["month"] == m)]
        if got.empty:
            continue
        got = got.iloc[0]

        past = history[history["month"] == m]
        print(f"  {MONTHS[m]} {y}")
        rule()
        print(f"  {'what the satellite would see':<34}{'forecast':>11}{'1991-2024 avg':>16}")

        for label, col, unit in [
            ("Rainfall", "chirps_precip_mm", "mm"),
            ("How green the land is", "ndvi_mean", ""),
            ("Ground temperature, day", "lst_day_c", "C"),
        ]:
            if col not in got or pd.isna(got[col]):
                continue
            avg = past[col].mean() if col in past else float("nan")
            lo = min(v for v in (got[col], avg) if not pd.isna(v)) * 0.6
            hi = max(v for v in (got[col], avg) if not pd.isna(v)) * 1.4
            hi = hi if hi > lo else lo + 1
            avg_s = "n/a" if pd.isna(avg) else f"{avg:,.2f}"
            print(f"  {label:<34}{got[col]:>11,.2f}{avg_s:>16}  {unit}")
            print(f"  {'':34}{bar(got[col], lo, hi)}")

        print()

    print(f"  Drawn in {elapsed:.1f} seconds on this laptop. No satellite feed. No GPU.")
    print()


def main():
    logging.basicConfig(level=logging.WARNING, format="%(message)s")
    ap = argparse.ArgumentParser(description="Show the cascade drawing satellite data")
    ap.add_argument("--region", choices=list(REGIONS) + ["all"], default="all")
    args = ap.parse_args()

    from inference.seas5_adapter import load_and_convert

    print()
    print("  CASCADE BRIDGE")
    print("  Producing satellite observations for months that have not happened.")
    print()

    regions = list(REGIONS) if args.region == "all" else [args.region]
    for region in regions:
        history = load_historical_parquet(region)
        forecast_df = load_and_convert(historical_df=history)
        show(region, forecast_df, history)


if __name__ == "__main__":
    main()
