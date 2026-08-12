/* Open data sources.

   Everything here is fetched live from a public API with no key. Each series carries a
   `provenance` string, and the UI prints it next to the chart, so a reader can always
   tell measured data from anything else. Nothing in this file invents a number.

   Sources
     Open-Meteo Archive   ERA5 reanalysis, 1940 to ~5 days ago   https://open-meteo.com/en/docs/historical-weather-api
     Open-Meteo Forecast  16 day forecast                        https://open-meteo.com/en/docs
   Licence: CC BY 4.0, attribution required and printed in the footer.

   Not available without credentials, and therefore never synthesised here:
     MODIS NDVI and VCI3M   needs NASA Earthdata or Earth Engine auth
     CHIRPS rainfall        no CORS-enabled public endpoint
     IPC phase classes      API key required
*/
window.CB = window.CB || {}

CB.sources = (() => {
  const ARCHIVE = 'https://archive-api.open-meteo.com/v1/archive'
  const FORECAST = 'https://api.open-meteo.com/v1/forecast'
  const ATTRIB = 'ERA5 via Open-Meteo, CC BY 4.0'
  const CACHE_KEY = 'cb-src-v1'
  const TTL_MS = 12 * 60 * 60 * 1000

  const mem = new Map()
  let disk = {}
  try { disk = JSON.parse(localStorage.getItem(CACHE_KEY) || '{}') } catch {}

  function put(key, value) {
    mem.set(key, value)
    disk[key] = { at: Date.now(), value }
    try { localStorage.setItem(CACHE_KEY, JSON.stringify(disk)) } catch { disk = {} }
  }
  function get(key) {
    if (mem.has(key)) return mem.get(key)
    const d = disk[key]
    if (d && Date.now() - d.at < TTL_MS) { mem.set(key, d.value); return d.value }
    return null
  }

  async function json(url, timeout = 20000) {
    const ctl = new AbortController()
    const t = setTimeout(() => ctl.abort(), timeout)
    try {
      const r = await fetch(url, { signal: ctl.signal })
      if (!r.ok) throw new Error(`${r.status} ${r.statusText}`)
      return await r.json()
    } finally { clearTimeout(t) }
  }

  const ym = iso => iso.slice(0, 7)

  function monthly(times, values, how) {
    const acc = new Map()
    for (let i = 0; i < times.length; i++) {
      const v = values[i]
      if (v === null || v === undefined) continue
      const k = ym(times[i])
      const a = acc.get(k) || { sum: 0, n: 0 }
      a.sum += v; a.n++
      acc.set(k, a)
    }
    const out = []
    for (const [k, a] of [...acc.entries()].sort()) {
      out.push({ month: k, value: how === 'sum' ? +a.sum.toFixed(1) : +(a.sum / a.n).toFixed(2), days: a.n })
    }
    return out
  }

  /* Monthly ERA5 series for one county. months back from today. */
  async function countyClimate(county, monthsBack = 24) {
    const key = `clim:${county.id}:${monthsBack}`
    const hit = get(key)
    if (hit) return hit

    const end = new Date(Date.now() - 6 * 864e5)
    const start = new Date(end); start.setMonth(start.getMonth() - monthsBack)
    const iso = d => d.toISOString().slice(0, 10)
    const [lon, lat] = county.centroid

    const url = `${ARCHIVE}?latitude=${lat}&longitude=${lon}` +
      `&start_date=${iso(start)}&end_date=${iso(end)}` +
      `&daily=precipitation_sum,temperature_2m_max,temperature_2m_min,et0_fao_evapotranspiration` +
      `&timezone=UTC`

    const d = await json(url, 30000)
    const t = d.daily.time
    const value = {
      provenance: ATTRIB,
      fetchedAt: Date.now(),
      lat: d.latitude, lon: d.longitude, elevation: d.elevation,
      rainfallMm: monthly(t, d.daily.precipitation_sum, 'sum'),
      tMaxC: monthly(t, d.daily.temperature_2m_max, 'mean'),
      tMinC: monthly(t, d.daily.temperature_2m_min, 'mean'),
      et0Mm: monthly(t, d.daily.et0_fao_evapotranspiration, 'sum'),
    }
    put(key, value)
    return value
  }

  /* Rainfall anomaly against a real climatology, not an invented baseline. */
  async function rainfallAnomaly(county, baselineYears = 10) {
    const key = `anom:${county.id}:${baselineYears}`
    const hit = get(key)
    if (hit) return hit

    const now = new Date(Date.now() - 6 * 864e5)
    const from = new Date(now); from.setFullYear(from.getFullYear() - baselineYears)
    const iso = d => d.toISOString().slice(0, 10)
    const [lon, lat] = county.centroid

    const d = await json(`${ARCHIVE}?latitude=${lat}&longitude=${lon}` +
      `&start_date=${iso(from)}&end_date=${iso(now)}&daily=precipitation_sum&timezone=UTC`, 40000)

    const series = monthly(d.daily.time, d.daily.precipitation_sum, 'sum')
    const byCalMonth = new Map()
    for (const p of series) {
      const m = +p.month.slice(5)
      const a = byCalMonth.get(m) || []
      a.push(p.value)
      byCalMonth.set(m, a)
    }
    const clim = {}
    for (const [m, arr] of byCalMonth) clim[m] = arr.reduce((s, v) => s + v, 0) / arr.length

    const value = {
      provenance: ATTRIB,
      baselineYears,
      climatologyMm: clim,
      series: series.map(p => {
        const c = clim[+p.month.slice(5)] || 0
        return { month: p.month, mm: p.value, climMm: +c.toFixed(1),
                 anomalyPct: c > 0 ? Math.round(((p.value - c) / c) * 100) : null }
      }),
    }
    put(key, value)
    return value
  }

  async function forecast16(county) {
    const key = `fc16:${county.id}`
    const hit = get(key)
    if (hit) return hit
    const [lon, lat] = county.centroid
    const d = await json(`${FORECAST}?latitude=${lat}&longitude=${lon}` +
      `&daily=precipitation_sum,temperature_2m_max,precipitation_probability_max` +
      `&forecast_days=16&timezone=UTC`)
    const value = {
      provenance: 'Open-Meteo forecast, CC BY 4.0',
      days: d.daily.time.map((t, i) => ({
        date: t,
        rainMm: d.daily.precipitation_sum[i],
        tMaxC: d.daily.temperature_2m_max[i],
        rainProbPct: d.daily.precipitation_probability_max?.[i] ?? null,
      })),
    }
    put(key, value)
    return value
  }

  async function many(counties, fn, concurrency = 4) {
    const out = {}
    const queue = [...counties]
    await Promise.all(Array.from({ length: concurrency }, async () => {
      while (queue.length) {
        const c = queue.shift()
        try { out[c.id] = await fn(c) } catch (e) { out[c.id] = { error: String(e.message || e) } }
      }
    }))
    return out
  }

  return {
    ATTRIB,
    countyClimate,
    rainfallAnomaly,
    forecast16,
    many,
    clearCache() { mem.clear(); disk = {}; try { localStorage.removeItem(CACHE_KEY) } catch {} },
    /* Declared so a page can render "not available" instead of a plausible-looking line. */
    unavailable: {
      ndvi: 'MODIS NDVI needs NASA Earthdata authentication. No open keyless endpoint.',
      vci3m: 'VCI3M is derived from MODIS NDVI, so it inherits the same constraint.',
      chirps: 'CHIRPS has no CORS-enabled public API. Server-side ingest required.',
      ipc: 'IPC phase classification requires an API key.',
    },
  }
})()
