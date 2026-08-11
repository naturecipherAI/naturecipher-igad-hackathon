"""
Run store.

SQLite because it needs no server, survives a laptop reboot and works with no network,
which are the same constraints the dashboard is built under. One file, at CB_DB or
./runs.db by default.

A run is immutable once it reaches done or failed. Re-running writes a new row, so the
history is a ledger rather than a mutable current state.
"""

import json
import os
import sqlite3
import time
import uuid
from contextlib import contextmanager
from pathlib import Path
from typing import Dict, List, Optional

DB_PATH = Path(os.getenv("CB_DB", Path(__file__).resolve().parents[1] / "runs.db"))

SCHEMA = """
CREATE TABLE IF NOT EXISTS runs (
    id            TEXT PRIMARY KEY,
    kind          TEXT NOT NULL,          -- forecast | ensemble | detect | hindcast
    status        TEXT NOT NULL,          -- queued | running | done | failed
    started_at    REAL NOT NULL,
    finished_at   REAL,
    duration_s    REAL,
    init_date     TEXT,                   -- from the GRIB, never the clock
    members       INTEGER,
    reduction     TEXT,                   -- mean | member_wise
    threshold     REAL,
    label_version TEXT,
    code_commit   TEXT,
    forecast_grib TEXT,
    regions       TEXT,                   -- json list
    error         TEXT,
    log           TEXT
);
CREATE INDEX IF NOT EXISTS idx_runs_started ON runs(started_at DESC);

CREATE TABLE IF NOT EXISTS run_forecasts (
    run_id            TEXT NOT NULL,
    region            TEXT NOT NULL,
    valid_year        INTEGER NOT NULL,
    valid_month       INTEGER NOT NULL,
    lead_months       INTEGER,
    drought_prob      REAL NOT NULL,
    prob_p10          REAL,
    prob_p90          REAL,
    members_above     INTEGER,
    members_total     INTEGER,
    ensemble_agreement REAL,
    signal            TEXT,
    margin            REAL,
    PRIMARY KEY (run_id, region, valid_year, valid_month),
    FOREIGN KEY (run_id) REFERENCES runs(id)
);

/* Bridge output. Stored for provenance, not shown by default: the rainfall bridge is
   mis-scaled against observed CHIRPS and the day-LST bridge returns anomaly-like values,
   so these are diagnostics until the target scaling is fixed. */
CREATE TABLE IF NOT EXISTS run_layers (
    run_id      TEXT NOT NULL,
    region      TEXT NOT NULL,
    valid_year  INTEGER NOT NULL,
    valid_month INTEGER NOT NULL,
    layer       TEXT NOT NULL,            -- chirps_precip_mm | ndvi_mean | lst_day_c
    value       REAL,
    climatology REAL,                     -- 1991-2024 mean for the same calendar month
    trusted     INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (run_id, region, valid_year, valid_month, layer),
    FOREIGN KEY (run_id) REFERENCES runs(id)
);
"""


@contextmanager
def conn():
    c = sqlite3.connect(DB_PATH, timeout=30)
    c.row_factory = sqlite3.Row
    try:
        yield c
        c.commit()
    finally:
        c.close()


def init() -> None:
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    with conn() as c:
        c.executescript(SCHEMA)


def create_run(kind: str, **meta) -> str:
    run_id = f"{kind}-{time.strftime('%Y%m%dT%H%M%S')}-{uuid.uuid4().hex[:6]}"
    with conn() as c:
        c.execute(
            "INSERT INTO runs (id, kind, status, started_at, regions, members, reduction,"
            " threshold, label_version, code_commit, forecast_grib, init_date)"
            " VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
            (run_id, kind, "running", time.time(), json.dumps(meta.get("regions") or []),
             meta.get("members"), meta.get("reduction"), meta.get("threshold"),
             meta.get("label_version"), meta.get("code_commit"),
             meta.get("forecast_grib"), meta.get("init_date")))
    return run_id


def finish_run(run_id: str, status: str, error: Optional[str] = None, log: str = "") -> None:
    with conn() as c:
        row = c.execute("SELECT started_at FROM runs WHERE id=?", (run_id,)).fetchone()
        started = row["started_at"] if row else time.time()
        now = time.time()
        c.execute("UPDATE runs SET status=?, finished_at=?, duration_s=?, error=?, log=?"
                  " WHERE id=?", (status, now, now - started, error, log[-8000:], run_id))


def log_append(run_id: str, line: str) -> None:
    """Append one line so the console can stream progress instead of waiting for the end."""
    stamped = f"[{time.strftime('%H:%M:%S')}] {line}"
    with conn() as c:
        c.execute("UPDATE runs SET log = COALESCE(log,'') || ? WHERE id=?",
                  (stamped + chr(10), run_id))


def add_forecasts(run_id: str, rows: List[Dict]) -> None:
    with conn() as c:
        c.executemany(
            "INSERT OR REPLACE INTO run_forecasts (run_id, region, valid_year, valid_month,"
            " lead_months, drought_prob, prob_p10, prob_p90, members_above, members_total,"
            " ensemble_agreement, signal, margin) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
            [(run_id, r["region"], r["validYear"], r["validMonth"], r.get("leadMonths"),
              r["droughtProb"], r.get("probP10"), r.get("probP90"),
              r.get("membersAboveThreshold"), r.get("membersTotal"),
              r.get("ensembleAgreement"), r.get("signal"), r.get("margin")) for r in rows])


def add_layers(run_id: str, rows: List[Dict]) -> None:
    with conn() as c:
        c.executemany(
            "INSERT OR REPLACE INTO run_layers (run_id, region, valid_year, valid_month,"
            " layer, value, climatology, trusted) VALUES (?,?,?,?,?,?,?,?)",
            [(run_id, r["region"], r["validYear"], r["validMonth"], r["layer"],
              r.get("value"), r.get("climatology"), int(r.get("trusted", 0))) for r in rows])


def list_runs(limit: int = 40) -> List[Dict]:
    with conn() as c:
        rows = c.execute("SELECT * FROM runs ORDER BY started_at DESC LIMIT ?", (limit,)).fetchall()
    return [dict(r) for r in rows]


def get_run(run_id: str, include_layers: bool = False) -> Optional[Dict]:
    with conn() as c:
        r = c.execute("SELECT * FROM runs WHERE id=?", (run_id,)).fetchone()
        if not r:
            return None
        out = dict(r)
        out["regions"] = json.loads(out.get("regions") or "[]")
        out["forecasts"] = [dict(x) for x in c.execute(
            "SELECT * FROM run_forecasts WHERE run_id=? ORDER BY region, valid_year, valid_month",
            (run_id,)).fetchall()]
        out["layers"] = [dict(x) for x in c.execute(
            "SELECT * FROM run_layers WHERE run_id=? ORDER BY region, valid_year, valid_month, layer",
            (run_id,)).fetchall()] if include_layers else []
    return out


def latest_done(kind: Optional[str] = None) -> Optional[Dict]:
    with conn() as c:
        q = "SELECT id FROM runs WHERE status='done'"
        args = []
        if kind:
            q += " AND kind=?"
            args.append(kind)
        q += " ORDER BY started_at DESC LIMIT 1"
        r = c.execute(q, args).fetchone()
    return get_run(r["id"]) if r else None
