"""
Member-wise ensemble forecast.

The default pipeline collapses the 51 SEAS5 members to their mean before the
cascade (seas5_adapter.load_seas5_grib_grid). The cascade and the classifier are
non-linear, so f(E[x]) is not E[f(x)]: averaging the atmosphere first yields the
probability of an atmosphere no member forecast, and damps the extremes drought
detection depends on.

This module runs every member through the full chain and reduces afterwards,
which is the correct order and also yields the spread the point estimate discards.

Writes dashboard/forecast.ensemble.json. It never touches forecast.v2.json.

Usage:
    python -m inference.ensemble_runner
    python -m inference.ensemble_runner --members 10        # quick check
"""

import argparse
import json
import logging
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, List, Optional

import numpy as np
import pandas as pd
import xgboost as xgb

from inference.cascade_bridge import CascadeBridgeInference
from inference.data_loader import REGIONS, load_historical_parquet, load_drought_model
from inference.forecast_runner import OBSERVATION_COLS, SEASON_MAP, THRESHOLD, _region_metadata
from inference.seas5_adapter import (
    CELL_KEY,
    CLIMATOLOGY_GRIB_KEY,
    FORECAST_GRIB_KEY,
    _cells,
    _download_grib_from_s3,
    bias_correct,
    build_climatology,
    seas5_to_era5_features,
)

logger = logging.getLogger(__name__)

PERCENTILES = (10, 90)


def member_raw_frames(grib_path: str, limit: Optional[int] = None) -> Dict[int, pd.DataFrame]:
    """
    Parse the forecast GRIB once and return the regional-mean raw frame per member.

    Region-independent: the spatial mean over the file is the same for every
    region, and only the historical anchoring downstream differs.
    """
    import cfgrib

    datasets = cfgrib.open_datasets(grib_path)
    numbers = sorted({int(n) for ds in datasets if "number" in ds.dims
                      for n in ds.coords["number"].values})
    if not numbers:
        raise ValueError(f"No ensemble dimension in {grib_path}")
    if limit:
        numbers = numbers[:limit]

    out: Dict[int, pd.DataFrame] = {}
    for member in numbers:
        frames = []
        for ds in datasets:
            sel_ds = ds.sel(number=member) if "number" in ds.dims else ds
            vt = sel_ds.coords["valid_time"].values
            if "time" in sel_ds.dims:
                for ti in range(sel_ds.sizes["time"]):
                    for si in range(sel_ds.sizes["step"]):
                        frames.append(_cells(sel_ds.isel(time=ti, step=si),
                                             pd.Timestamp(vt[ti, si])))
            else:
                for si in range(sel_ds.sizes["step"]):
                    frames.append(_cells(sel_ds.isel(step=si), pd.Timestamp(vt[si])))

        grid = pd.concat(frames, ignore_index=True).groupby(CELL_KEY, as_index=False).first()
        value_cols = [c for c in grid.columns if c not in CELL_KEY]
        out[member] = grid.groupby(["year", "month"], as_index=False)[value_cols].mean()

    logger.info(f"Parsed {len(out)} ensemble members from {Path(grib_path).name}")
    return out


def _region_member_probs(
    region: str,
    member_frames: Dict[int, pd.DataFrame],
    climatology: Dict,
    historical: pd.DataFrame,
) -> Dict[tuple, List[float]]:
    """Return {(year, month): [prob per member]} for one region."""
    model_path = load_drought_model(region)
    model = xgb.XGBClassifier()
    model.load_model(model_path)
    Path(model_path).unlink(missing_ok=True)
    model_features = model.feature_names_in_

    bridge = CascadeBridgeInference(region)
    hist_era5 = historical.drop(
        columns=[c for c in OBSERVATION_COLS if c in historical.columns], errors="ignore")

    probs: Dict[tuple, List[float]] = {}
    for member, raw in member_frames.items():
        era5_df = seas5_to_era5_features(bias_correct(raw, climatology), historical)

        combined = pd.concat([hist_era5, era5_df], ignore_index=True)
        combined = combined.drop_duplicates(subset=["year", "month"], keep="last")
        combined = combined.sort_values(["year", "month"]).reset_index(drop=True)

        bridged = bridge.predict(combined)
        if "season" in bridged.columns and not pd.api.types.is_integer_dtype(bridged["season"]):
            bridged["season"] = bridged["season"].map(SEASON_MAP).fillna(0).astype("int32")

        for year, month in era5_df[["year", "month"]].values.tolist():
            row = bridged[(bridged["year"] == year) & (bridged["month"] == month)]
            if row.empty:
                continue
            X = row.reindex(columns=model_features).fillna(0)
            if "season" in X.columns and not pd.api.types.is_integer_dtype(X["season"]):
                X["season"] = X["season"].map(SEASON_MAP).fillna(0).astype("int32")
            probs.setdefault((int(year), int(month)), []).append(
                float(model.predict_proba(X)[0, 1]))

    return probs


def _init_date_from_grib(grib_key: str) -> str:
    """
    Initialization month comes from the GRIB in use, never the wall clock: a run in
    a later month would otherwise stamp an initialization that does not exist and
    shift every lead_months by the difference.
    """
    import re
    m = re.search(r"seas5_(\d{4})_(\d{2})_", grib_key)
    if not m:
        raise ValueError(f"Cannot derive initialization date from GRIB key: {grib_key}")
    return f"{m.group(1)}-{m.group(2)}-01"


def run_ensemble(limit: Optional[int] = None) -> Dict:
    forecast_path = _download_grib_from_s3(FORECAST_GRIB_KEY)
    clim_path = _download_grib_from_s3(CLIMATOLOGY_GRIB_KEY)

    member_frames = member_raw_frames(forecast_path, limit=limit)
    climatology = build_climatology(clim_path)

    init = _init_date_from_grib(FORECAST_GRIB_KEY)
    init_year, init_month = int(init.split("-")[0]), int(init.split("-")[1])
    meta = _region_metadata()

    regions = []
    for region in REGIONS:
        print(f"\n{'=' * 55}\n  {region.upper()} -- {len(member_frames)} members\n{'=' * 55}")
        historical = load_historical_parquet(region)
        probs = _region_member_probs(region, member_frames, climatology, historical)

        cfg = meta.get(region, {})
        forecasts = []
        for (year, month) in sorted(probs.keys()):
            p = np.asarray(probs[(year, month)], dtype=float)
            lo, hi = np.percentile(p, PERCENTILES)
            agreement = float((p >= THRESHOLD).mean())
            mean_p = float(p.mean())
            forecasts.append({
                "valid_year": year,
                "valid_month": month,
                "lead_months": (year - init_year) * 12 + month - init_month,
                "drought_prob": round(mean_p, 3),
                "prob_p10": round(float(lo), 3),
                "prob_p90": round(float(hi), 3),
                "ensemble_agreement": round(agreement, 3),
                "members_above_threshold": int((p >= THRESHOLD).sum()),
                "members_total": int(p.size),
                "drought_forecast": int(mean_p >= THRESHOLD),
                "signal": "drought" if mean_p >= THRESHOLD else "normal",
                "margin": round(mean_p - THRESHOLD, 3),
                "drivers": None,
            })
            print(f"  {year}-{month:02d}  mean={mean_p:.3f}  "
                  f"p10={lo:.3f}  p90={hi:.3f}  "
                  f"{int((p >= THRESHOLD).sum())}/{p.size} members above {THRESHOLD}")

        regions.append({
            "id": region,
            "name": cfg.get("name", region),
            "climate_zone": cfg.get("climate_zone", "arid"),
            "counties": cfg.get("counties", []),
            "mean_annual_precipitation_mm": cfg.get("mean_annual_precipitation_mm"),
            "bbox": cfg.get("bbox", {}),
            "forecasts": forecasts,
        })

    return {
        "schema_version": "2.1",
        "generated_at": datetime.now(timezone.utc).replace(tzinfo=None).isoformat() + "Z",
        "run": {
            "init_date": init,
            "source": "ECMWF SEAS5 seasonal-monthly-single-levels, "
                      "originating_centre=ecmwf, system=51",
            "ensemble_members": len(member_frames),
            "ensemble_reduction": "member-wise cascade, reduced after inference",
            "forecast_grib": FORECAST_GRIB_KEY,
            "climatology_grib": CLIMATOLOGY_GRIB_KEY,
            "drought_model": "block_3",
            "bridge_model": "cascade_v3",
            "status": "experimental",
        },
        "config": {
            "threshold": THRESHOLD,
            "threshold_rationale": "Recall-optimised. In anticipatory action a missed "
                                   "drought costs more than a false alarm.",
        },
        "regions": regions,
    }


def main():
    logging.basicConfig(level=logging.INFO, format="%(levelname)s: %(message)s")
    parser = argparse.ArgumentParser(description="Member-wise SEAS5 ensemble forecast")
    parser.add_argument("--members", type=int, default=None,
                        help="Use only the first N members (smoke check)")
    parser.add_argument("--output", default="dashboard/forecast.ensemble.json")
    args = parser.parse_args()

    payload = run_ensemble(limit=args.members)
    Path(args.output).parent.mkdir(parents=True, exist_ok=True)
    with open(args.output, "w") as f:
        json.dump(payload, f, indent=2)
    print(f"\nEnsemble forecast saved to {args.output}")


if __name__ == "__main__":
    main()
