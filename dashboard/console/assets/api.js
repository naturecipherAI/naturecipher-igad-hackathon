/* Live model service client.

   The console must render with no server, so embedded CB_DATA stays the floor. When the
   service at CB_API is reachable the pages upgrade to live model output, and the footer
   says which of the two is on screen. It never silently mixes them. */
window.CB = window.CB || {}

CB.api = (() => {
  const BASE = (() => {
    const q = new URLSearchParams(location.search).get('api')
    if (q) { try { localStorage.setItem('cb-api', q) } catch {} return q.replace(/\/$/, '') }
    try { return (localStorage.getItem('cb-api') || 'http://localhost:8080').replace(/\/$/, '') } catch {}
    return 'http://localhost:8080'
  })()

  const state = { online: false, health: null, checkedAt: 0 }
  const listeners = new Set()
  const notify = () => listeners.forEach(fn => fn(state))

  async function call(path, { method = 'GET', body, timeout = 20000 } = {}) {
    const ctl = new AbortController()
    const t = setTimeout(() => ctl.abort(), timeout)
    try {
      const res = await fetch(BASE + path, {
        method,
        headers: body ? { 'Content-Type': 'application/json' } : undefined,
        body: body ? JSON.stringify(body) : undefined,
        signal: ctl.signal,
      })
      if (!res.ok) {
        /* FastAPI puts the human-readable reason in detail; surfacing the raw body
           instead puts JSON braces in front of the user */
        const body = await res.text().catch(() => '')
        let reason = body || res.statusText
        try { reason = JSON.parse(body).detail || reason } catch {}
        const err = new Error(reason)
        err.status = res.status
        throw err
      }
      return await res.json()
    } finally { clearTimeout(t) }
  }

  async function probe() {
    try {
      state.health = await call('/health', { timeout: 4000 })
      state.online = state.health.ok === true
    } catch {
      state.health = null
      state.online = false
    }
    state.checkedAt = Date.now()
    notify()
    paintBadge()
    return state.online
  }

  function paintBadge() {
    document.querySelectorAll('[data-api-badge]').forEach(el => {
      const h = state.health
      el.className = 'api-badge ' + (state.online ? 'live' : 'embedded')
      el.title = state.online
        ? `Model service reachable at ${BASE}. ${h.classifiers.length} classifiers, ${h.classifiers[0]?.features} features.`
        : `Model service not reachable at ${BASE}. Rendering the embedded issue instead.`
      el.textContent = state.online ? 'LIVE MODELS' : 'EMBEDDED'
    })
  }

  const api = {
    get base() { return BASE },
    get online() { return state.online },
    get health() { return state.health },
    onChange(fn) { listeners.add(fn); fn(state); return () => listeners.delete(fn) },
    probe,
    startRun: (opts = {}) => call('/v1/runs', { method: 'POST', body: opts }),
    listRuns: () => call('/v1/runs'),
    latestRun: () => call('/v1/runs/latest'),
    getRun: id => call(`/v1/runs/${id}`),
    models: () => call('/v1/models'),
    latestIssue: () => call('/v1/issues/latest'),
    forecast: (opts = {}) => call('/v1/forecast', { method: 'POST', body: opts, timeout: 240000 }),
    detect: (region, year, month) => call('/v1/detect', { method: 'POST', body: { region, year, month } }),
    explain: (region, year, month, top = 8) =>
      call('/v1/explain', { method: 'POST', body: { region, year, month, top } }),
    chatStatus: () => call('/v1/chat/status', { timeout: 4000 }),
    chat: (messages, runId) =>
      call('/v1/chat', { method: 'POST', body: { messages, run_id: runId }, timeout: 90000 }),
    bulletin: runId =>
      call('/v1/bulletin', { method: 'POST', body: { run_id: runId }, timeout: 120000 }),

    /* Prefer live, fall back to embedded, and always say which one you got. */
    async issue() {
      if (state.online) {
        try { return { source: 'live', payload: await api.latestIssue() } } catch {}
      }
      return { source: 'embedded', payload: CB_DATA.issues[CB_DATA.latestIssueId] }
    },
  }

  document.addEventListener('DOMContentLoaded', () => { paintBadge(); probe() })
  setInterval(probe, 60000)
  window.addEventListener('online', probe)
  window.addEventListener('offline', probe)

  return api
})()
