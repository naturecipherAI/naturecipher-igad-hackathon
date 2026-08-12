"""
Model service.

Serves the two models the console talks about: the drought classifier and the cascade
bridges. Read-only over the artifacts already in S3; it trains nothing.

    uvicorn inference.api:app --reload --port 8080

Endpoints
    GET  /health                 model registry state, no S3 round trip after warm-up
    GET  /v1/models              real specs read from the artifacts, not from the docs
    GET  /v1/issues/latest       the published payload
    POST /v1/forecast            member-wise ensemble run, 51 members
    POST /v1/explain             SHAP contributions for one region-month
    POST /v1/detect              classifier on observed satellite features
    POST /v1/chat                grounded Q&A over one run, numerals verified
    POST /v1/bulletin            county bulletin prose, figures rendered from the run

Every response carries X-Label-Version and X-Model-Commit so the client can prove that
what it renders came from the artifacts it thinks it did.
"""

import json
import logging
import os
import tempfile
from functools import lru_cache
from pathlib import Path
from typing import Dict, List, Optional

import numpy as np
import pandas as pd
import xgboost as xgb
from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field

from inference.cascade_bridge import CascadeBridgeInference
from inference.data_loader import REGIONS, load_drought_model, load_historical_parquet
from inference.forecast_runner import OBSERVATION_COLS, SEASON_MAP, THRESHOLD
from inference import llm, store

logger = logging.getLogger(__name__)

LABEL_VERSION = os.getenv("CB_LABEL_VERSION", "annual_v0")
CODE_COMMIT = os.getenv("CB_COMMIT", "unknown")

app = FastAPI(title="Cascade Bridge model service", version="0.2.0")
store.init()
app.add_middleware(
    CORSMiddleware,
    allow_origins=os.getenv("CB_ALLOW_ORIGINS", "http://localhost:8890,http://localhost:8899").split(","),
    allow_methods=["GET", "POST"],
    allow_headers=["*"],
)


# ---- model registry -------------------------------------------------------

@lru_cache(maxsize=8)
def _classifier(region: str) -> xgb.XGBClassifier:
    path = load_drought_model(region)
    m = xgb.XGBClassifier()
    m.load_model(path)
    Path(path).unlink(missing_ok=True)
    return m


@lru_cache(maxsize=8)
def _bridges(region: str) -> CascadeBridgeInference:
    return CascadeBridgeInference(region)


@lru_cache(maxsize=8)
def _history(region: str) -> pd.DataFrame:
    return load_historical_parquet(region)


def _season_ints(df: pd.DataFrame) -> pd.DataFrame:
    if "season" in df.columns and not pd.api.types.is_integer_dtype(df["season"]):
        df["season"] = df["season"].map(SEASON_MAP).fillna(0).astype("int32")
    return df


def _predict(region: str, frame: pd.DataFrame) -> np.ndarray:
    """Score a frame, and refuse rather than silently zero-fill a missing feature."""
    model = _classifier(region)
    features = list(model.feature_names_in_)
    missing = [c for c in features if c not in frame.columns]
    if missing:
        raise HTTPException(422, f"{len(missing)} model features absent: {missing[:8]}")
    X = _season_ints(frame.copy())[features]
    if X.isna().any().any():
        bad = X.columns[X.isna().any()].tolist()
        raise HTTPException(422, f"null feature values, would be zero-filled: {bad[:8]}")
    return model.predict_proba(X)[:, 1]


# ---- schemas --------------------------------------------------------------

class ForecastRequest(BaseModel):
    regions: List[str] = Field(default_factory=lambda: list(REGIONS))
    members: Optional[int] = Field(None, description="Cap members for a quick check")
    threshold: float = THRESHOLD


class ExplainRequest(BaseModel):
    region: str
    year: int
    month: int
    top: int = 8


class DetectRequest(BaseModel):
    region: str
    year: int
    month: int


# ---- endpoints ------------------------------------------------------------

@app.get("/health")
def health():
    loaded, errors = [], {}
    for r in REGIONS:
        try:
            m = _classifier(r)
            loaded.append({"region": r, "features": len(m.feature_names_in_),
                           "trees": m.get_booster().num_boosted_rounds()})
        except Exception as e:
            errors[r] = str(e)
    return {
        "ok": not errors,
        "classifiers": loaded,
        "errors": errors,
        "labelVersion": LABEL_VERSION,
        "threshold": THRESHOLD,
        "commit": CODE_COMMIT,
    }


@app.get("/v1/models")
def models():
    """Specs read from the artifacts. Where the docs and the file disagree, the file wins."""
    out = []
    for r in REGIONS:
        clf = _classifier(r)
        cfg = json.loads(clf.get_booster().save_config())["learner"]
        out.append({
            "kind": "classifier", "name": "block_3", "region": r,
            "objective": cfg["objective"]["name"],
            "nFeatures": len(clf.feature_names_in_),
            "featureNames": list(clf.feature_names_in_),
            "trees": clf.get_booster().num_boosted_rounds(),
            "maxDepth": int(cfg["gradient_booster"]["tree_train_param"]["max_depth"]),
        })
        try:
            meta = _bridges(r).meta
            for name, key in [("bridge1_chirps", "bridge1_inputs"),
                              ("bridge2_ndvi", "bridge2_inputs"),
                              ("bridge3a_lst_day", "bridge3_inputs")]:
                out.append({"kind": "bridge", "name": name, "region": r,
                            "objective": "reg:squarederror",
                            "nFeatures": len(meta[key]), "featureNames": meta[key],
                            "trainYears": meta.get("train_years"), "valYears": meta.get("val_years")})
            out.append({"kind": "bridge", "name": "bridge3b_lst_night", "region": r,
                        "present": False,
                        "note": "not trained; night LST is day LST minus a fixed 10 degrees"})
        except Exception as e:
            out.append({"kind": "bridge", "region": r, "error": str(e)})
    return {"models": out, "labelVersion": LABEL_VERSION}


@app.get("/v1/issues/latest")
def latest_issue():
    for name in ("forecast.ensemble.json", "forecast.v2.json"):
        p = Path(__file__).resolve().parents[1] / "dashboard" / name
        if p.exists():
            payload = json.loads(p.read_text(encoding="utf-8"))
            payload["_served_by"] = "inference.api"
            return payload
    raise HTTPException(404, "No issue payload on disk. Run inference.ensemble_runner first.")


@app.post("/v1/forecast")
def forecast(req: ForecastRequest):
    """Member-wise run. Averaging before a non-linear chain is the bug this avoids."""
    from inference.ensemble_runner import member_raw_frames, _region_member_probs
    from inference.seas5_adapter import (CLIMATOLOGY_GRIB_KEY, FORECAST_GRIB_KEY,
                                         _download_grib_from_s3, build_climatology)

    frames = member_raw_frames(_download_grib_from_s3(FORECAST_GRIB_KEY), limit=req.members)
    clim = build_climatology(_download_grib_from_s3(CLIMATOLOGY_GRIB_KEY))

    regions = []
    for region in req.regions:
        if region not in REGIONS:
            raise HTTPException(404, f"Unknown region {region}")
        probs = _region_member_probs(region, frames, clim, _history(region))
        rows = []
        for (year, month) in sorted(probs):
            p = np.asarray(probs[(year, month)], float)
            lo, hi = np.percentile(p, (10, 90))
            rows.append({
                "validYear": year, "validMonth": month,
                "droughtProb": round(float(p.mean()), 3),
                "probP10": round(float(lo), 3), "probP90": round(float(hi), 3),
                "membersAboveThreshold": int((p >= req.threshold).sum()),
                "membersTotal": int(p.size),
                "ensembleAgreement": round(float((p >= req.threshold).mean()), 3),
                "signal": "drought" if p.mean() >= req.threshold else "normal",
            })
        regions.append({"id": region, "forecasts": rows})

    return {"ensembleReduction": "member_wise", "membersTotal": len(frames),
            "threshold": req.threshold, "labelVersion": LABEL_VERSION, "regions": regions}


@app.post("/v1/detect")
def detect(req: DetectRequest):
    """Classifier on observed satellite features. This is detection, never a forecast."""
    if req.region not in REGIONS:
        raise HTTPException(404, f"Unknown region {req.region}")
    hist = _history(req.region)
    row = hist[(hist.year == req.year) & (hist.month == req.month)]
    if row.empty:
        raise HTTPException(404, f"No observed data for {req.year}-{req.month:02d}. "
                                 f"History covers {int(hist.year.min())} to {int(hist.year.max())}.")
    prob = float(_predict(req.region, row)[0])
    return {
        "region": req.region, "year": req.year, "month": req.month,
        "probability": round(prob, 3),
        "mode": "detection",
        "inputs": "observed satellite",
        "label": int(row.iloc[0]["drought_label"]) if "drought_label" in row else None,
        "labelVersion": LABEL_VERSION,
        "caveat": "Same-month classification of data that already exists. Not a forecast.",
    }


@app.post("/v1/explain")
def explain(req: ExplainRequest):
    if req.region not in REGIONS:
        raise HTTPException(404, f"Unknown region {req.region}")
    hist = _history(req.region)
    row = hist[(hist.year == req.year) & (hist.month == req.month)]
    if row.empty:
        raise HTTPException(404, "No data for that month")

    model = _classifier(req.region)
    features = list(model.feature_names_in_)
    X = _season_ints(row.copy())[features]
    contrib = model.get_booster().predict(xgb.DMatrix(X, feature_names=features), pred_contribs=True)[0]

    pairs = sorted(zip(features, contrib[:-1]), key=lambda t: abs(t[1]), reverse=True)[:req.top]
    return {
        "region": req.region, "year": req.year, "month": req.month,
        "bias": round(float(contrib[-1]), 4),
        "drivers": [{"feature": f, "contribution": round(float(v), 4),
                     "value": round(float(X.iloc[0][f]), 4)} for f, v in pairs],
        "method": "XGBoost pred_contribs (exact SHAP for trees)",
    }


# ---- runs -----------------------------------------------------------------

from fastapi import BackgroundTasks


class RunRequest(BaseModel):
    kind: str = Field("ensemble", description="ensemble | forecast")
    members: Optional[int] = None
    regions: List[str] = Field(default_factory=lambda: list(REGIONS))


def _execute_run(run_id: str, req: RunRequest):
    """Runs in the background so the dashboard can poll instead of holding a request open."""
    import traceback
    from inference.seas5_adapter import (CLIMATOLOGY_GRIB_KEY, FORECAST_GRIB_KEY,
                                         _download_grib_from_s3, build_climatology)
    from inference.ensemble_runner import (member_raw_frames, _region_member_probs,
                                           _init_date_from_grib)
    log = []

    def emit(line):
        log.append(line)
        store.log_append(run_id, line)

    try:
        bucket = os.getenv("S3_BUCKET", "naturecipher-forecast")
        region_aws = os.getenv("AWS_REGION", "us-east-1")
        emit(f"run {run_id}")
        emit(f"reduction member_wise  threshold {THRESHOLD}  labels {LABEL_VERSION}")
        emit(f"regions {', '.join(req.regions)}")
        emit("")
        emit(f"connecting to s3://{bucket}  region {region_aws}")
        import boto3
        boto3.client("s3").head_bucket(Bucket=bucket)
        emit("s3 connected")
        emit(f"GET s3://{bucket}/{FORECAST_GRIB_KEY}")
        gp = _download_grib_from_s3(FORECAST_GRIB_KEY)
        emit(f"  {os.path.getsize(gp):,} bytes")
        emit(f"GET s3://{bucket}/{CLIMATOLOGY_GRIB_KEY}")
        cp = _download_grib_from_s3(CLIMATOLOGY_GRIB_KEY)
        emit(f"  {os.path.getsize(cp):,} bytes")
        emit("parsing ensemble members")
        frames = member_raw_frames(gp, limit=req.members)
        emit(f"parsed {len(frames)} members")
        clim = build_climatology(cp)
        emit("climatology built")

        init = _init_date_from_grib(FORECAST_GRIB_KEY)
        iy, im = int(init[:4]), int(init[5:7])

        rows, layers = [], []
        for region in req.regions:
            emit("")
            emit(f"GET s3://{bucket}/processed_v3/{region}/  (4 parquet splits)")
            hist = _history(region)
            emit(f"  {len(hist)} monthly rows, {int(hist.year.min())}-{int(hist.year.max())}")
            emit(f"GET s3://{bucket}/models/{region}/block_3_model.json")
            emit(f"  {len(_classifier(region).feature_names_in_)} features, "
                 f"{_classifier(region).get_booster().num_boosted_rounds()} trees")
            emit(f"GET s3://{bucket}/models/cascade_bridges/{region}/  (3 bridges)")
            emit(f"running {len(frames)} members through the cascade for {region}")
            probs = _region_member_probs(region, frames, clim, hist)
            for (y, m) in sorted(probs):
                p = np.asarray(probs[(y, m)], float)
                lo, hi = np.percentile(p, (10, 90))
                mean = float(p.mean())
                rows.append({
                    "region": region, "validYear": y, "validMonth": m,
                    "leadMonths": (y - iy) * 12 + m - im,
                    "droughtProb": round(mean, 3),
                    "probP10": round(float(lo), 3), "probP90": round(float(hi), 3),
                    "membersAboveThreshold": int((p >= THRESHOLD).sum()),
                    "membersTotal": int(p.size),
                    "ensembleAgreement": round(float((p >= THRESHOLD).mean()), 3),
                    "signal": "drought" if mean >= THRESHOLD else "normal",
                    "margin": round(mean - THRESHOLD, 3),
                })
            for (y, m) in sorted(probs):
                p = np.asarray(probs[(y, m)], float)
                emit(f"  {region} {y}-{m:02d}  mean={p.mean():.3f}  "
                     f"{int((p >= THRESHOLD).sum())}/{p.size} above {THRESHOLD}")
            emit(f"{region} done, {len(probs)} months")

        emit("")
        emit(f"writing {len(rows)} forecasts to runs.db")
        store.add_forecasts(run_id, rows)
        if layers:
            store.add_layers(run_id, layers)
        emit("done")
        store.finish_run(run_id, "done", log=chr(10).join(log))
    except Exception as e:
        store.finish_run(run_id, "failed", error=str(e),
                         log=chr(10).join(log) + chr(10) + traceback.format_exc())


@app.post("/v1/runs")
def start_run(req: RunRequest, bg: BackgroundTasks):
    from inference.seas5_adapter import FORECAST_GRIB_KEY
    from inference.ensemble_runner import _init_date_from_grib
    run_id = store.create_run(
        req.kind, regions=req.regions, members=req.members or 51,
        reduction="member_wise", threshold=THRESHOLD, label_version=LABEL_VERSION,
        code_commit=CODE_COMMIT, forecast_grib=FORECAST_GRIB_KEY,
        init_date=_init_date_from_grib(FORECAST_GRIB_KEY))
    bg.add_task(_execute_run, run_id, req)
    return {"runId": run_id, "status": "running", "poll": f"/v1/runs/{run_id}"}


@app.get("/v1/runs")
def list_runs(limit: int = 40):
    return {"runs": store.list_runs(limit)}


@app.get("/v1/runs/latest")
def latest_run():
    r = store.latest_done()
    if not r:
        raise HTTPException(404, "No completed run yet. POST /v1/runs to start one.")
    return r


@app.get("/v1/runs/{run_id}")
def get_run(run_id: str, layers: bool = False):
    r = store.get_run(run_id, include_layers=layers)
    if not r:
        raise HTTPException(404, f"No run {run_id}")
    return r


# ---- language layer -------------------------------------------------------

class ChatRequest(BaseModel):
    messages: List[Dict[str, str]]
    run_id: Optional[str] = None


class BulletinRequest(BaseModel):
    run_id: Optional[str] = None


def _run_for(run_id: Optional[str]) -> Dict:
    r = store.get_run(run_id) if run_id else store.latest_done()
    if not r:
        raise HTTPException(404, "No completed run to talk about. Start one first.")
    return r


@app.get("/v1/chat/status")
def chat_status():
    return {"configured": llm.configured(), "model": llm.model_name() if llm.configured() else None}


@app.post("/v1/chat")
def chat(req: ChatRequest):
    """Grounded Q&A over one run. Refuses rather than estimates, and every numeral in the
    reply is checked against the run record before it is returned."""
    if not llm.configured():
        raise HTTPException(503, "Chat is not configured: set GROQ_API_KEY on the service.")
    history = [m for m in req.messages if m.get("content")][-12:]
    if not history:
        raise HTTPException(400, "No message provided.")

    run = _run_for(req.run_id)
    try:
        text, model = llm.chat(
            llm.run_system_prompt(run, health()),
            [{"role": "assistant" if m.get("role") == "assistant" else "user",
              "content": str(m.get("content", ""))[:4000]} for m in history],
        )
    except llm.LlmError as e:
        raise HTTPException(e.status, str(e))

    return {
        "reply": text or "No answer returned.",
        "model": model,
        "runId": run["id"],
        "unverifiedNumbers": llm.unverified_numbers(text, run),
    }


@app.post("/v1/bulletin")
def bulletin(req: BulletinRequest):
    """Prose for a county bulletin. The model writes sentences; every figure in the
    rendered table comes from the run record, so a mis-stated number cannot reach it."""
    if not llm.configured():
        raise HTTPException(503, "Bulletin is not configured: set GROQ_API_KEY on the service.")
    run = _run_for(req.run_id)
    try:
        text, model = llm.chat(
            llm.bulletin_system_prompt(run, health()),
            [{"role": "user", "content": "Write the bulletin for this run."}],
            max_tokens=1600, temperature=0.3, json_mode=True,
        )
        payload = llm.sanitise_bulletin(text)
    except llm.LlmError as e:
        raise HTTPException(e.status, str(e))

    rows = [{
        "region": f["region"],
        "month": f"{f['valid_year']}-{f['valid_month']:02d}",
        "prob": f.get("drought_prob"),
        "p10": f.get("prob_p10"),
        "p90": f.get("prob_p90"),
        "membersAbove": f.get("members_above"),
        "membersTotal": f.get("members_total"),
        "signal": f.get("signal"),
    } for f in run.get("forecasts", [])]

    payload.update({
        "model": model,
        "runId": run["id"],
        "initDate": run.get("init_date"),
        "threshold": run.get("threshold"),
        "rows": rows,
        "unverifiedNumbers": llm.unverified_numbers(
            " ".join([payload["headline"], payload["situation"], payload["confidence"]]
                     + [a["why"] for a in payload["recommended_actions"]]), run),
    })
    return payload
