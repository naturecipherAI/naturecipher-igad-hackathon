---
type: prompt
status: ready
created: 2026-08-11
task: prompt for a fresh Claude Code session to build the console as static HTML
---

# Paste everything below into a fresh Claude Code session

Attach the reference images listed in "Reference images" before sending.

---

Build a clickable static-HTML prototype of the Cascade Bridge operator console. Frontend
only, no backend, no build step. The goal is to see exactly how it will look and feel before
any real engineering starts.

## Read first, completely, before writing any code

1. `thoughts/design/DASHBOARD-SPEC.md` — the five-band shell, the rail, all 12 pages
2. `thoughts/design/FRONTEND-BUILD-SPEC.md` — routes, page ids, data contracts, component
   contracts, button ids, per-page component trees
3. `dashboard/index.html` — the existing dashboard. Its typography, its honest empty states
   and its print stylesheet are already correct. Steal them.

The attached images are the visual reference. Match their layout grammar exactly: band
positions, spacing rhythm, the collapsed-to-expanded rail, floating layer panels with
histogram range handles, the bottom time scrubber, the teal primary button always top right.

## Hard constraints

1. **Static HTML only.** One `.html` file per page. No React, no bundler, no npm install.
   Vanilla JS in `<script type="module">`. This must open by double-clicking the file.
2. **No CDN, ever.** Vendor MapLibre into `console/vendor/`. The venue wifi will fail and a
   blank map in front of judges is the failure mode we are designing against.
3. **Mock data only**, in `console/data/*.json`, shaped exactly like the TypeScript
   interfaces in FRONTEND-BUILD-SPEC.md section 3. Do not invent extra fields. Do not
   simplify the shape. When the real API arrives it must be a URL swap and nothing else.
4. **Every number on screen comes from a JSON field.** No arithmetic in the view layer
   beyond formatting. If a number would need computing, precompute it into the mock JSON.
5. **Dark theme by default**, tokens exactly as in DASHBOARD-SPEC.md section "Tokens".
   Mono face and `font-variant-numeric: tabular-nums` on every numeral.
6. **No emojis anywhere.** Inline SVG icons only, stroke width 1.5.
7. **No comments in the code** unless a line does something non-obvious, in which case
   explain why, never what.

## Deliver this file structure

```
console/
  index.html              redirects to counties.html
  counties.html
  stations.html
  maps.html               Layer Explorer, the most important page
  maps-issues.html
  vegetation.html
  rainfall.html
  soil-moisture.html
  outlook.html
  reports.html
  triggers.html
  scorecard.html
  alerts.html
  settings.html
  assets/
    console.css           all tokens, shell, components
    shell.js              rail, band rendering, active-state, keyboard nav
    map.js               MapLibre setup, layer registry, split slider
    charts.js            sparklines, series, reliability, ensemble fan  (hand-rolled SVG)
    components.js        LayerPanel, TimeScrubber, MetricRow, TriggerMatrix, ViewModeToggle
    format.js            number, date and unit formatting in one place
  data/
    counties.json        11 counties, real names, real bboxes
    issue-2026-08.json   full Issue object, p10/p90/agreement/terciles POPULATED
    issue-2026-07.json   a second issue so the issue switcher has something to switch to
    layers.json          the layer registry, all five groups
    stations.json        ~40 stations across the 11 counties
    reports.json         ~12 field reports with message threads
    triggers.json        4 tenants
    skill.json           SkillReport plus reliability bins, lead-time curve, baselines
    alerts.json          ~15 alerts with delivery states
    kenya-counties.geojson   copy from dashboard/kenya-counties.geojson
  vendor/
    maplibre-gl.js
    maplibre-gl.css
```

## Mock data rules

- Use the real 11 counties: Turkana, Marsabit, Samburu, Isiolo, Wajir, Mandera, Garissa,
  Kitui, Makueni, Machakos, Tharaka-Nithi.
- Use these real probabilities for issue 2026-08, they are our actual model output:

```
ASAL North      Sep 0.093  Oct 0.243  Nov 0.337
ASAL Northeast  Sep 0.284  Oct 0.426  Nov 0.005
ASAL Eastern    Sep 0.934  Oct 0.345  Nov 0.031
```

- Populate `probP10`, `probP90` and `membersAboveThreshold` from these, which are also real:

```
North      Sep 0.086-0.094  0/51   Oct 0.212-0.255  33/51   Nov 0.280-0.397  47/51
Northeast  Sep 0.284-0.284 51/51   Oct 0.016-0.606  36/51   Nov 0.002-0.006   0/51
Eastern    Sep 0.934-0.934 51/51   Oct 0.340-0.340  51/51   Nov 0.002-0.092   1/51
```

- Set `run.ensembleReduction` to `"member_wise"` and `run.labelVersion` to `"vci3m_v1"`.
- Skill numbers in `skill.json` must be modest and honest: ROC AUC around 0.68, Brier Skill
  around 0.09. Do not invent impressive numbers. This product's whole argument is that it
  reports its real score.
- Mark at least two counties `hasModelCoverage: false` so the no-coverage state is visible.

## Pages, in build order

Build in this order and make each one work before starting the next.

**1. Shell** — `console.css` and `shell.js` first. Icon rail 56px, expands to 250px on the
hamburger, four groups with hairline dividers. Five bands. Active rail item is teal-filled.
Every page imports the same shell. Get this right and the other twelve are fast.

**2. counties.html** — three columns. County list with thumbnail, name, region, probability,
delta arrow, signal pill. Centre detail with five MetricRows and a probability series chart
showing the p10-p90 band and the threshold as a dashed rule. Right map with the selected
county highlighted. Table tab as a sortable table.

**3. maps.html** — the page that matters most.
   - Band three: closable layer chips, a `+` that opens a grouped layer picker, and the
     Single / Multi / Slider / Overlay toggle on the right.
   - Floating `LayerPanel` over the map: vertical histogram, two draggable circular handles
     that actually change the raster's display range, axis ticks drawn at the layer's class
     breaks, footer with two stats.
   - **Slider mode is the centrepiece.** Two synchronised maps, a draggable white divider,
     forecast on the left and observed on the right. This is the view that shows a
     probability of 0.976 from real satellite data against 0.049 from a forecast. Make it
     feel good.
   - Bottom time scrubber: 1M / 3M / 1Y plus Sep / Oct / Nov pills.
   - Since there are no real raster tiles, render the layers as a coloured county-polygon
     fill driven by the JSON, plus a soft blurred canvas gradient to suggest a continuous
     field. Do not fake satellite imagery.

**4. scorecard.html** — left skill report card with metric bars and per-county breakdown.
Right, two side-by-side panels with histogram strips above them. Two big numbers at the foot.
Below the fold: reliability diagram, skill against lead time, baseline bars.

**5. reports.html** — three columns. List, message thread with photo grid, composer. Include
the create form as a modal with topic chips and a photo grid with delete controls.

**6. triggers.html** — the editable threshold matrix. Editing a cell must update the
right-rail firing counts live, from the mock data, without a save.

**7–13.** stations, vegetation, rainfall, soil-moisture, outlook, alerts, settings. These
reuse the grammar already built. Vegetation, rainfall and soil-moisture are the same page
with a different layer id.

## Interaction requirements

- Every URL param in FRONTEND-BUILD-SPEC.md section 2 works and is shareable:
  `?issue=`, `?month=`, `?layers=`, `?mode=`, `?scope=`, `?threshold=`, `?period=`.
  Reading them on load and writing them on change is the whole state model. No framework.
- Keyboard: `[` toggles the rail, `1`–`4` switch view mode, `←`/`→` step the month.
- Every list has a visible empty state and a skeleton state. Add `?state=empty` and
  `?state=loading` to force them so they can be reviewed.
- Hover on a county highlights it on the map and in the list at the same time.

## Acceptance checks — run these before saying it is done

1. Open `console/counties.html` by double-clicking. It renders with no server.
2. Disconnect the network entirely. Every page still renders, including the maps.
3. `grep -rn "unpkg\|cdn\|googleapis" console/` returns nothing.
4. Every page shows the same rail with the same twelve items in the same order.
5. On `maps.html`, switch to Slider, drag the divider, drag both histogram handles, and step
   the month. Nothing flickers and no value on screen contradicts `data/issue-2026-08.json`.
6. On `triggers.html`, edit a threshold. The firing counts change immediately.
7. Print `scorecard.html` to PDF. It produces a clean report with no rail and no chrome.
8. Resize to 390px wide. The rail collapses to icons, the three columns become one, and
   nothing overflows horizontally.

## What not to do

- Do not build a backend, an API layer or a database.
- Do not add a framework or a bundler.
- Do not invent skill numbers that flatter the model.
- Do not use stock satellite imagery to make the maps look real.
- Do not add features that are not in the two spec files. If something seems missing, say so
  rather than inventing it.

Start with the shell. Show me `console.css` and `shell.js` plus `counties.html` before
continuing to the rest.

---

# Reference images to attach

Attach these, in this order. More than eight is counterproductive; the spec files carry the
detail and the images carry the feel.

| # | Image | What to extract from it |
|---|---|---|
| 1 | Rail collapsed next to rail expanded, dark | The rail, its groups, its dividers, the active teal fill |
| 2 | Maps with Slider mode, two layer panels | Band three, the histogram handles, the divider, map controls |
| 3 | Growth / NDVI page with left field list | Three-column layout, list row anatomy, bottom scrubber |
| 4 | Sensors page with detail panel and chart | List-detail-media pattern, period tabs, progress bars |
| 5 | Scouting Reports, list plus thread plus photos | Field Reports layout and the composer |
| 6 | Analytics Harvest Report, two rasters | Scorecard layout, histogram strips, big numbers |
| 7 | Planner Crop Rotation gantt with right rail | Triggers timeline and its ranked summary rail |
| 8 | VRA Prescription Maps card grid | Forecast Issues card grid and the List/Grid toggle |

Say explicitly in the message: "Match the layout grammar, not the colours. Our palette is in
DASHBOARD-SPEC.md. Ignore all agriculture terminology in these images; the domain is drought
early warning."
