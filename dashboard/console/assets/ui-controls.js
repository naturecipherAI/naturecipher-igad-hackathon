/* Custom listbox, popover and filter. Native <select> cannot be styled to match the
   console on Windows Chromium, and the option list renders in OS chrome that ignores
   the dark theme entirely. */
window.CB = window.CB || {}
CB.ui = CB.ui || {}

let openPop = null

function closeOpen() {
  if (!openPop) return
  openPop.el.remove()
  openPop.anchor.setAttribute('aria-expanded', 'false')
  openPop = null
}

document.addEventListener('mousedown', e => {
  if (openPop && !openPop.el.contains(e.target) && !openPop.anchor.contains(e.target)) closeOpen()
})
document.addEventListener('keydown', e => {
  if (e.key === 'Escape' && openPop) { const a = openPop.anchor; closeOpen(); a.focus() }
})
window.addEventListener('resize', closeOpen)
window.addEventListener('scroll', closeOpen, true)

function popover(anchor, html, { align = 'start', width } = {}) {
  closeOpen()
  const el = document.createElement('div')
  el.className = 'pop'
  el.innerHTML = html
  document.body.appendChild(el)

  const r = anchor.getBoundingClientRect()
  el.style.minWidth = (width || r.width) + 'px'
  const h = el.offsetHeight
  const below = window.innerHeight - r.bottom
  el.style.top = (below < h + 12 && r.top > h + 12 ? r.top - h - 6 : r.bottom + 6) + 'px'
  const left = align === 'end' ? r.right - el.offsetWidth : r.left
  el.style.left = Math.max(8, Math.min(left, window.innerWidth - el.offsetWidth - 8)) + 'px'

  anchor.setAttribute('aria-expanded', 'true')
  openPop = { el, anchor }
  return el
}

CB.ui.popover = popover
CB.ui.closePopover = closeOpen

/* ---------- select ---------- */

CB.ui.select = function select(host, opts) {
  const { options, onChange, placeholder = 'Select', searchable = options.length > 8 } = opts
  let value = opts.value

  /* Host may already be the trigger. Nesting a button inside a button, or inside the
     pre-styled .select label, double-borders it and breaks click targets. */
  let btn
  if (host.tagName === 'BUTTON') {
    btn = host
    btn.classList.add('sel')
  } else {
    btn = document.createElement('button')
    btn.type = 'button'
    btn.className = 'sel' + (opts.className ? ' ' + opts.className : '')
    host.classList.remove('select')
    host.style.display = 'contents'
    host.innerHTML = ''
    host.appendChild(btn)
  }
  btn.setAttribute('aria-haspopup', 'listbox')
  btn.setAttribute('aria-expanded', 'false')

  function current() { return options.find(o => o.value === value) }
  function paint() {
    const o = current()
    btn.innerHTML =
      `<span class="sel-val">${o ? o.label : `<span class="sel-ph">${placeholder}</span>`}</span>` +
      CB.icon('chevD', 'sm')
  }
  paint()

  function open() {
    if (openPop && openPop.anchor === btn) return closeOpen()
    const rows = options.map((o, i) =>
      `<button type="button" role="option" class="pop-row${o.value === value ? ' on' : ''}"
         data-v="${o.value}" data-i="${i}" tabindex="-1">
        ${o.dot ? `<span class="pop-dot" style="background:${o.dot}"></span>` : ''}
        <span class="pop-label">${o.label}</span>
        ${o.hint ? `<span class="pop-hint num">${o.hint}</span>` : ''}
        ${o.value === value ? CB.icon('check', 'sm') : ''}
      </button>`).join('')

    const el = popover(btn, `
      ${searchable ? `<div class="pop-search">${CB.icon('search', 'sm')}<input type="text" placeholder="Search" aria-label="Filter options"></div>` : ''}
      <div class="pop-list" role="listbox">${rows}</div>`, { width: Math.max(btn.offsetWidth, 190) })

    const list = el.querySelector('.pop-list')
    const input = el.querySelector('input')
    if (input) {
      input.focus()
      input.addEventListener('input', () => {
        const q = input.value.toLowerCase()
        let shown = 0
        list.querySelectorAll('.pop-row').forEach(r => {
          const hit = r.querySelector('.pop-label').textContent.toLowerCase().includes(q)
          r.hidden = !hit
          if (hit) shown++
        })
        let none = list.querySelector('.pop-none')
        if (!shown && !none) list.insertAdjacentHTML('beforeend', '<div class="pop-none">No match</div>')
        if (shown && none) none.remove()
      })
    } else {
      (list.querySelector('.pop-row.on') || list.querySelector('.pop-row'))?.focus()
    }

    list.addEventListener('click', e => {
      const row = e.target.closest('.pop-row')
      if (!row) return
      value = row.dataset.v
      paint(); closeOpen(); btn.focus()
      onChange && onChange(value)
    })

    el.addEventListener('keydown', e => {
      const rowsEls = [...list.querySelectorAll('.pop-row:not([hidden])')]
      const i = rowsEls.indexOf(document.activeElement)
      if (e.key === 'ArrowDown') { e.preventDefault(); rowsEls[Math.min(i + 1, rowsEls.length - 1)]?.focus() }
      if (e.key === 'ArrowUp') { e.preventDefault(); i <= 0 ? input?.focus() : rowsEls[i - 1].focus() }
      if (e.key === 'Enter' && document.activeElement?.classList.contains('pop-row')) {
        document.activeElement.click()
      }
    })
  }

  btn.addEventListener('click', open)
  return {
    get value() { return value },
    set value(v) { value = v; paint() },
    setOptions(next) { options.length = 0; options.push(...next); paint() },
  }
}

/* ---------- filter ---------- */

CB.ui.filter = function filter(host, opts) {
  const { groups, onChange } = opts
  let value = structuredClone(opts.value || {})

  let btn
  if (host.tagName === 'BUTTON') {
    btn = host
    btn.classList.add('filter-btn')
  } else {
    btn = document.createElement('button')
    btn.type = 'button'
    btn.className = 'btn btn-icon btn-ghost filter-btn'
    host.innerHTML = ''
    host.appendChild(btn)
  }
  btn.title = 'Filter'
  btn.setAttribute('aria-haspopup', 'dialog')
  btn.setAttribute('aria-expanded', 'false')

  const count = () => Object.values(value).reduce((n, a) => n + (a?.length || 0), 0)
  function paint() {
    const n = count()
    btn.innerHTML = CB.icon('filter') + (n ? `<span class="filter-badge num">${n}</span>` : '')
    btn.classList.toggle('on', n > 0)
  }
  paint()

  function open() {
    if (openPop && openPop.anchor === btn) return closeOpen()
    const body = groups.map(g => `
      <div class="pop-group">
        <div class="pop-group-hd">${g.label}</div>
        ${g.options.map(o => {
          const on = (value[g.id] || []).includes(o.value)
          return `<label class="pop-check">
            <input type="checkbox" data-g="${g.id}" data-v="${o.value}"${on ? ' checked' : ''}>
            <span class="box">${CB.icon('check', 'sm')}</span>
            ${o.dot ? `<span class="pop-dot" style="background:${o.dot}"></span>` : ''}
            <span class="pop-label">${o.label}</span>
            ${o.count != null ? `<span class="pop-hint num">${o.count}</span>` : ''}
          </label>`
        }).join('')}
      </div>`).join('')

    const el = popover(btn, `
      <div class="pop-hd"><span>Filter</span><button type="button" class="pop-clear" data-a="clear">Clear all</button></div>
      <div class="pop-scroll">${body}</div>
      <div class="pop-ft"><button type="button" class="btn btn-teal btn-sm" data-a="apply">Apply</button></div>
    `, { align: 'end', width: 240 })

    el.addEventListener('change', e => {
      const cb = e.target
      if (cb.type !== 'checkbox') return
      const g = cb.dataset.g
      value[g] = value[g] || []
      value[g] = cb.checked ? [...value[g], cb.dataset.v] : value[g].filter(v => v !== cb.dataset.v)
      if (!value[g].length) delete value[g]
      paint()
      onChange && onChange(value)
    })
    el.addEventListener('click', e => {
      const a = e.target.closest('[data-a]')?.dataset.a
      if (a === 'clear') {
        value = {}
        el.querySelectorAll('input[type=checkbox]').forEach(c => { c.checked = false })
        paint(); onChange && onChange(value)
      }
      if (a === 'apply') { closeOpen(); btn.focus() }
    })
  }

  btn.addEventListener('click', open)
  return { get value() { return value }, clear() { value = {}; paint(); onChange && onChange(value) } }
}

/* ---------- menu ---------- */

CB.ui.menu = function menu(host, items, { align = 'end' } = {}) {
  const btn = host.tagName === 'BUTTON' ? host : host.querySelector('button')
  if (!btn) return
  btn.setAttribute('aria-haspopup', 'menu')
  btn.addEventListener('click', () => {
    if (openPop && openPop.anchor === btn) return closeOpen()
    const el = popover(btn, `<div class="pop-list" role="menu">${items.map((it, i) =>
      it.sep ? '<hr class="pop-sep">'
        : `<button type="button" class="pop-row" role="menuitem" data-i="${i}"${it.disabled ? ' disabled' : ''}>
             ${it.icon ? CB.icon(it.icon, 'sm') : ''}<span class="pop-label">${it.label}</span>
             ${it.hint ? `<span class="pop-hint">${it.hint}</span>` : ''}
           </button>`).join('')}</div>`, { align, width: 200 })
    el.addEventListener('click', e => {
      const row = e.target.closest('.pop-row')
      if (!row) return
      closeOpen()
      items[+row.dataset.i]?.onSelect?.()
    })
  })
}

/* ---------- toast ---------- */

CB.ui.toast = function toast(msg, kind = 'ok') {
  let host = document.getElementById('cb-toasts')
  if (!host) {
    host = document.createElement('div')
    host.id = 'cb-toasts'
    document.body.appendChild(host)
  }
  const t = document.createElement('div')
  t.className = 'toast ' + kind
  t.innerHTML = CB.icon(kind === 'ok' ? 'check' : 'warn', 'sm') + `<span>${msg}</span>`
  host.appendChild(t)
  setTimeout(() => { t.classList.add('out'); setTimeout(() => t.remove(), 220) }, 2600)
}

/* ---------- dialog ---------- */

CB.ui.dialog = function dialog(opts) {
  const { title, body, confirmLabel = 'Save', cancelLabel = 'Cancel', mount, onConfirm } = opts

  const back = document.createElement('div')
  back.className = 'dlg-back'
  back.innerHTML = `
    <div class="dlg" role="dialog" aria-modal="true" aria-label="${title}">
      <div class="dlg-hd"><h2>${title}</h2>
        <button type="button" class="btn btn-icon btn-ghost" data-a="x" aria-label="Close">${CB.icon('x')}</button></div>
      <form class="dlg-body" novalidate>${body}</form>
      <div class="dlg-err" hidden></div>
      <div class="dlg-ft">
        <button type="button" class="btn" data-a="cancel">${cancelLabel}</button>
        <button type="button" class="btn btn-teal" data-a="ok">${confirmLabel}</button>
      </div>
    </div>`
  document.body.appendChild(back)

  const form = back.querySelector('.dlg-body')
  const err = back.querySelector('.dlg-err')
  mount && mount(form)

  const prev = document.activeElement
  const focusables = () => [...back.querySelectorAll('button,input,select,textarea,[tabindex]:not([tabindex="-1"])')]
    .filter(el => !el.disabled && el.offsetParent !== null)
  setTimeout(() => (form.querySelector('input,textarea,select') || focusables()[0])?.focus(), 0)

  function close() {
    back.remove()
    document.removeEventListener('keydown', onKey, true)
    prev?.focus?.()
  }
  function submit() {
    err.hidden = true
    const problem = onConfirm && onConfirm(form)
    if (typeof problem === 'string') { err.textContent = problem; err.hidden = false; return }
    close()
  }
  function onKey(e) {
    if (e.key === 'Escape') { e.stopPropagation(); close() }
    if (e.key === 'Enter' && e.target.tagName !== 'TEXTAREA') { e.preventDefault(); submit() }
    if (e.key === 'Tab') {
      const f = focusables()
      if (!f.length) return
      const i = f.indexOf(document.activeElement)
      if (e.shiftKey && i <= 0) { e.preventDefault(); f[f.length - 1].focus() }
      else if (!e.shiftKey && i === f.length - 1) { e.preventDefault(); f[0].focus() }
    }
  }
  document.addEventListener('keydown', onKey, true)
  back.addEventListener('click', e => {
    const a = e.target.closest('[data-a]')?.dataset.a
    if (a === 'ok') submit()
    if (a === 'cancel' || a === 'x') close()
    if (e.target === back) close()
  })
  return { close }
}

/* ---------- progressive upgrade of native <select> ----------
   Pages render their own markup and rebind on every render, so upgrading in place and
   keeping the original element (hidden, still authoritative) means existing
   addEventListener('change') handlers and .value reads keep working untouched. */

CB.ui.upgradeSelects = function upgradeSelects(root = document) {
  root.querySelectorAll('select:not([data-cb-up])').forEach(sel => {
    if (!sel.options.length) return
    sel.dataset.cbUp = '1'
    sel.setAttribute('tabindex', '-1')
    sel.setAttribute('aria-hidden', 'true')
    sel.style.cssText = 'position:absolute;width:1px;height:1px;opacity:0;pointer-events:none'

    const wrap = sel.closest('.select')
    if (wrap) {
      wrap.classList.remove('select')
      wrap.classList.add('select-host')
      wrap.querySelectorAll(':scope > svg.ic').forEach(s => s.remove())
    }

    const host = document.createElement('span')
    host.className = 'sel-host'
    sel.parentNode.insertBefore(host, sel)

    CB.ui.select(host, {
      value: sel.value,
      options: [...sel.options].map(o => ({ value: o.value, label: o.textContent.trim() })),
      onChange: v => {
        sel.value = v
        sel.dispatchEvent(new Event('input', { bubbles: true }))
        sel.dispatchEvent(new Event('change', { bubbles: true }))
      },
    })
  })
}

new MutationObserver(() => CB.ui.upgradeSelects()).observe(document.documentElement, {
  childList: true, subtree: true,
})
document.addEventListener('DOMContentLoaded', () => CB.ui.upgradeSelects())
CB.ui.upgradeSelects()

/* ---------- theme ---------- */

CB.theme = (() => {
  const KEY = 'cb-theme'
  const read = () => { try { return localStorage.getItem(KEY) } catch { return null } }
  /* the glyph never changes, so only the tooltip is rewritten. Replacing innerHTML
     here used to delete the rail label the shell had rendered inside the button. */
  function syncButtons(mode) {
    const m = mode || document.documentElement.getAttribute('data-theme')
    document.querySelectorAll('[data-theme-btn]').forEach(b => {
      if (!b.querySelector('svg.ic')) b.insertAdjacentHTML('afterbegin', CB.icon('contrast', 'lg'))
      b.title = m === 'dark' ? 'Switch to light mode' : 'Switch to dark mode'
    })
  }
  function apply(mode) {
    const m = mode === 'light' || mode === 'dark' ? mode
      : (matchMedia('(prefers-color-scheme: light)').matches ? 'light' : 'dark')
    document.documentElement.setAttribute('data-theme', m)
    syncButtons(m)
    return m
  }
  function set(mode) {
    try { mode ? localStorage.setItem(KEY, mode) : localStorage.removeItem(KEY) } catch {}
    const m = apply(mode)
    /* the map style is built from CSS custom properties, so it has to be rebuilt */
    window.dispatchEvent(new CustomEvent('cb-theme', { detail: { mode: m } }))
    return m
  }
  function toggle() { return set(document.documentElement.getAttribute('data-theme') === 'dark' ? 'light' : 'dark') }
  apply(read())
  matchMedia('(prefers-color-scheme: light)').addEventListener('change', () => { if (!read()) apply(null) })
  return { apply, set, toggle, syncButtons, get current() { return document.documentElement.getAttribute('data-theme') } }
})()

document.addEventListener('click', e => {
  if (e.target.closest('[data-theme-btn]')) CB.theme.toggle()
})
document.addEventListener('keydown', e => {
  if (e.key.toLowerCase() === 't' && !/input|textarea/i.test(e.target.tagName)) CB.theme.toggle()
})

/* ---------- account panels ---------- */

CB.account = function account(which) {
  const h = CB.api?.health
  if (which === 'profile') {
    return CB.ui.dialog({
      title: 'Profile',
      confirmLabel: 'Save',
      body: `
        <label class="fld"><span>Name</span><input id="pf-name" type="text" value="N. Kiplagat"></label>
        <label class="fld"><span>Email</span><input id="pf-email" type="text" value="n.kiplagat@icpac.net"></label>
        <label class="fld"><span>Role</span><input id="pf-role" type="text" value="Analyst" disabled></label>
        <label class="fld fld-check"><input id="pf-digest" type="checkbox" checked>
          <span class="box">${CB.icon('check', 'sm')}</span><span>Email me the monthly issue digest</span></label>`,
      onConfirm: root => {
        const n = root.querySelector('#pf-name').value.trim()
        if (!n) return 'Name cannot be empty'
        document.querySelectorAll('#rail-profile .rail-label').forEach(e => { e.textContent = n })
        document.querySelectorAll('#rail-profile .disc').forEach(e => {
          e.textContent = n.split(/\s+/).map(w => w[0]).join('').slice(0, 2).toUpperCase()
        })
        CB.toast('Profile updated')
      },
    })
  }
  if (which === 'org') {
    return CB.ui.dialog({
      title: 'Organisation',
      confirmLabel: 'Close', cancelLabel: 'Cancel',
      body: `
        <div class="kv"><span>Name</span><b>ICPAC</b></div>
        <div class="kv"><span>Kind</span><b>Regional climate centre</b></div>
        <div class="kv"><span>Counties in scope</span><b class="num">${CB_DATA.counties.length}</b></div>
        <div class="kv"><span>Members</span><b class="num">7</b></div>
        <div class="kv"><span>Label version</span><b class="num">${CB_DATA.issues[CB_DATA.latestIssueId]?.run?.labelVersion ?? 'vci3m_v1'}</b></div>
        <p class="fld-note">Tenant scoping is enforced server side. This prototype ships one tenant.</p>`,
      onConfirm: () => {},
    })
  }
  if (which === 'service') {
    const rows = h
      ? h.classifiers.map(c => `<div class="kv"><span>${c.region}</span><b class="num">${c.features} features · ${c.trees} trees</b></div>`).join('')
      : '<p class="fld-note">Not reachable. The console is rendering the embedded issue.</p>'
    return CB.ui.dialog({
      title: 'Model service',
      confirmLabel: 'Re-check', cancelLabel: 'Close',
      body: `
        <div class="kv"><span>Endpoint</span><b class="num">${CB.api?.base ?? '—'}</b></div>
        <div class="kv"><span>State</span><b>${CB.api?.online ? 'Reachable' : 'Not reachable'}</b></div>
        <div class="kv"><span>Label version</span><b class="num">${h?.labelVersion ?? '—'}</b></div>
        <div class="kv"><span>Threshold</span><b class="num">${h?.threshold ?? '—'}</b></div>
        ${rows}
        <p class="fld-note">Start it with <code>uvicorn inference.api:app --port 8080</code> in the model repo.</p>`,
      onConfirm: () => { CB.api?.probe().then(ok => CB.toast(ok ? 'Model service reachable' : 'Still not reachable', ok ? 'ok' : 'warn')) },
    })
  }
  if (which === 'signout') {
    return CB.ui.dialog({
      title: 'Sign out',
      confirmLabel: 'Sign out',
      body: '<p class="fld-note">This prototype has no session. Signing out clears your saved theme, basemap and rail state.</p>',
      onConfirm: () => {
        try { ['cb-theme', 'cb-basemap', 'cb-rail', 'cb-api'].forEach(k => localStorage.removeItem(k)) } catch {}
        CB.toast('Local preferences cleared')
        setTimeout(() => location.reload(), 600)
      },
    })
  }
}
