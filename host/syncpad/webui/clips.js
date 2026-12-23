/* SyncPad window · the "Clipboard history" section: what was copied on this laptop, its phones and linked laptops.
   ClipsPage.mount(el, {api, toast, svg, esc, Sheet, closeX, switchHtml, seg}), unmount(), state(d), search().
   The list comes with previews only (cliphist.History.state); whole texts and pictures are asked for one at a time.
   Everything in it was written elsewhere: it goes into the page through textContent or esc(), never as HTML. */
'use strict';
window.ClipsPage = (() => {
  const ICONS = {
    text: '<path d="M4 6h16M4 12h16M4 18h9"/>', link: '<path d="M10 14a5 5 0 0 0 7 0l3-3a5 5 0 0 0-7-7l-1 1"/><path d="M14 10a5 5 0 0 0-7 0l-3 3a5 5 0 0 0 7 7l1-1"/>',
    picture: '<rect x="3" y="4" width="18" height="16" rx="2"/><circle cx="9" cy="10" r="2"/><path d="m21 17-5-5-9 8"/>', done: '<path d="m5 12.5 4.5 4.5L19 7.5"/>',
    open: '<path d="M14 4h6v6M20 4l-9 9M18 14v5a1 1 0 0 1-1 1H5a1 1 0 0 1-1-1V7a1 1 0 0 1 1-1h5"/>', more: '<path d="m6 9 6 6 6-6"/>',
    eye: '<path d="M2.5 12S6 5.5 12 5.5 21.5 12 21.5 12 18 18.5 12 18.5 2.5 12 2.5 12z"/><circle cx="12" cy="12" r="2.8"/>',
    send: '<path d="M21 3 10 14M21 3l-7 18-4-7-7-4z"/>', pin: '<path d="M9 3h6l-1 6 4 4H6l4-4z"/><path d="M12 13v8"/>',
    bin: '<path d="M4 7h16M10 11v6M14 11v6M6 7l1 13h10l1-13M9 7V4h6v3"/>', find: '<circle cx="11" cy="11" r="7"/><path d="m20 20-3.5-3.5"/>',
    phone: '<rect x="7" y="2.5" width="10" height="19" rx="2.5"/><path d="M11 18.5h2"/>', laptop: '<rect x="4" y="5" width="16" height="11" rx="1.5"/><path d="M2 19h20"/>',
  };
  const icon = n => `<svg viewBox="0 0 24 24" aria-hidden="true">${ICONS[n]}</svg>`;
  const num = n => Number(n || 0).toLocaleString('en-US');
  const KIND = { text: 'Text', link: 'Link', picture: 'Picture' };

  let D = null;                 // the newest state, null until the first one
  let H = null;                 // helpers given to mount
  let U = null;                 // the page while it is mounted
  let q = '', kind = 'all', dev = 'all';
  let hits = null;              // ids the laptop found for q in whole texts (the page has only the beginnings)
  const thumbs = new Map();     // id -> data URL
  const nodes = new Map();      // id -> row
  const open = new Map();       // id -> the whole text, while it is shown

  /* ---------------------------------------------------------------- words */
  const clock = at => new Date(at * 1000).toLocaleTimeString([], { hour: 'numeric', minute: '2-digit' });
  const day = d => new Date(d.getFullYear(), d.getMonth(), d.getDate()).getTime();
  function group(at) {
    const d = new Date(at * 1000), now = new Date(), days = Math.round((day(now) - day(d)) / 864e5);
    if (days <= 0) return 'Today'; if (days === 1) return 'Yesterday';
    return d.toLocaleDateString([], { weekday: 'long', day: 'numeric', month: 'long', ...(d.getFullYear() !== now.getFullYear() ? { year: 'numeric' } : {}) });
  }
  function when(at, dated) {
    const s = Date.now() / 1000 - at;
    const g = group(at), t = s < 60 ? 'Just now' : s < 3600 ? `${Math.floor(s / 60)} min ago` : clock(at);
    return dated && g !== 'Today' ? `${g.replace(/^\p{L}+ (?=\d)/u, '')}, ${clock(at)}` : t;
  }
  const size = b => b > 1048576 ? (b / 1048576).toFixed(1) + ' MB' : Math.max(1, Math.round(b / 1024)) + ' KB';
  const long = i => i.kind !== 'picture' && (i.n > 260 || (i.s.match(/\n/g) || []).length > 2);
  const about = i => i.kind === 'picture' ? `${num(i.w)} × ${num(i.h)} · ${size(i.size)}` : i.n > 260 ? `${num(i.n)} characters${i.cut ? ', the rest was not kept' : ''}` : '';

  /* ---------------------------------------------------------------- which ones are shown */
  const words = () => q.toLowerCase().split(/\s+/).filter(Boolean);
  function shown() {
    const w = words();
    return D.items.filter(i => (kind === 'all' || i.kind === kind) && (dev === 'all' || i.sid === dev)
      && (!w.length || (hits && hits.has(i.id)) || w.every(x => `${i.s || ''}\n${i.src}`.toLowerCase().includes(x))));
  }
  let asking = 0;
  function ask() {
    clearTimeout(U.wait); hits = null; const n = ++asking, text = q.trim();
    if (text) U.wait = setTimeout(async () => { const ids = await H.api('clips_search', text); if (U && n === asking && ids) { hits = new Set(ids); paint(); } }, 120);
  }

  /* ---------------------------------------------------------------- one row */
  const act = (what, name, ic, extra = '') => `<button class="ibtn" data-act="${what}" tabindex="-1" aria-label="${name}" title="${name}" ${extra}>${icon(ic)}</button>`;
  function make(i) {
    const r = document.createElement('div'); r.className = 'cl-row'; r.dataset.id = i.id; r.setAttribute('role', 'row');
    r.innerHTML = `<div class="cl-cell" role="gridcell"><button class="cl-main" data-act="copy" tabindex="-1"><span class="cl-ic"></span><span class="cl-body"><span class="cl-text"></span><span class="cl-meta"></span></span></button></div>
      <div class="cl-acts" role="gridcell">${i.kind === 'link' ? act('browse', 'Open link', 'open') : ''}${i.kind === 'picture' ? act('look', 'Look at the picture', 'eye') : ''}${long(i) ? act('all', 'Show all', 'more', 'aria-expanded="false"') : ''}${act('send', 'Send to a device', 'send', 'aria-haspopup="menu"')}${act('pin', 'Pin', 'pin', 'aria-pressed="false"')}${act('delete', 'Delete', 'bin')}</div>`;
    const ic = r.querySelector('.cl-ic'), t = r.querySelector('.cl-text');
    if (i.kind === 'picture') {
      ic.className = 'cl-ic cl-pic'; ic.innerHTML = icon('picture'); t.textContent = 'Picture';
      thumbs.has(i.id) ? picture(r, thumbs.get(i.id)) : U.eye.observe(r);
    } else { ic.innerHTML = icon(i.kind); t.textContent = i.s; }
    if (i.kind === 'link') r.querySelector('[data-act=browse]').title = 'Open ' + i.s;
    return r;
  }
  function picture(r, url) { const im = new Image(); im.alt = ''; im.src = url; r.querySelector('.cl-ic').replaceChildren(im); }
  function fresh(r, i) {
    const say = [`From ${i.type === 'this' ? 'this laptop' : i.src}`, when(i.at, i.pin), about(i)].filter(Boolean).join(' · ');
    const meta = r.querySelector('.cl-meta'); if (meta.textContent !== say) meta.textContent = say;
    const main = r.querySelector('.cl-main'), name = `Copy ${KIND[i.kind].toLowerCase()}${i.s ? ': ' + i.s.slice(0, 120) : ''}. ${say}`;
    if (main.getAttribute('aria-label') !== name) main.setAttribute('aria-label', name);
    if (r.classList.contains('pinned') !== i.pin) {
      r.classList.toggle('pinned', i.pin); const p = r.querySelector('[data-act=pin]');
      p.setAttribute('aria-pressed', i.pin); p.title = i.pin ? 'Unpin' : 'Pin';
    }
  }

  /* ---------------------------------------------------------------- the list: rows are kept and only moved, so 200 stay quick */
  function place(box, want) {
    let at = box.firstElementChild;
    for (const el of want) { if (el === at) at = at.nextElementSibling; else box.insertBefore(el, at); }
    while (at) { const next = at.nextElementSibling; at.remove(); at = next; }
  }
  function paint() {
    if (!U || !D) return;
    const root = U.root, off = !D.on, none = D.on && !D.items.length;
    root.classList.toggle('bare', off || none);
    U.sub.textContent = off ? 'Off. Nothing you copy is kept' : D.keep ? 'Kept after a restart, encrypted on this laptop' : 'Forgotten when SyncPad closes. Pinned entries stay, encrypted on this laptop';
    U.fault.hidden = D.saved !== false; U.clear.hidden = off || none; U.opts.hidden = off;
    devices();
    const list = D.on ? shown() : [], had = document.activeElement, focus = U.list.contains(had) ? had : null;
    const groups = new Map(), few = U.ready && list.filter(i => !nodes.has(i.id)).length < 4;      // a new copy slides in, a whole list does not
    for (const i of [...list.filter(x => x.pin), ...list.filter(x => !x.pin)]) {
      const g = i.pin ? 'Pinned' : group(i.at); let r = nodes.get(i.id);
      if (!r) { r = make(i); nodes.set(i.id, r); if (few) { r.classList.add('enter'); r.addEventListener('animationend', () => r.classList.remove('enter'), { once: true }); } }
      fresh(r, i); groups.has(g) ? groups.get(g).push(r) : groups.set(g, [r]);
    }
    const alive = new Set(D.items.map(i => i.id));
    for (const [id, r] of nodes) if (!alive.has(id)) { U.eye.unobserve(r); nodes.delete(id); thumbs.delete(id); open.delete(id); }
    place(U.list, [...groups].map(([g, rows]) => {
      let s = U.groups.get(g);
      if (!s) { s = document.createElement('div'); s.className = 'cl-group'; s.setAttribute('role', 'rowgroup'); s.setAttribute('aria-label', g);
        s.innerHTML = '<div class="k sect" aria-hidden="true"></div><div class="cl-rows" role="presentation"></div>'; s.firstChild.textContent = g; U.groups.set(g, s); }
      place(s.lastChild, rows); return s;
    }));
    for (const g of [...U.groups.keys()]) if (!groups.has(g)) U.groups.delete(g);
    U.ready = true;
    if (focus && document.activeElement !== focus) (focus.isConnected ? focus : near())?.focus({ preventScroll: true });
    tabstop();
    message(off, none, list.length);
    U.live.textContent = off || none ? '' : list.length === D.items.length ? `${list.length} ${list.length === 1 ? 'entry' : 'entries'}` : `${list.length} of ${D.items.length} shown`;
  }
  function message(off, none, n) {
    const what = off ? 'off' : none ? 'none' : n ? '' : 'miss'; if (U.empty.dataset.is === what) return;
    U.empty.dataset.is = what; U.empty.hidden = !what; U.list.hidden = !!what;
    U.empty.innerHTML = {
      off: `<div class="soonic">${H.svg('clip')}</div><h2>History is off</h2><p>Turn it on to find again what you copied here, on your phone or on a linked laptop.</p><button class="btn primary" data-do="on">Turn on</button>`,
      none: `<div class="soonic">${H.svg('clip')}</div><h2>Nothing copied yet</h2><p>Copy text, a link or a picture. It shows up here, together with what your phone and your linked laptops send.</p><p class="cl-small">Passwords from a password manager are left out.</p>`,
      miss: '<h2>Nothing found</h2><p>Try fewer words, or look at everything again.</p><button class="btn" data-do="reset">Show everything</button>',
    }[what] || '';
  }
  function devices() {
    const seen = new Map(); for (const i of D.items) if (!seen.has(i.sid)) seen.set(i.sid, i.type === 'this' ? 'This laptop' : i.src);
    if (dev !== 'all' && !seen.has(dev)) dev = 'all';
    const key = JSON.stringify([...seen]); if (U.dev.dataset.key !== key) {
      U.dev.dataset.key = key; U.dev.replaceChildren(new Option('All devices', 'all'), ...[...seen].map(([id, name]) => new Option(name, id)));
    }
    U.dev.value = dev; U.devbox.hidden = seen.size < 2;
  }

  /* ---------------------------------------------------------------- keyboard: one tab stop, arrows inside */
  const rows = () => [...U.list.querySelectorAll('.cl-row')];
  const item = r => D.items.find(i => i.id === r.dataset.id);
  const near = () => { const all = rows(); return (all[Math.min(U.at, all.length - 1)] || U.root).querySelector('.cl-main') || U.find; };
  function tabstop(el) {
    if (el) { U.stop?.setAttribute('tabindex', -1); U.stop = el; U.at = rows().indexOf(el.closest('.cl-row')); }
    if (!U.stop || !U.stop.isConnected) U.stop = U.list.querySelector('.cl-main');
    U.stop?.setAttribute('tabindex', 0);
  }
  function keys(e) {
    const b = e.target.closest('[data-act]'), r = b && b.closest('.cl-row'); if (!r || e.ctrlKey || e.altKey || e.metaKey) return;
    const all = rows(), k = all.indexOf(r), cells = [...r.querySelectorAll('[data-act]')], c = cells.indexOf(b), same = x => x.querySelector(`[data-act=${b.dataset.act}]`) || x.querySelector('.cl-main');
    const to = { ArrowDown: () => all[k + 1] && same(all[k + 1]), ArrowUp: () => k ? same(all[k - 1]) : U.find, ArrowRight: () => cells[c + 1], ArrowLeft: () => cells[c - 1],
      Home: () => all[0].querySelector('.cl-main'), End: () => all[all.length - 1].querySelector('.cl-main'), PageDown: () => same(all[Math.min(all.length - 1, k + 8)]), PageUp: () => same(all[Math.max(0, k - 8)]) }[e.key];
    if (to) { e.preventDefault(); const el = to(); if (el) { el.focus({ preventScroll: true }); (el.closest('.cl-row') || el).scrollIntoView({ block: 'nearest' }); } }
    else if (e.key === 'Delete') { e.preventDefault(); if (!e.repeat) run('delete', r); }
    else if (e.key === 'p' || e.key === 'P') { e.preventDefault(); if (!e.repeat) run('pin', r); }
  }

  /* ---------------------------------------------------------------- what the buttons do */
  async function run(what, r) {
    const i = item(r); if (!i) return;
    if (what === 'copy') {
      const ok = await H.api('clips_copy', i.id);
      if (!ok) return H.toast('Could not reach the clipboard. Try again', 'warn');
      r.classList.add('done'); clearTimeout(r._t); r._t = setTimeout(() => r.classList.remove('done'), 1400);
      H.toast(i.cut ? `Copied the first ${num(i.n)} characters` : 'Copied. Paste it anywhere', 'ok');
    } else if (what === 'pin') {
      const why = await H.api('clips_pin', i.id, !i.pin); if (why) H.toast(why, 'warn');
    } else if (what === 'delete') {
      const b = r.querySelector('[data-act=delete]');
      if (i.pin && !b.classList.contains('armed')) {         // it was pinned for a reason: a second press
        b.classList.add('armed'); H.toast('This one is pinned. Press delete again to remove it'); setTimeout(() => b.classList.remove('armed'), 4000); return;
      }
      await H.api('clips_delete', i.id);
    } else if (what === 'browse') { if (!await H.api('clips_browse', i.id)) H.toast('Could not open this link', 'warn'); }
    else if (what === 'all') expand(r, i);
    else if (what === 'look') look(i);
    else if (what === 'send') menu(r.querySelector('[data-act=send]'), i);
  }
  async function expand(r, i) {
    const b = r.querySelector('[data-act=all]'), old = r.querySelector('.cl-full'), name = old ? 'Show all' : 'Show less';
    if (!old) {
      const text = open.get(i.id) ?? await H.api('clips_text', i.id); if (text == null || r.querySelector('.cl-full')) return;
      open.set(i.id, text); const c = document.createElement('div'); c.className = 'cl-full'; c.setAttribute('role', 'gridcell');
      const p = document.createElement('pre'); p.tabIndex = 0; p.setAttribute('aria-label', 'The whole text'); p.textContent = text; c.append(p); r.append(c);
    } else { old.remove(); open.delete(i.id); }
    r.classList.toggle('open', !old); b.setAttribute('aria-expanded', !old); b.setAttribute('aria-label', name); b.title = name;
  }
  async function look(i) {
    const url = await H.api('clips_picture', i.id); if (!url) return H.toast('This picture is no longer in the history', 'warn');
    const box = H.Sheet.open(`${H.closeX}<h2>Picture</h2><p class="sub"></p><div class="cl-look"><img alt="The copied picture"></div><div class="acts"><button class="btn primary" autofocus data-copy>Copy</button><button class="btn ghost" data-close>Close</button></div>`, () => nodes.get(i.id)?.querySelector('[data-act=look]').focus());
    box.classList.add('wide'); box.querySelector('.sub').textContent = `From ${i.type === 'this' ? 'this laptop' : i.src} · ${about(i)}`; box.querySelector('img').src = url;
    box.querySelector('[data-copy]').addEventListener('click', () => { const r = nodes.get(i.id); H.Sheet.close(); if (r) run('copy', r); });
  }

  /* ---- Send to */
  async function menu(from, i) {
    shut(); const to = (await H.api('clips_targets') || []).filter(t => i.kind !== 'picture' || t.pictures); if (!U) return;
    const m = document.createElement('div'); m.className = 'cl-menu'; m.setAttribute('role', 'menu'); m.setAttribute('aria-label', 'Send to');
    m.innerHTML = '<div class="k">Send to</div>' + (to.length ? to.map((t, n) => `<button role="menuitem" tabindex="-1" data-n="${n}"><span class="fi">${icon(t.type === 'phone' ? 'phone' : 'laptop')}</span><span>${H.esc(t.name)}</span></button>`).join('')
      : `<p tabindex="-1" role="menuitem" aria-disabled="true">${i.kind === 'picture' ? 'Pictures go to linked laptops, and none is connected right now.' : 'No phone or laptop is connected right now.'}</p>`);
    U.root.append(m); U.menu = { m, from };
    const b = from.getBoundingClientRect(), w = m.offsetWidth, h = m.offsetHeight;
    m.style.left = Math.max(12, Math.min(innerWidth - w - 12, b.right - w)) + 'px';
    m.style.top = (b.bottom + h + 14 > innerHeight ? Math.max(104, b.top - h - 6) : b.bottom + 6) + 'px';
    from.setAttribute('aria-expanded', true); m.classList.add('on');
    const all = [...m.querySelectorAll('[role=menuitem]')]; all[0].focus();
    m.addEventListener('keydown', e => {
      const n = all.indexOf(document.activeElement), k = { ArrowDown: n + 1, ArrowUp: n - 1 + all.length, Home: 0, End: all.length - 1 }[e.key];
      if (k != null) { e.preventDefault(); all[k % all.length].focus(); }
      else if (e.key === 'Escape' || e.key === 'Tab') { e.preventDefault(); e.stopPropagation(); shut(true); }
    });
    m.addEventListener('click', async e => {
      const x = e.target.closest('[data-n]'); if (!x) return; shut(true);
      const a = await H.api('clips_send', i.id, to[+x.dataset.n].id); if (a) H.toast(a.text, a.ok ? 'ok' : 'warn');
    });
  }
  function shut(back) {
    const x = U && U.menu; if (!x) return; U.menu = null; x.m.remove(); x.from.setAttribute('aria-expanded', false); if (back && x.from.isConnected) x.from.focus({ preventScroll: true });
  }

  /* ---- Clear and Options */
  function clear() {
    const pins = D.items.filter(i => i.pin).length;
    const box = H.Sheet.open(`${H.closeX}<h2>Clear the history?</h2><p class="sub">${pins === D.items.length ? 'Only pinned entries are left.' : 'This cannot be undone. What is on your clipboard now stays there.'}</p>
      ${pins ? `<div class="perms">${H.switchHtml('pins', `Also delete ${pins === 1 ? 'the pinned entry' : `the ${pins} pinned entries`}`, 'Off: they stay in the history', false)}</div>` : ''}
      <div class="acts"><button class="btn ghost" data-close autofocus>Cancel</button><button class="btn danger armed" data-yes>Clear</button></div>`, () => U && U.clear.focus());
    box.querySelector('[data-yes]').addEventListener('click', async () => {
      const all = !!box.querySelector('[data-perm=pins]')?.checked; H.Sheet.close(); await H.api('clips_clear', all); H.toast('History cleared', 'ok');
    });
  }
  function options() {
    const box = H.Sheet.open(`${H.closeX}<h2>Clipboard history</h2><p class="sub">Up to 200 entries, on this laptop only.</p>
      <div class="perms">${H.switchHtml('on', 'Keep a history', 'Off: everything in it is deleted, also what is pinned', D.on)}${H.switchHtml('keep', 'Keep after a restart', 'Saved on this laptop, encrypted for your Windows account. Pinned entries are always saved this way', D.keep)}</div>
      <p class="note">Your phone can look at this list while it is connected. Passwords from a password manager and SyncPad's own codes are never kept.</p>
      <div class="acts"><button class="btn" data-close autofocus>Done</button></div>`, () => U && (U.opts.hidden ? U.empty.querySelector('.btn') : U.opts)?.focus());
    const on = box.querySelector('[data-perm=on]'), keep = box.querySelector('[data-perm=keep]');
    keep.addEventListener('change', () => set('keep', keep.checked));
    on.addEventListener('change', () => {
      if (on.checked || !D.items.length) return set('on', on.checked).then(() => H.Sheet.close());
      const b = H.Sheet.step(`${H.closeX}<h2>Turn off and delete?</h2><p class="sub"></p><div class="acts"><button class="btn ghost" data-close autofocus>Keep the history</button><button class="btn danger armed" data-yes>Turn off</button></div>`);
      b.querySelector('.sub').textContent = `${D.items.length === 1 ? 'The one entry in it' : `All ${D.items.length} entries`} will be deleted${D.items.some(i => i.pin) && D.items.length > 1 ? ', also what is pinned' : ''}. This cannot be undone.`;
      b.querySelector('[data-close]:not(.x)').focus();
      b.querySelector('[data-yes]').addEventListener('click', () => set('on', false).then(() => H.Sheet.close()));
    });
  }
  async function set(key, on) { const d = await H.api('clips_set', key, on); if (d) state(d); }

  /* ---------------------------------------------------------------- the page */
  function mount(el, helpers) {
    H = helpers; nodes.clear(); open.clear(); hits = null; q = ''; kind = dev = 'all';
    const g = s => el.querySelector(s);
    U = { root: el, list: g('#cl-list'), find: g('#cl-find'), sub: g('#cl-sub'), clear: g('#cl-clear'), opts: g('#cl-opts'), dev: g('#cl-dev'), devbox: g('.cl-dev'), empty: g('#cl-empty'), fault: g('#cl-fault'), live: g('#cl-live'),
      groups: new Map(), stop: null, at: 0, menu: null, ready: false, end: new AbortController() };
    U.find.value = ''; U.list.replaceChildren(); delete U.empty.dataset.is; delete U.dev.dataset.key;
    U.eye = new IntersectionObserver(es => es.forEach(async e => {
      if (!e.isIntersecting || !U) return; U.eye.unobserve(e.target); const id = e.target.dataset.id, url = await H.api('clips_thumb', id);
      if (url && nodes.get(id) === e.target) { thumbs.set(id, url); picture(e.target, url); }
    }), { root: el, rootMargin: '300px' });
    const on = (t, what, fn, o) => t.addEventListener(what, fn, { signal: U.end.signal, ...o });
    if (!el._seg) { el._seg = v => {}; const s = g('#cl-kind'); el._seg = H.seg(s, 'all', v => { kind = v; paint(); }); }
    el._seg('all');
    on(U.find, 'input', () => { q = U.find.value; ask(); paint(); el.scrollTop = 0; });
    on(U.find, 'keydown', e => {
      if (e.key === 'Escape' && U.find.value) { e.stopPropagation(); reset(); }
      else if (e.key === 'ArrowDown') { const f = U.list.querySelector('.cl-main'); if (f) { e.preventDefault(); f.focus(); } }
      else if (e.key === 'Enter' && !e.isComposing) { const f = q.trim() && rows()[0]; if (f) { e.preventDefault(); if (!e.repeat) run('copy', f); } }
    });
    on(U.dev, 'change', () => { dev = U.dev.value; paint(); el.scrollTop = 0; });
    on(U.list, 'click', e => { const b = e.target.closest('[data-act]'); if (b) run(b.dataset.act, b.closest('.cl-row')); });
    on(U.list, 'keydown', keys);
    on(U.list, 'focusin', e => { const b = e.target.closest('[data-act]'); if (b) tabstop(b); });
    on(U.clear, 'click', clear); on(U.opts, 'click', options);
    on(U.empty, 'click', e => { const b = e.target.closest('[data-do]'); if (b) b.dataset.do === 'on' ? set('on', true).then(() => U && U.find.focus()) : reset(); });
    on(document, 'pointerdown', e => { if (U.menu && !U.menu.m.contains(e.target) && !U.menu.from.contains(e.target)) shut(); });
    on(el, 'scroll', () => shut(), { passive: true }); on(window, 'resize', () => shut());
    on(document, 'keydown', e => { if (e.ctrlKey && !e.shiftKey && !e.altKey && e.key.toLowerCase() === 'f' && !H.Sheet.isOpen) { e.preventDefault(); search(); } });
    U.tick = setInterval(paint, 30000);                      // "5 min ago" moves on
    if (D) paint();
    H.api('clips_open', true).then(d => { if (d) state(d); else if (U && !D) state({ on: true, keep: false, items: [] }); });
  }
  function reset() { q = ''; kind = dev = 'all'; U.find.value = ''; U.root._seg('all'); ask(); paint(); U.find.focus(); }
  function unmount() {
    if (!U) return;
    shut(); clearInterval(U.tick); clearTimeout(U.wait); U.eye.disconnect(); U.end.abort(); U.list.replaceChildren(); U = null; D = null;
    nodes.clear(); open.clear(); thumbs.clear(); H.api('clips_open', false);
  }
  function state(d) { if (!d || !Array.isArray(d.items)) return; D = d; if (U) { if (q.trim()) ask(); paint(); } }
  function search() { if (U && !U.root.classList.contains('bare')) { U.find.focus(); U.find.select(); } }
  return { mount, unmount, state, search };
})();
