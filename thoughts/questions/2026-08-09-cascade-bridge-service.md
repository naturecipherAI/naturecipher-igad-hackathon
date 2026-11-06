---
type: questions
status: open
created: 2026-08-09
task: Reshape Cascade Bridge from a static dashboard into a hosted forecast-layer service
preset: default
---

# Cascade Bridge — from dashboard to forecast-layer service

## Verdict

**Reshape, not rewrite.** The requirement as stated ("switch from HTML to a proper webapp")
optimises the wrong layer. The goal is for ICPAC and IGAD to *ingest* Cascade Bridge, and a
partner ingests a layer, not a dashboard. Build the service the dashboard already reads from.
The client stays boring and static.

The rewrite is deferred until after 2026-08-18 (GHACOF74). Nothing in the hackathon rubric
rewards a framework migration, and the static build is the lowest-risk artifact to demo on
venue wifi.

## Scope after delete

Deleted entirely:

- The webapp rewrite as a pre-workshop task
- The dashboard as *the product* — demoted to reference client
- Any auth, roles or persistence in the client

Survives:

1. The four-model cascade and the drought classifier — the actual contribution
2. The forecast issue as a versioned, immutable artifact
3. A read API plus data artifacts (NetCDF, GeoTIFF, CAP) that ICPAC can pull
4. A thin static client that consumes the same public API any tenant would

## Requirements

**Functional**

- Publish a monthly forecast issue per SEAS5 initialization, immutable once issued
- Serve each issue as: JSON payload, NetCDF (gridded), GeoTIFF (per month/variable), CAP alert
  when a region crosses its tenant-configured threshold
- Expose per-tenant API keys with a documented read endpoint and issue history
- Carry ensemble distribution per forecast, not a point estimate: p10, p90, member agreement,
  tercile probabilities
- Serve verification metrics per region alongside every issue (ROC AUC, Brier Skill Score vs
  climatology, base rate, baselines)
- Reference client renders any issue from the API with no build step

**Non-functional (numbers)**

| Concern | Target |
|---|---|
| Issue cadence | 1 per month, within 72h of SEAS5 initialization |
| Read latency | p95 < 300 ms for issue payloads (CDN-served) |
| Availability, read path | 99.5% monthly |
| Batch run wall-clock | < 15 min for 51 members × all regions |
| Marginal cost per added region | < $5/month |
| Client cold load, 3G | < 3 s to first rendered forecast |
| Build deadline | design 2026-08-09 to 08-11; implementation begins after 2026-08-18 |

**Actors**

- ICPAC ingest jobs (machine, scheduled pull)
- National met agencies (machine)
- County drought committees (human, via reference client or bulletin PDF)
- Anticipatory-action funds (machine, threshold-triggered CAP)
- Nature Cipher batch runner (writes issues)

**Inputs / outputs**

- In: ECMWF SEAS5 GRIB (51 members), ERA5 processed history (parquet), trained bridge and
  classifier models
- Out: `issue.json`, `forecast.nc`, `*.tif`, `alert.cap`, `validation.json`

**Acceptance criteria**

1. `GET /v1/issues/latest` returns a payload whose every forecast carries non-null `prob_p10`,
   `prob_p90`, `ensemble_agreement` and tercile probabilities
2. A run asserts all 51 classifier features are present; zero-filled features fail the run
   rather than being silently substituted
3. Two runs on the same initialization produce byte-identical payloads
4. Issue N remains retrievable and unchanged after issue N+1 publishes
5. The reference client renders a full issue with network disabled after first load
6. A tenant can pull NetCDF and load it in QGIS without a format conversion step

## Out of scope

- Authoring or editing forecasts through the UI
- User accounts for county officers (bulletin PDF and CAP cover them)
- SMS/USSD last-mile delivery — that is a partner's channel, not ours
- Training pipeline as a hosted service; training stays offline and versioned
- Any IGAD member state beyond Kenya until a region has trained models and published baselines
- Real-time or sub-monthly updates; SEAS5 is monthly and pretending otherwise is dishonest

## Open questions

| # | Question | Why it matters | Answer / assumption |
|---|---|---|---|
| 1 | When does the rewrite ship? | Risking a working demo for zero rubric points | **Answered:** after 2026-08-18 |
| 2 | Who operates it in 12 months? | Drives auth, tenancy, cost model, SLA | **Answered:** Nature Cipher hosts; ICPAC and counties are tenants |
| 3 | Primary product? | Determines whether a webapp is built at all | **Answered:** API + data layer; dashboard is reference client |
| 4 | Does S3 access exist today? | Blocks ensemble fix, terciles, SHAP, verification | **Unanswered after 5 asks.** Assumption: not yet available. Plan assumes design-only until confirmed |
| 5 | Does the classifier survive proper verification? | If AUC is at chance, the service has no product | **Unknown.** Assumption: unproven. Verification is a gate on the build, not a later nicety |

Question 5 is the real one. Everything above assumes a model worth serving. Current published
metrics do not establish that — the classifier flags 58–71% of months against a 25% base rate,
and cascade lift over ERA5-only is negative in two of three regions. **Building the service
before verification passes would be optimising a thing that should not exist.**

## Failure modes

| Failure | How it shows | Detection |
|---|---|---|
| Model has no real skill | AUC near 0.5, Brier Skill Score ≤ 0 vs climatology | Verification gate before any service work |
| Silent feature zero-fill | Probabilities drift with no code change | Run-time assertion on 51-feature coverage |
| Issue mutated after publication | A partner's archived alert no longer matches ours | Content hash per issue, checked on read |
| Ensemble collapsed before the cascade | Probabilities damped, extremes lost | Regression test: 51 members in, 51 probabilities out |
| Client breaks on venue wifi | Blank map in front of judges | Offline load test with network disabled |
