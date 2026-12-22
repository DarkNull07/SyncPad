/* SyncPad window · Direction C. Talks to Python through window.pywebview.api (webapp.Api);
   Python pushes batched events into SP.recv([{k, d}]). */
'use strict';
const $ = (s, r = document) => r.querySelector(s), $$ = (s, r = document) => [...r.querySelectorAll(s)];
const RMq = matchMedia('(prefers-reduced-motion: reduce)');
const EASE = 'cubic-bezier(.23,1,.32,1)';
const esc = s => String(s ?? '').replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
const api = (name, ...a) => { const p = window.pywebview && window.pywebview.api; return p && p[name] ? p[name](...a) : Promise.resolve(null); };

/* ---------- icons (stroke, 24 grid) */
const I = {
  home: '<circle cx="12" cy="12" r="3"/><circle cx="12" cy="12" r="9"/>',
  phone: '<rect x="7" y="2.5" width="10" height="19" rx="2.5"/><path d="M11 18.5h2"/>',
  laptop: '<rect x="4" y="5" width="16" height="11" rx="1.5"/><path d="M2 19h20"/>',
  files: '<path d="M7 4v14m0 0-3-3m3 3 3-3M17 20V6m0 0-3 3m3-3 3 3"/>',
  screen: '<rect x="3" y="4" width="18" height="13" rx="2"/><path d="M9 21h6M12 17v4"/>',
  clip: '<rect x="8" y="3" width="8" height="4" rx="1"/><path d="M16 5h2a1 1 0 0 1 1 1v14a1 1 0 0 1-1 1H6a1 1 0 0 1-1-1V6a1 1 0 0 1 1-1h2"/><path d="M9 12h6M9 16h4"/>',
  remote: '<rect x="3" y="3" width="13" height="10" rx="1.5"/><rect x="8" y="11" width="13" height="10" rx="1.5"/>',
  control: '<path d="M12 3v18M3 12h18"/><path d="m9 6 3-3 3 3M9 18l3 3 3-3M6 9l-3 3 3 3M18 9l3 3-3 3"/>',
  p2p: '<path d="M7 7h12l-3-3M17 17H5l3 3"/>',
  settings: '<circle cx="12" cy="12" r="3"/><path d="M19.4 15a1.7 1.7 0 0 0 .3 1.8l.1.1a2 2 0 1 1-2.8 2.8l-.1-.1a1.7 1.7 0 0 0-1.8-.3 1.7 1.7 0 0 0-1 1.5V21a2 2 0 1 1-4 0v-.1a1.7 1.7 0 0 0-1.1-1.5 1.7 1.7 0 0 0-1.8.3l-.1.1a2 2 0 1 1-2.8-2.8l.1-.1a1.7 1.7 0 0 0 .3-1.8 1.7 1.7 0 0 0-1.5-1H3a2 2 0 1 1 0-4h.1a1.7 1.7 0 0 0 1.5-1.1 1.7 1.7 0 0 0-.3-1.8l-.1-.1a2 2 0 1 1 2.8-2.8l.1.1a1.7 1.7 0 0 0 1.8.3H9a1.7 1.7 0 0 0 1-1.5V3a2 2 0 1 1 4 0v.1a1.7 1.7 0 0 0 1 1.5 1.7 1.7 0 0 0 1.8-.3l.1-.1a2 2 0 1 1 2.8 2.8l-.1.1a1.7 1.7 0 0 0-.3 1.8V9a1.7 1.7 0 0 0 1.5 1H21a2 2 0 1 1 0 4h-.1a1.7 1.7 0 0 0-1.5 1z"/>',
  plus: '<path d="M12 5v14M5 12h14"/>', check: '<path d="m5 12.5 4.5 4.5L19 7.5"/>', x: '<path d="M6 6l12 12M18 6 6 18"/>',
  folder: '<path d="M3 7a2 2 0 0 1 2-2h4l2 2h8a2 2 0 0 1 2 2v8a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2z"/>', file: '<path d="M14 3H7a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h10a2 2 0 0 0 2-2V8z"/><path d="M14 3v5h5"/>',
  up: '<path d="M12 19V5m0 0-6 6m6-6 6 6"/>', down: '<path d="M12 5v14m0 0-6-6m6 6 6-6"/>', link: '<path d="M10 14a5 5 0 0 0 7 0l3-3a5 5 0 0 0-7-7l-1 1"/><path d="M14 10a5 5 0 0 0-7 0l-3 3a5 5 0 0 0 7 7l1-1"/>',
  usb: '<path d="M12 3v14M9 6l3-3 3 3M7 11v2l5 3 5-3v-2"/><circle cx="12" cy="19" r="2"/>', sun: '<circle cx="12" cy="12" r="4"/><path d="M12 2v2M12 20v2M2 12h2M20 12h2"/>',
  speed: '<path d="M12 14l4-4"/><path d="M3.5 18a9 9 0 1 1 17 0"/>', refresh: '<path d="M21 12a9 9 0 1 1-3-6.7L21 8"/><path d="M21 3v5h-5"/>',
  img: '<rect x="3" y="4" width="18" height="16" rx="2"/><circle cx="9" cy="10" r="2"/><path d="m21 17-5-5-9 8"/>', video: '<rect x="3" y="6" width="13" height="12" rx="2"/><path d="m16 10 5-3v10l-5-3"/>',
  audio: '<path d="M9 18V5l11-2v13"/><circle cx="6" cy="18" r="3"/><circle cx="17" cy="16" r="3"/>', zip: '<path d="M14 3H7a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h10a2 2 0 0 0 2-2V8z"/><path d="M11 6h1M11 9h1M11 12h1M11 15h2v3h-2z"/>',
};
const svg = (n, cls = '') => `<svg class="${cls}" viewBox="0 0 24 24">${I[n] || ''}</svg>`;

/* ---------- one source of truth for navigation. Add a section: one entry + (optionally) a <template id="p-ID">. */
const SECTIONS = [
  { id: 'home', label: 'Overview', icon: 'home', group: 'Connect', place: 'bar' },
  { id: 'phones', label: 'Phones', icon: 'phone', group: 'Connect', place: 'bar' },
  { id: 'laptops', label: 'Laptops', icon: 'laptop', group: 'Connect', place: 'bar', isNew: true },
  { id: 'files', label: 'Files', icon: 'files', group: 'Transfer', place: 'bar' },
  { id: 'screen', label: 'Phone screen', icon: 'screen', group: 'Control', place: 'bar', isNew: true },
  { id: 'clip', label: 'Clipboard history', icon: 'clip', group: 'Transfer', place: 'more', soon: true, desc: 'Everything you copied on any device, searchable, with pin and send-to.' },
  { id: 'remote', label: 'Remote window', icon: 'remote', group: 'Control', place: 'more', isNew: true },
  { id: 'p2p', label: 'Phone to phone', icon: 'p2p', group: 'Transfer', place: 'more', soon: true, desc: 'Move files and clipboard between two paired phones.' },
  { id: 'settings', label: 'Settings', icon: 'settings', group: 'App', place: 'right' },
];
const ORDER = SECTIONS.map(s => s.id);

/* ---------- springs: damping ratio + response (s), semi-implicit, interruptible */
class Spring {
  constructor(v, d = 1, r = .35, cb = () => {}) { this.v = v; this.t = v; this.vel = 0; this.d = d; this.r = r; this.cb = cb; this.raf = 0; }
  to(t, o = {}) {
    this.t = t; if (o.velocity != null) this.vel = o.velocity;
    if (RMq.matches || document.hidden) { this.set(t); return; }
    if (this.raf) return;
    let last = performance.now();
    const step = n => {
      const k = (2 * Math.PI / this.r) ** 2, c = 4 * Math.PI * this.d / this.r;
      const dt = Math.min(.032, (n - last) / 1000); last = n;
      this.vel += (-k * (this.v - this.t) - c * this.vel) * dt; this.v += this.vel * dt; this.cb(this.v);
      if (Math.abs(this.vel) < .05 && Math.abs(this.v - this.t) < .05) { this.v = this.t; this.vel = 0; this.cb(this.v); this.raf = 0; }
      else this.raf = requestAnimationFrame(step);
    };
    this.raf = requestAnimationFrame(step);
  }
  set(v) { if (this.raf) cancelAnimationFrame(this.raf); this.raf = 0; this.v = this.t = v; this.vel = 0; this.cb(v); }
}

/* ---------- state */
const S = { version: '', settings: {}, status: {}, devices: [], transfers: [], update: {}, speed: {}, link: { peers: [], arrangement: [], options: {} }, qr: '', phone: null, picked: new Set(), found: new Map(), maximized: false };
let cur = 'home';

/* ================================================================ theme */
const Theme = {
  pref: window.__themePref || 'system',
  mq: matchMedia('(prefers-color-scheme: dark)'),
  resolve(p) { return p === 'system' ? (this.mq.matches ? 'dark' : 'light') : p; },
  paint() {
    const seg = $('#themeseg'); if (!seg) return;
    const order = ['light', 'dark', 'system']; seg.style.setProperty('--i', order.indexOf(this.pref));
    $$('button', seg).forEach(b => b.setAttribute('aria-checked', b.dataset.v === this.pref));
  },
  /* origin: {x, y} of the control clicked; null = from the top-right corner (followed Windows) */
  apply(t, origin) {
    const root = document.documentElement;
    if (root.dataset.theme === t) { this.paint(); return; }
    const swap = () => { root.dataset.theme = t; this.paint(); api('theme_applied', t === 'dark'); };
    if (RMq.matches) { swap(); return; }
    if (!document.startViewTransition) {
      root.classList.add('theming'); swap(); clearTimeout(this._t); this._t = setTimeout(() => root.classList.remove('theming'), 450); return;
    }
    const W = innerWidth, H = innerHeight, x = origin ? origin.x : W, y = origin ? origin.y : 0;
    const r = Math.hypot(Math.max(x, W - x), Math.max(y, H - y));
    const vt = document.startViewTransition(swap);
    vt.ready.then(() => {
      this.anim = root.animate({ clipPath: [`circle(0px at ${x}px ${y}px)`, `circle(${r}px at ${x}px ${y}px)`] },
        { duration: origin ? 600 : 700, easing: EASE, pseudoElement: '::view-transition-new(root)' });
    }).catch(() => {});
  },
  set(p, origin) { this.pref = p; try { localStorage.setItem('syncpad-theme', p); } catch (e) {} api('set_theme', p); this.apply(this.resolve(p), origin); this.paint(); },
  init() {
    this.mq.addEventListener('change', () => { if (this.pref === 'system') this.apply(this.resolve('system'), null); });
    $('#thm').addEventListener('click', e => { const r = e.currentTarget.getBoundingClientRect();
      this.set(document.documentElement.dataset.theme === 'dark' ? 'light' : 'dark', { x: r.left + r.width / 2, y: r.top + r.height / 2 }); });
  },
};
const centerOf = el => { const r = el.getBoundingClientRect(); return { x: r.left + r.width / 2, y: r.top + r.height / 2 }; };

/* ================================================================ segmented controls */
function seg(el, value, onPick) {
  const vals = $$('button', el).map(b => b.dataset.v);
  const paint = v => { el.style.setProperty('--i', Math.max(0, vals.indexOf(v))); $$('button', el).forEach(b => b.setAttribute('aria-checked', b.dataset.v === v)); };
  paint(value);
  el.addEventListener('click', e => { const b = e.target.closest('button[data-v]'); if (b) { paint(b.dataset.v); onPick(b.dataset.v, b); } });
  el.addEventListener('keydown', e => {
    if (e.key !== 'ArrowRight' && e.key !== 'ArrowLeft') return; e.preventDefault();
    const i = $$('button', el).findIndex(b => b.getAttribute('aria-checked') === 'true');
    const n = (i + (e.key === 'ArrowRight' ? 1 : vals.length - 1)) % vals.length; const b = $$('button', el)[n]; b.focus(); b.click();
  });
  return paint;
}

/* ================================================================ navigation */
const ind = $('.ind');
const ix = new Spring(0, 1, .32, v => ind.style.setProperty('--x', v + 'px')), iw = new Spring(0, 1, .32, v => ind.style.setProperty('--w', v + 'px'));
const iy = new Spring(0, 1, .32, v => ind.style.setProperty('--y', v + 'px')), ih = new Spring(0, 1, .32, v => ind.style.setProperty('--h', v + 'px'));

function buildNav() {
  const bar = $('#navmain'), right = $('#navright'), menu = $('#moremenu'), stage = $('#stage');
  for (const s of SECTIONS) {
    const b = document.createElement('button');
    b.className = 'nitem'; b.dataset.page = s.id; b.title = s.label;
    b.innerHTML = `<span class="lab">${esc(s.label)}</span>${s.isNew ? '<span class="newdot" title="New"></span>' : ''}`;
    b.addEventListener('click', () => go(s.id));
    if (s.place === 'bar') bar.append(b); else if (s.place === 'right') right.append(b);
    // pages
    const sec = document.createElement('section'); sec.className = 'page'; sec.dataset.page = s.id; sec.setAttribute('aria-label', s.label);
    const tpl = document.getElementById('p-' + s.id);
    if (tpl) sec.append(tpl.content.cloneNode(true));
    else sec.innerHTML = `<div class="soon"><div class="soonic">${svg(s.icon)}</div><h2>${esc(s.label)}</h2><p>${esc(s.desc || '')}</p><span class="chip"><i></i>Planned · ${esc(s.group)}</span></div>`;
    stage.append(sec);
  }
  const extras = SECTIONS.filter(s => s.place === 'more');
  menu.innerHTML = extras.map((s, i) => `<button class="mcard" role="menuitem" data-goto="${s.id}" style="--i:${i}"><span class="mi">${svg(s.icon)}</span><span>${esc(s.label)}<small>${esc(s.group)}${s.soon ? ' · soon' : s.isNew ? ' · new' : ''}</small></span></button>`).join('')
    + '<div class="morefoot">Press <kbd>Ctrl</kbd> <kbd>K</kbd> to jump anywhere</div>';
  menu.addEventListener('click', e => { const b = e.target.closest('[data-goto]'); if (b) { more(false); go(b.dataset.goto); } });
  $('#morebtn').addEventListener('click', e => { e.stopPropagation(); more(); });
  document.addEventListener('click', e => { if (!e.target.closest('#more')) more(false); });
}
function more(on) {
  const m = $('#more'); on = on ?? !m.classList.contains('open');
  m.classList.toggle('open', on); $('#morebtn').setAttribute('aria-expanded', on);
}
function placeIndicator(first) {
  const sec = SECTIONS.find(s => s.id === cur);
  const b = sec.place === 'more' ? $('#morebtn') : $(`.nitem[data-page="${cur}"]`);
  if (!b) return;
  const r = b.getBoundingClientRect(), p = $('#nav').getBoundingClientRect(), f = first ? 'set' : 'to';
  ix[f](r.left - p.left); iw[f](r.width); iy[f](r.top - p.top); ih[f](r.height);
}
function go(id, first) {
  if (!ORDER.includes(id)) return;
  const dir = ORDER.indexOf(id) >= ORDER.indexOf(cur) ? 1 : -1;
  const prev = cur; cur = id;
  const sec = SECTIONS.find(s => s.id === id);
  $$('.nitem[data-page]').forEach(b => b.classList.toggle('active', b.dataset.page === id));
  $('#morebtn').classList.toggle('active', sec.place === 'more');
  $$('.mcard').forEach(b => b.classList.toggle('active', b.dataset.goto === id));
  $$('.page').forEach(p => { const on = p.dataset.page === id; p.style.setProperty('--dir', dir); p.classList.toggle('show', on); p.setAttribute('aria-hidden', !on); });
  const cr = $('#crumb'); cr.textContent = id === 'home' ? '' : sec.label; cr.classList.toggle('on', id !== 'home');
  placeIndicator(first);
  if (id === 'laptops') requestAnimationFrame(() => Arr.fit(prev !== 'laptops'));
  if (id === 'files' && !S.phone) api('phone_list', '');
  if (id === 'screen' && prev !== 'screen') MirrorPage.mount($('.page[data-page="screen"]'), { api, toast, svg, esc });
  if (id !== 'screen' && prev === 'screen') MirrorPage.unmount();
  if (id === 'screen') R.watching();
}

/* ================================================================ palette (Ctrl K) */
const Pal = {
  open: false, sel: 0, items: [],
  entries() {
    const e = [];
    for (const s of SECTIONS) e.push({ g: 'Go to', label: s.label, icon: s.icon, hint: s.soon ? 'Soon' : s.group, run: () => go(s.id) });
    const A = (label, icon, run, hint = 'Action') => e.push({ g: 'Actions', label, icon, hint, run });
    A('Send files to the phone', 'up', () => api('choose_files'));
    A('Pair a phone over USB', 'usb', () => api('pair_usb'));
    A('Copy pairing link', 'link', () => api('copy_link'));
    A('Add a laptop', 'laptop', () => { go('laptops'); Pair.open(); });
    A('Open received files', 'folder', () => api('open_folder'));
    A('Test internet speed', 'speed', () => { go('settings'); api('speed_test'); });
    A('Check for updates', 'refresh', () => api('version_click'));
    A('Switch to dark theme', 'sun', () => Theme.set('dark', null), 'Theme'); A('Switch to light theme', 'sun', () => Theme.set('light', null), 'Theme'); A('Follow Windows theme', 'sun', () => Theme.set('system', null), 'Theme');
    if (S.link.peers.some(p => p.status === 'control')) A('Return control to this laptop', 'laptop', () => api('link_release'));
    for (const p of S.link.peers) A(`Open remote window · ${p.name}`, 'remote', () => api('link_open_window', p.id), 'Remote');
    for (const p of S.link.peers) e.push({ g: 'Laptops', label: p.name, icon: 'laptop', hint: STATUS[p.status] || p.status, run: () => { go('laptops'); Peer.open(p.id); } });
    for (const d of S.devices) e.push({ g: 'Phones', label: d.name, icon: 'phone', hint: d.live ? 'Connected' : 'Paired', run: () => go('phones') });
    return e;
  },
  show(on) {
    this.open = on; $('#palette').classList.toggle('open', on); scrim(on, () => this.show(false));
    if (on) { more(false); $('#palin').value = ''; this.fill(''); setTimeout(() => $('#palin').focus(), 20); }
  },
  fill(q) {
    q = q.trim().toLowerCase();
    const score = s => { s = s.toLowerCase(); if (!q) return 1; if (s.startsWith(q)) return 3; if (s.split(/\s+/).some(w => w.startsWith(q))) return 2; return s.includes(q) ? 1 : 0; };
    this.items = this.entries().map(e => ({ ...e, s: score(e.label) })).filter(e => e.s).sort((a, b) => q ? b.s - a.s : 0);
    this.sel = 0; const pl = $('#pallist');
    if (!this.items.length) { pl.innerHTML = `<div class="palempty">Nothing matches “${esc(q)}”</div>`; return; }
    let g = '', html = '';
    this.items.forEach((e, i) => { if (!q && e.g !== g) { g = e.g; html += `<div class="pg">${esc(g)}</div>`; }
      html += `<button class="pi${i ? '' : ' sel'}" role="option" data-i="${i}"><span class="pic">${svg(e.icon)}</span>${esc(e.label)}<small>${esc(e.hint)}</small></button>`; });
    pl.innerHTML = html;
  },
  move(d) { if (!this.items.length) return; this.sel = (this.sel + d + this.items.length) % this.items.length;
    $$('.pi', $('#pallist')).forEach((b, i) => b.classList.toggle('sel', i === this.sel)); $(`.pi[data-i="${this.sel}"]`).scrollIntoView({ block: 'nearest' }); },
  run(i) { const e = this.items[i ?? this.sel]; if (e) { this.show(false); e.run(); } },
  init() {
    $('#palin').addEventListener('input', e => this.fill(e.target.value));
    $('#palin').addEventListener('keydown', e => {
      if (e.key === 'ArrowDown') { e.preventDefault(); this.move(1); } else if (e.key === 'ArrowUp') { e.preventDefault(); this.move(-1); }
      else if (e.key === 'Enter') { e.preventDefault(); this.run(); }
    });
    $('#pallist').addEventListener('click', e => { const b = e.target.closest('.pi'); if (b) this.run(+b.dataset.i); });
    $('#pallist').addEventListener('mousemove', e => { const b = e.target.closest('.pi'); if (b && +b.dataset.i !== this.sel) { this.sel = +b.dataset.i; this.move(0); } });
    $('#palette').addEventListener('click', e => { if (e.target.id === 'palette') this.show(false); });
    $$('[data-palette]').forEach(b => b.addEventListener('click', () => this.show(true)));
  },
};
let scrimClose = null;
function scrim(on, close) { $('#scrim').classList.toggle('on', on); scrimClose = on ? close : null; }
$('#scrim').addEventListener('click', () => scrimClose && scrimClose());

/* ================================================================ sheets (pairing, permission, peer, update) */
const Sheet = {
  onClose: null, next: [],
  /* a question that may wait its turn behind an open sheet */
  later(fn) { if (this.isOpen) this.next.push(fn); else fn(); },
  open(html, onClose) { const b = $('#sheetbox'); b.innerHTML = html; this.onClose = onClose || null; $('#sheet').classList.add('open'); scrim(true, () => this.close()); setTimeout(() => { const f = $('[autofocus]', b) || $('.btn', b); f && f.focus(); }, 60); return b; },
  step(html) { const b = $('#sheetbox'); b.innerHTML = `<div class="step">${html}</div>`; return b; },
  close(silent) { if (!$('#sheet').classList.contains('open')) return; $('#sheet').classList.remove('open'); scrim(false); const f = this.onClose; this.onClose = null; if (f && !silent) f();
    const n = this.next.shift(); if (n) setTimeout(() => this.later(n), 280); },
  get isOpen() { return $('#sheet').classList.contains('open'); },
};
const closeX = '<button class="ibtn x" data-close aria-label="Close">' + svg('x') + '</button>';
$('#sheetbox').addEventListener('click', e => { if (e.target.closest('[data-close]')) Sheet.close(); });
const codeHtml = c => { c = String(c || '').padStart(6, '0'); return `<div class="code" aria-label="Code ${c.split('').join(' ')}">${[...c.slice(0, 3)].map((d, i) => `<span style="--i:${i}">${d}</span>`).join('')} ${[...c.slice(3)].map((d, i) => `<span style="--i:${i + 3}">${d}</span>`).join('')}</div>`; };
const switchHtml = (key, label, help, on) => `<label class="ctl sw"><div><b>${esc(label)}</b>${help ? `<small>${esc(help)}</small>` : ''}</div><input type="checkbox" data-perm="${key}" ${on ? 'checked' : ''}><span class="track"><span class="knob"></span></span></label>`;

/* pairing on this laptop (A) */
const Pair = {
  peer: null,
  open() {
    this.peer = null; this.mode = null; S.found.clear();
    Sheet.open(`${closeX}<div class="step"><h2>Add a laptop</h2><p class="sub">Open SyncPad on the other laptop. Laptops on this network show up here.</p>
      <div class="scan"><span class="radar"></span><span id="scanline">Looking for laptops…</span></div><div class="found short" id="found"></div>
      <div class="far"><b>On another network?</b><small>One laptop shows a code, the other types it.</small>
        <div class="acts"><button class="btn" data-type>Type a code</button><button class="btn" data-show>Show a code</button></div></div></div>`, () => this.cancel());
    $('#sheetbox [data-type]').addEventListener('click', () => this.type()); $('#sheetbox [data-show]').addEventListener('click', () => this.show());
    api('link_discover');
    clearTimeout(this._slow); this._slow = setTimeout(() => { const l = $('#scanline'); if (l && !S.found.size) l.textContent = 'Still looking. Is SyncPad open on the other laptop?'; }, 9000);
  },
  found(p) {
    S.found.set(p.id, p); const box = $('#found'); if (!box) return;
    let row = box.querySelector(`[data-peer="${CSS.escape(p.id)}"]`);
    const html = `<span class="fi">${svg('laptop')}</span><div><b>${esc(p.name)}</b><small>${esc(p.host || '')}${p.monitors?.length ? ' · ' + esc(p.monitors[0].label) : ''}</small></div><span class="btn sm primary">Pair</span>`;
    if (row) { row.innerHTML = html; return; }
    row = document.createElement('button'); row.className = 'li enter'; row.dataset.peer = p.id; row.innerHTML = html;
    row.addEventListener('click', () => this.start(p)); box.append(row);
    const l = $('#scanline'); if (l) l.textContent = `${S.found.size} found · still looking`;
  },
  /* ---- a code instead of the list: works from any network */
  farNote: () => S.settings.remote === false ? '<p class="note" id="farnote">Connect from anywhere is off, so this only finds laptops on this network. <button class="lnk" data-far>Turn it on</button></p>' : '',
  farBind() { $('#sheetbox [data-far]')?.addEventListener('click', async e => { e.target.disabled = true; await api('set_setting', 'remote', true); S.settings.remote = true; this.mode === 'show' ? this.show() : $('#farnote')?.remove(); }); },
  show() {
    api('link_stop_discover'); clearTimeout(this._slow); this.mode = 'show'; clearInterval(this._tick);
    const perms = this.perms || { control: false, clipboard: true, files: 'ask' };
    const b = Sheet.step(`${closeX}<h2>Type this on the other laptop</h2><p class="sub">There: Laptops, Add laptop, Type a code. It can be on any network.</p>
      <div id="farcode"><div class="code long pending">${'<span>·</span>'.repeat(5)} ${'<span>·</span>'.repeat(5)}</div></div>
      <div class="scan" id="farline"><span class="spin"></span>Getting a code…</div>
      <div class="perms"><p class="note">The other laptop</p>${switchHtml('control', 'Can control this laptop', 'Its mouse and keyboard work here', perms.control)}${switchHtml('clipboard', 'Share clipboard', '', perms.clipboard)}${switchHtml('files', 'Ask before receiving files', '', perms.files === 'ask')}</div>
      ${this.farNote()}<div class="acts"><button class="btn ghost" data-back>Back</button><button class="btn" data-copy disabled>Copy code</button></div>`);
    const val = k => b.querySelector(`[data-perm="${k}"]`).checked;
    const read = () => (this.perms = { control: val('control'), clipboard: val('clipboard'), files: val('files') ? 'ask' : 'yes' });
    $$('.perms input', b).forEach(i => i.addEventListener('change', () => api('link_code_perms', read())));
    b.querySelector('[data-back]').addEventListener('click', () => { this.cancel(); this.open(); });
    b.querySelector('[data-copy]').addEventListener('click', async () => { if (await api('link_copy_code', this.far)) toast('Code copied', 'ok'); });
    this.farBind(); this.far = null; api('link_show_code', read());
  },
  farCode(d) {
    const box = $('#farcode'); if (!box || this.mode !== 'show') return;
    this.far = d.code; let i = 0;
    box.innerHTML = `<div class="code long" aria-label="Code ${esc([...d.code].join(' '))}">${[...d.code].map(c => c === '-' ? ' ' : `<span style="--i:${i++}">${esc(c)}</span>`).join('')}</div>`;
    $('#sheetbox [data-copy]').disabled = false;
    const end = Date.now() + d.seconds * 1000, line = $('#farline');
    const paint = () => { const s = Math.max(0, Math.round((end - Date.now()) / 1000)); if (!line.isConnected) return clearInterval(this._tick);
      line.textContent = `${d.anywhere ? 'Works from any network' : 'Works on this network only'} · ${Math.floor(s / 60)}:${String(s % 60).padStart(2, '0')} left`; };
    clearInterval(this._tick); paint(); this._tick = setInterval(paint, 1000);
  },
  farGone(why) {
    const box = $('#farcode'); if (!box || this.mode !== 'show' || why === 'used') return;
    clearInterval(this._tick); $('#sheetbox [data-copy]').disabled = true; $('.code', box)?.classList.add('spent');
    $('#farline').innerHTML = `${why === 'tries' ? 'Too many wrong tries.' : why === 'lost' ? 'The connection dropped before both laptops had paired.' : 'This code ran out.'} <button class="lnk" data-new>Show a new code</button>`;
    $('#farline [data-new]').addEventListener('click', () => this.show());
  },
  type() {
    api('link_stop_discover'); clearTimeout(this._slow); this.mode = 'type';
    const b = Sheet.step(`${closeX}<h2>Type the code</h2><p class="sub">On the other laptop: Laptops, Add laptop, Show a code.</p>
      <input class="codein" id="codein" maxlength="14" placeholder="XXXXX-XXXXX" autocomplete="off" autocapitalize="characters" spellcheck="false" aria-label="Pairing code">
      <div class="scan" id="typeline" role="status"></div>${this.farNote()}
      <div class="acts"><button class="btn ghost" data-back>Back</button><button class="btn primary" data-go disabled>Pair</button></div>`);
    const f = $('#codein'), go = b.querySelector('[data-go]'), clean = () => f.value.toUpperCase().replace(/[^A-Z0-9]/g, '').slice(0, 10);
    f.addEventListener('input', () => { const end = f.selectionStart === f.value.length, c = clean(); if (end) f.value = c.length > 5 ? c.slice(0, 5) + '-' + c.slice(5) : c; go.disabled = c.length !== 10 || this.busy; });
    const send = () => { if (clean().length !== 10 || this.busy) return; this.busy = true; f.disabled = go.disabled = true; $('#typeline').className = 'scan'; $('#typeline').innerHTML = '<span class="spin"></span>Looking for that laptop…'; api('link_type_code', clean()); };
    f.addEventListener('keydown', e => { if (e.key === 'Enter') { e.preventDefault(); send(); } }); go.addEventListener('click', send);
    b.querySelector('[data-back]').addEventListener('click', () => { this.cancel(); this.open(); });
    this.busy = false; this.farBind(); setTimeout(() => f.focus(), 80);
  },
  typeFailed(why) {
    this.busy = false; const l = $('#typeline'), f = $('#codein'); if (!l || this.mode !== 'type') return;
    l.className = 'scan bad'; l.textContent = `${why || 'That did not work'}.`.replace(/\.\.$/, '.'); f.disabled = false; $('#sheetbox [data-go]').disabled = false; f.focus(); f.select();
  },
  async start(p) {
    this.peer = p; api('link_stop_discover');
    this.code = null;
    Sheet.step(`${closeX}<h2>Pair with ${esc(p.name)}</h2><p class="sub" id="pairsub">Making a code with ${esc(p.name)}…</p><div id="paircode">${codeHtml('------')}</div>
      <div class="scan"><span class="spin"></span>Waiting for ${esc(p.name)}…</div><div class="acts"><button class="btn ghost" data-close>Cancel</button></div>`);
    $('#paircode .code')?.classList.add('pending');
    // start_pair returns "------" at once; the real code arrives as a "sas" event (an older backend returns it here)
    const code = await api('link_start_pair', p.id);
    if (code && /^\d{6}$/.test(code)) this.sas(p.id, code);
  },
  sas(id, code) {
    if (!Sheet.isOpen || !this.peer || (id && this.peer.id !== id) || this.code === code) return;
    this.code = code; const box = $('#paircode'); if (!box) return;
    box.innerHTML = codeHtml(code);
    const s = $('#pairsub'); if (s) s.textContent = `Check that ${this.peer.name} shows the same code, then press Allow there.`;
  },
  paired(peer, ok) {
    if (!Sheet.isOpen || !(this.peer || this.mode)) return;
    if (this.mode && !ok) return;
    this.peer = null; this.mode = null; this.busy = false; clearInterval(this._tick);
    Sheet.step(ok
      ? `<div class="done"><div class="check">${svg('check')}</div><h2>Paired with ${esc(peer.name)}</h2><p class="sub">Drag its screen to where it sits on your desk. The shared edge glows.</p></div><div class="acts"><button class="btn primary" data-done autofocus>Arrange screens</button></div>`
      : `<div class="done"><div class="check bad">${svg('x')}</div><h2>Not paired</h2><p class="sub">${esc(peer.name)} declined, or the codes did not match.</p></div><div class="acts"><button class="btn ghost" data-close>Close</button><button class="btn primary" data-again>Try again</button></div>`);
    Sheet.onClose = null;
    const b = $('#sheetbox'); b.querySelector('[data-done]')?.addEventListener('click', () => Sheet.close()); b.querySelector('[data-again]')?.addEventListener('click', () => this.open());
  },
  cancel() { api('link_stop_discover'); clearInterval(this._tick); if (this.mode === 'show') api('link_cancel_code'); if (this.mode === 'type') api('link_cancel_type'); this.mode = null; this.busy = false; if (this.peer) api('link_cancel_pair', this.peer.id); this.peer = null; clearTimeout(this._slow); },
};

let askId = null;                 // the pairing request or file offer on screen
/* files another laptop sends with "Ask before receiving files" on */
function fileOffer(d) {
  const what = d.count === 1 ? esc(d.names[0]) : `${d.count} files`;
  const list = d.count > 1 ? `<div class="found">${d.names.map(n => `<div class="li"><span class="fi">${svg('file')}</span><div><b>${esc(n)}</b></div></div>`).join('')}${d.count > d.names.length ? `<p class="note">and ${d.count - d.names.length} more</p>` : ''}</div>` : '';
  if (gone.has(d.id)) return;
  askId = d.id;
  const box = Sheet.open(`<div class="step"><div class="done"><div class="check">${svg('down')}</div><h2>${esc(d.from)} is sending ${what}</h2>
    <p class="sub">${esc(d.size)} · saved to Downloads\\SyncPad</p></div>${list}
    <div class="acts"><button class="btn ghost" data-deny>Decline</button><button class="btn primary" data-ok autofocus>Accept</button></div></div>`, () => api('answer_file', d.id, false));
  box.querySelector('[data-deny]').addEventListener('click', () => Sheet.close());
  box.querySelector('[data-ok]').addEventListener('click', () => { api('answer_file', d.id, true); Sheet.close(true); toast(`Receiving ${d.count === 1 ? d.names[0] : d.count + ' files'}`, 'ok'); });
}

/* permission on the other laptop (B) */
const gone = new Set();
function askGone(id, text) { gone.add(id); if (askId === id && Sheet.isOpen) { Sheet.close(true); toast(text); } }
function permission(peer, code) {
  if (Sheet.isOpen) Sheet.close();       // someone is waiting in front of the other laptop
  askId = peer.id;
  const box = Sheet.open(`<div class="step"><h2>${esc(peer.name)} wants to pair</h2><p class="sub">Check that this code matches the one on ${esc(peer.name)}.</p>${codeHtml(code)}
    <div class="perms">${switchHtml('control', 'Can control this laptop', 'Its mouse and keyboard work here', false)}${switchHtml('clipboard', 'Share clipboard', '', true)}${switchHtml('files', 'Ask before receiving files', '', true)}</div>
    <p class="note">Control stays off until you turn it on. You can change this later in Laptops.</p>
    <div class="acts"><button class="btn ghost" data-deny>Deny</button><button class="btn primary" data-allow autofocus>Allow</button></div></div>`, () => api('link_confirm_pair', peer.id, false, null));
  const val = k => box.querySelector(`[data-perm="${k}"]`).checked;
  box.querySelector('[data-deny]').addEventListener('click', () => Sheet.close());
  box.querySelector('[data-allow]').addEventListener('click', () => {
    api('link_confirm_pair', peer.id, true, { control: val('control'), clipboard: val('clipboard'), files: val('files') ? 'ask' : 'yes' });
    Sheet.close(true);
  });
}

/* a paired laptop's details */
const STATUS = { searching: 'Connecting', connected: 'Connected', control: 'In control', locked: 'Locked', offline: 'Offline' };
const chip = st => `<span class="chip ${esc(st)}"><i></i>${esc(STATUS[st] || st)}</span>`;
const Peer = {
  open(id) {
    const p = S.link.peers.find(q => q.id === id); if (!p) return;
    const perms = p.perms || {};
    const box = Sheet.open(`${closeX}<div class="step"><h2>${esc(p.name)}</h2><p class="sub">${chip(p.status)} ${esc(p.host || '')}${p.rtt != null ? ' · ' + Math.round(p.rtt) + ' ms' : ''}</p>
      <div class="perms">${switchHtml('control', 'Can control this laptop', '', !!perms.control)}${switchHtml('clipboard', 'Share clipboard', '', perms.clipboard !== false)}${switchHtml('files', 'Ask before receiving files', '', perms.files !== 'yes')}${switchHtml('internet', 'Link over the internet', 'When it is on another network. Turn it on there too', !!perms.internet)}</div>
      <div class="acts"><button class="btn danger" data-forget>Forget</button><button class="btn" data-win>Remote window</button><button class="btn primary" data-act>${actLabel(p)}</button></div></div>`);
    box.addEventListener('change', e => { if (!e.target.dataset.perm) return; const v = k => box.querySelector(`[data-perm="${k}"]`).checked;
      api('link_set_perms', p.id, { control: v('control'), clipboard: v('clipboard'), files: v('files') ? 'ask' : 'yes', internet: v('internet') }); });
    const f = box.querySelector('[data-forget]');
    f.addEventListener('click', () => { if (!f.classList.contains('armed')) { f.classList.add('armed'); f.textContent = 'Forget for good?'; return; } api('link_forget', p.id); Sheet.close(); });
    box.querySelector('[data-win]').addEventListener('click', () => { api('link_open_window', p.id); Sheet.close(); });
    box.querySelector('[data-act]').addEventListener('click', () => { peerAct(p); Sheet.close(); });
  },
};
const actLabel = p => p.status === 'offline' ? 'Connect' : p.status === 'control' ? 'Return control' : p.status === 'searching' ? 'Cancel' : 'Disconnect';
function peerAct(p) { if (p.status === 'offline') api('link_connect', p.id); else if (p.status === 'control') api('link_release'); else api('link_disconnect', p.id); }

function offerUpdate(d) {
  const box = Sheet.open(`<div class="step"><div class="done"><div class="check">${svg('down')}</div><h2>SyncPad ${esc(d.latest)} is ready</h2>
    <p class="sub">Downloaded and checked. SyncPad restarts in a few seconds, keeps its pairing, and your phone reconnects by itself.</p></div>
    <div class="acts"><button class="btn ghost" data-close>Later</button><button class="btn primary" data-go autofocus>Update now</button></div></div>`, () => api('update_later'));
  box.querySelector('[data-go]').addEventListener('click', () => { Sheet.close(true); api('update_now'); });
}

/* ================================================================ toasts */
function toast(text, tone = 'info') {
  const box = $('#toasts'); while (box.children.length > 2) box.firstElementChild.remove();
  const t = document.createElement('div'); t.className = 'toast ' + tone; t.innerHTML = `<i></i><span>${esc(text)}</span>`;
  const bye = () => { if (t.classList.contains('out')) return; t.classList.add('out'); setTimeout(() => t.remove(), RMq.matches ? 0 : 260); };
  t.addEventListener('click', bye); box.append(t); setTimeout(bye, 4200);
}

/* ================================================================ laptops: the arrangement */
const Arr = {
  sc: 20, ox: 0, oy: 0, els: {}, drag: null, springs: {}, center: null,
  laps() { return S.link.arrangement || []; },
  render() {
    const A = $('#arrange'); if (!A) return;
    const laps = this.laps(), ids = new Set(laps.map(l => l.id));
    for (const id of Object.keys(this.els)) if (!ids.has(id)) { this.els[id].remove(); delete this.els[id]; delete this.springs[id]; }
    for (const l of laps) {
      let el = this.els[l.id]; const peer = S.link.peers.find(p => p.id === l.id);
      if (!el) {
        el = document.createElement('div'); el.className = 'lap ' + (l.local ? 'me' : 'peer enter'); el.dataset.id = l.id; A.append(el); this.els[l.id] = el;
        if (!l.local) this.bindDrag(el, l.id);
      }
      el._l = l; el.classList.toggle('off', !!peer && peer.status === 'offline');
      const bs = this.bounds([l]);
      const prim = l.rects.find(r => r.primary) || l.rects[0];
      el.innerHTML = l.rects.map(r => {
        const main = r === prim;
        return `<div class="mon" data-mon="${esc(r.id)}" style="left:${(r.r[0] - bs[0]) * this.sc + 3}px;top:${(r.r[1] - bs[1]) * this.sc + 3}px;width:${(r.r[2] - r.r[0]) * this.sc - 6}px;height:${(r.r[3] - r.r[1]) * this.sc - 6}px">`
          + (main ? `<span class="nm">${esc(l.name)}</span><small>${esc(r.w + '×' + r.h)}${peer && peer.rtt != null && peer.status !== 'offline' ? ' · ' + Math.round(peer.rtt) + ' ms' : ''}</small>${peer ? chip(peer.status) : ''}` : `<small>${esc(r.w + '×' + r.h)}</small>`)
          + '</div>';
      }).join('');
      el.style.width = (bs[2] - bs[0]) * this.sc + 'px'; el.style.height = (bs[3] - bs[1]) * this.sc + 'px';
    }
    // a dashed "add" placeholder while no laptop is paired
    let g = $('.lap.ghost', A);
    if (laps.length < 2) {
      if (!g) { g = document.createElement('div'); g.className = 'lap ghost enter'; g.addEventListener('click', () => Pair.open()); A.append(g); }
      const lb = this.bounds(laps.filter(l => l.local)), w = (lb[2] - lb[0]) * .78, h = (lb[3] - lb[1]) * .78;
      g._b = [lb[2] + .6, lb[1] + ((lb[3] - lb[1]) - h) / 2, lb[2] + .6 + w, lb[1] + ((lb[3] - lb[1]) - h) / 2 + h];
      g.innerHTML = `<div class="mon" style="left:3px;top:3px;width:${w * this.sc - 6}px;height:${h * this.sc - 6}px">${svg('plus')}<span>Add laptop</span><small>Pair one to share this mouse</small></div>`;
      g.style.width = w * this.sc + 'px'; g.style.height = h * this.sc + 'px';
    } else if (g) g.remove();
    $('#arrhint').textContent = laps.length > 1 ? 'Drag a laptop to move it · it snaps to the nearest edge' : '';
    this.place();
  },
  bounds(laps) {
    let x0 = 1e9, y0 = 1e9, x1 = -1e9, y1 = -1e9;
    for (const l of laps) for (const r of l.rects) { x0 = Math.min(x0, r.r[0]); y0 = Math.min(y0, r.r[1]); x1 = Math.max(x1, r.r[2]); y1 = Math.max(y1, r.r[3]); }
    return x0 > x1 ? [0, 0, 16, 10] : [x0, y0, x1, y1];
  },
  /* chooses the scale and centre; animate=true springs the centre (re-centring after a drop) */
  fit(first) {
    const A = $('#arrange'); if (!A || !A.offsetWidth) return;
    const laps = this.laps(); let b = this.bounds(laps);
    if (laps.length < 2) { const w = (b[2] - b[0]) * .78; b = [b[0], b[1], b[2] + .6 + w, b[3]]; }
    const pad = 56, sc = Math.min((A.offsetWidth - pad * 2) / (b[2] - b[0]), (A.offsetHeight - pad * 2) / (b[3] - b[1]), 34);
    const resc = Math.abs(sc - this.sc) > .01; this.sc = sc;
    const cx = A.offsetWidth / 2 - (b[0] + b[2]) / 2 * sc, cy = A.offsetHeight / 2 - (b[1] + b[3]) / 2 * sc;
    if (!this.center) this.center = { x: new Spring(cx, 1, .45, v => { this.ox = v; this.place(); }), y: new Spring(cy, 1, .45, v => { this.oy = v; this.place(); }) };
    if (first || resc) { this.center.x.set(cx); this.center.y.set(cy); } else { this.center.x.to(cx); this.center.y.to(cy); }
    if (resc || first) this.render();
  },
  /* each laptop's place in px on the stage; peers have springs (x, y in px of plane offset) */
  pos(id) { const s = this.springs[id]; if (s) return { x: s.x.v, y: s.y.v }; const l = this.laps().find(q => q.id === id); const b = this.bounds([l]); return { x: b[0] * this.sc, y: b[1] * this.sc }; },
  spring(id) {
    if (!this.springs[id]) { const l = this.laps().find(q => q.id === id), b = this.bounds([l]);
      this.springs[id] = { x: new Spring(b[0] * this.sc, 1, .4, () => this.place()), y: new Spring(b[1] * this.sc, 1, .4, () => this.place()) }; }
    return this.springs[id];
  },
  place() {
    for (const [id, el] of Object.entries(this.els)) {
      const l = el._l; if (!l) continue; let x, y;
      if (this.springs[id] && (this.springs[id].x.raf || this.springs[id].y.raf || this.drag?.id === id)) { x = this.springs[id].x.v; y = this.springs[id].y.v; }
      else { const b = this.bounds([l]); x = b[0] * this.sc; y = b[1] * this.sc; if (this.springs[id]) { this.springs[id].x.v = this.springs[id].x.t = x; this.springs[id].y.v = this.springs[id].y.t = y; } }
      el.style.transform = `translate(${this.ox + x}px,${this.oy + y}px)`;
    }
    const g = $('#arrange .lap.ghost'); if (g && g._b) g.style.transform = `translate(${this.ox + g._b[0] * this.sc}px,${this.oy + g._b[1] * this.sc}px)`;
  },
  /* every touching place for laptop id: 4 sides × start/centre/end against each other monitor, minus overlaps (plane inches) */
  slots(id) {
    const me = this.laps().find(l => l.id === id), mb = this.bounds([me]);
    const mine = me.rects.map(r => [r.r[0] - mb[0], r.r[1] - mb[1], r.r[2] - mb[0], r.r[3] - mb[1]]);
    const theirs = []; for (const l of this.laps()) if (l.id !== id) for (const r of l.rects) theirs.push(r.r);
    const out = [];
    for (const m of mine) { const mw = m[2] - m[0], mh = m[3] - m[1];
      for (const o of theirs) { const ow = o[2] - o[0], oh = o[3] - o[1];
        for (const ty of [o[1], o[1] + (oh - mh) / 2, o[3] - mh]) { out.push({ x: o[2] - m[0], y: ty - m[1], side: 'right', m, o }); out.push({ x: o[0] - mw - m[0], y: ty - m[1], side: 'left', m, o }); }
        for (const tx of [o[0], o[0] + (ow - mw) / 2, o[2] - mw]) { out.push({ x: tx - m[0], y: o[3] - m[1], side: 'bottom', m, o }); out.push({ x: tx - m[0], y: o[1] - mh - m[1], side: 'top', m, o }); }
      } }
    const ov = (a, b) => Math.min(a[2], b[2]) - Math.max(a[0], b[0]) > .02 && Math.min(a[3], b[3]) - Math.max(a[1], b[1]) > .02;
    return out.filter(s => !mine.some(m => theirs.some(o => ov([m[0] + s.x, m[1] + s.y, m[2] + s.x, m[3] + s.y], o))));
  },
  nearest(id, px, py) { let best = null, d = 1e9; for (const s of this.slots(id)) { const dd = Math.hypot(s.x * this.sc - px, s.y * this.sc - py); if (dd < d) { d = dd; best = s; } } return best && { s: best, d }; },
  glow(id) {
    const e = $('#edge'), p = this.pos(id), n = this.nearest(id, p.x, p.y);
    if (!n || n.d > 70) { e.classList.remove('on'); return; }
    const { s } = n, m = [s.m[0] + p.x / this.sc, s.m[1] + p.y / this.sc, s.m[2] + p.x / this.sc, s.m[3] + p.y / this.sc], o = s.o, k = this.sc;
    let st;
    if (s.side === 'left' || s.side === 'right') { const t = Math.max(m[1], o[1]), b = Math.min(m[3], o[3]), x = s.side === 'right' ? o[2] : o[0];
      st = { left: this.ox + x * k - 2 + 'px', top: this.oy + t * k + 'px', width: '4px', height: Math.max(0, (b - t) * k) + 'px' }; }
    else { const l = Math.max(m[0], o[0]), r = Math.min(m[2], o[2]), y = s.side === 'bottom' ? o[3] : o[1];
      st = { top: this.oy + y * k - 2 + 'px', left: this.ox + l * k + 'px', height: '4px', width: Math.max(0, (r - l) * k) + 'px' }; }
    Object.assign(e.style, st); e.classList.add('on');
  },
  bindDrag(el, id) {
    let hist = [];
    el.addEventListener('pointerdown', e => {
      if (e.button !== 0) return; el.setPointerCapture(e.pointerId); el.classList.add('grab');
      const sp = this.spring(id), p = this.pos(id); sp.x.set(p.x); sp.y.set(p.y);
      this.drag = { id, gx: e.clientX - p.x, gy: e.clientY - p.y, moved: false }; hist = [[e.clientX, e.clientY, e.timeStamp]];
    });
    el.addEventListener('pointermove', e => {
      if (!this.drag || this.drag.id !== id) return; hist.push([e.clientX, e.clientY, e.timeStamp]); hist = hist.slice(-5);
      if (Math.hypot(e.clientX - hist[0][0], e.clientY - hist[0][1]) > 3) this.drag.moved = true;
      const sp = this.spring(id); sp.x.set(e.clientX - this.drag.gx); sp.y.set(e.clientY - this.drag.gy); this.glow(id);
    });
    const up = async e => {
      if (!this.drag || this.drag.id !== id) return; const moved = this.drag.moved; el.classList.remove('grab');
      const sp = this.spring(id);
      if (!moved) { this.drag = null; $('#edge').classList.remove('on'); Peer.open(id); return; }
      const a = hist[0], z = hist[hist.length - 1], dt = Math.max(1, z[2] - a[2]) / 1000, vx = (z[0] - a[0]) / dt, vy = (z[1] - a[1]) / dt;
      const proj = v => (v / 1000) * .99 / (1 - .99);
      const n = this.nearest(id, sp.x.v + proj(vx), sp.y.v + proj(vy));
      this.drag = null;
      if (!n) { $('#edge').classList.remove('on'); return; }
      const fast = Math.hypot(vx, vy) > 400; sp.x.d = sp.y.d = fast ? .8 : 1;
      const tick = () => { this.glow(id); if (sp.x.raf || sp.y.raf) requestAnimationFrame(tick); else setTimeout(() => $('#edge').classList.remove('on'), 900); };
      sp.x.to(n.s.x * this.sc, { velocity: vx }); sp.y.to(n.s.y * this.sc, { velocity: vy }); requestAnimationFrame(tick);
      // tell Python; it snaps and saves the same way, then sends the new arrangement
      const l = this.laps().find(q => q.id === id), lb = this.bounds([l]);
      const res = await api('link_move', id, l.ox + (n.s.x - lb[0]), l.oy + (n.s.y - lb[1]));
      if (res) { l.ox = res.ox; }
    };
    el.addEventListener('pointerup', up); el.addEventListener('pointercancel', up);
  },
};
addEventListener('resize', () => { placeIndicator(true); if (cur === 'laptops') Arr.fit(true); });

/* ================================================================ rendering each part of the state */
/* only when it differs: replacing the same rows again would replay their entrance and drop the focus */
const put = (el, html) => { if (el._html !== html) { el._html = html; el.innerHTML = html; } };
const R = {
  status() {
    const st = S.status; if (!$('#h-title')) return;
    const paired = st.paired, on = st.connected;
    $('#h-title').textContent = on ? 'Connected' : paired ? 'Waiting for your phone' : 'Pair a phone';
    $('#h-sub').textContent = on ? `${st.phone} over ${st.via}${st.viewing ? ' · viewing your screen' : ''}` : paired ? 'Open SyncPad on the phone. It finds this laptop by itself.' : 'Scan the code in Phones with the SyncPad app to begin.';
    $('#h-pulse').className = 'pulse ' + (on ? (st.viewing ? 'warn live' : 'live') : 'off');
    $('#h-phone').textContent = on ? st.phone : paired ? 'Not connected' : 'No phone yet';
    $('#h-via').textContent = on ? `${st.via}${st.viewing ? ' · viewing your screen' : ''}` : paired ? 'Waiting on this network and online' : 'Pairing takes a few seconds';
    const act = $('#h-act'); act.textContent = on ? 'Send files' : paired ? 'Phones' : 'Pair a phone'; act.onclick = () => on ? api('choose_files') : go('phones');
    $('#h-dropm').textContent = on ? `or click to choose · sends to ${st.phone}` : 'or click to choose · sends when your phone connects';
    const usb = $('#usbbtn');
    if (usb) { usb.disabled = st.usb !== 'ready'; usb.textContent = { noadb: 'USB needs adb', waiting: 'Allow on phone', off: 'Plug in the phone', ready: 'Pair over USB' }[st.usb] || 'Pair over USB'; }
    const addr = `${st.address} · port ${st.port} · away ${st.away}`; $('#addr') && ($('#addr').textContent = addr); $('#set-addr') && ($('#set-addr').textContent = addr + ` · SyncPad ${S.version}`);
    // phone screen page
    this.watching(); R.event();
  },
  watching() { const n = $('#s-now'); if (n) n.textContent = S.status.viewing ? `${S.status.phone} is viewing this laptop` : 'Your phone is not viewing this laptop'; },
  event() {
    const e = $('#h-event'); if (!e) return; const u = S.update; let html = '';
    if (S.status.helper_old) html = 'The lock-screen helper is from another version. <b>Update it</b> (Windows asks first)';
    else if (u.state === 'ready') html = `SyncPad ${esc(u.latest)} is ready. <b>Restart and update</b>`;
    else if (u.state === 'available') html = `SyncPad ${esc(u.latest)} is out. <b>Get it</b>`;
    e.hidden = !html; e.innerHTML = html;
  },
  qr() { const img = $('#qr'); if (img && S.qr && img.src !== S.qr) { img.classList.remove('on'); img.onload = () => img.classList.add('on'); img.src = S.qr; } },
  devices() {
    const box = $('#devlist'); if (!box) return;
    put(box, S.devices.length ? S.devices.map((d, i) => `<div class="li enter" style="--i:${i}"><span class="dot ${d.live ? '' : 'off'}"></span><div><b>${esc(d.name)}</b><small>${d.live ? 'Connected' : esc(d.last || 'Paired')}${d.old ? ' · probably an old pairing of the same phone' : ''}</small></div><button class="btn sm danger" data-forget="${esc(d.id)}">Forget</button></div>`).join('')
      : '<div class="empty">No phone paired yet. Scan the code with SyncPad on the phone.</div>');
  },
  transfers() {
    const box = $('#translist'); const t0 = S.transfers[0];
    if ($('#h-fname')) { $('#h-fname').textContent = t0 ? t0.name : 'Nothing yet'; $('#h-fmeta').textContent = t0 ? `${t0.ssize} · ${t0.to_phone ? 'to' : 'from'} phone · ${t0.state === 'done' ? 'done' : t0.state}` : 'Files you send and receive show up here'; }
    if (!box) return;
    if (!S.transfers.length) { box.innerHTML = '<div class="empty">Files you send and receive show up here.<br>Drop files on this window to send them.</div>'; return; }
    const sig = S.transfers.map(t => t.id + t.state).join();
    if (box.dataset.sig !== sig) {
      box.dataset.sig = sig;
      box.innerHTML = S.transfers.map((t, i) => `<div class="li enter" style="--i:${Math.min(i, 8)}" data-t="${t.id}"><span class="fi ${t.state === 'failed' ? 'bad' : t.state === 'waiting' ? 'muted' : ''}">${svg(t.to_phone ? 'up' : 'down')}</span><div><b>${esc(t.name)}</b><small data-note></small><i class="bar"><i data-bar></i></i></div>${t.state === 'waiting' ? '<button class="btn sm" data-rm>Remove</button>' : t.state === 'done' && t.has_path ? '<button class="btn sm" data-open>Open</button>' : ''}</div>`).join('');
    }
    for (const t of S.transfers) {
      const row = box.querySelector(`[data-t="${t.id}"]`); if (!row) continue; const way = t.to_phone ? 'to phone' : 'from phone';
      const pct = t.state === 'active' && t.size > 0 ? Math.min(100, t.done / t.size * 100) : t.state === 'done' ? 100 : 0;
      row.querySelector('[data-note]').textContent = t.state === 'active' ? `${t.sdone} of ${t.ssize}, ${way}` : { waiting: 'Waiting for the phone', failed: 'Failed', done: `${t.ssize}, ${way}` }[t.state] || way;
      const bar = row.querySelector('[data-bar]'); bar.style.width = pct + '%'; bar.classList.toggle('live', t.state === 'active');
    }
  },
  update() {
    const u = S.update; if (!$('#ver-line')) return;
    $('#ver-name').textContent = `SyncPad ${S.version}`; $('#ver-line').textContent = u.text || ''; $('#set-sub').textContent = `SyncPad ${S.version} · ${u.text || ''}`;
    const b = $('#ver-btn'); b.textContent = u.button || 'Check now'; b.disabled = !!u.busy; b.classList.toggle('primary', u.state === 'ready' || u.state === 'available');
    R.event();
  },
  speed() {
    const st = S.speed || {}, ph = st.phase || ''; const l = $('#speed-line'), b = $('#speed-btn'); if (!l) return;
    l.textContent = ph === 'ping' ? 'Measuring ping…' : (ph === 'download' || ph === 'upload') ? `${ph[0].toUpperCase() + ph.slice(1)} ${Math.round(st.live || 0)} Mbit/s…`
      : ph === 'failed' ? (st.error || 'Failed') : ph === 'done' ? `↓ ${Math.round(st.down || 0)}  ↑ ${Math.round(st.up || 0)} Mbit/s · ping ${st.ping || 0} ms` : "Against Cloudflare's nearest server";
    const busy = ['ping', 'download', 'upload'].includes(ph); b.disabled = busy; b.textContent = busy ? 'Testing' : ph === 'failed' ? 'Retry' : ph === 'done' ? 'Test again' : 'Test';
  },
  settings() {
    const s = S.settings; $$('[data-set]').forEach(i => { i.checked = i.dataset.set === 'ui' ? s.ui !== 'classic' : !!s[i.dataset.set]; });
  },
  link() {
    const L = S.link; Arr.render(); if (cur === 'laptops' && !Arr.drag) Arr.fit(false);
    const box = $('#peerlist'); if (!box) return;
    put(box, L.peers.length ? L.peers.map((p, i) => `<div class="li enter" style="--i:${i}"><span class="fi">${svg('laptop')}</span><div><b>${esc(p.name)}</b><small>${chip(p.status)}</small></div><div class="acts"><button class="btn sm ${p.status === 'control' ? 'primary' : ''}" data-act="${esc(p.id)}">${actLabel(p)}</button><button class="ibtn" data-win="${esc(p.id)}" aria-label="Open remote window" title="Open remote window">${svg('remote')}</button><button class="ibtn" data-peer="${esc(p.id)}" aria-label="Details">${svg('settings')}</button></div></div>`).join('')
      : '<div class="empty">No laptop paired yet.<br><button class="btn sm primary" data-addlap style="margin-top:10px">Add laptop</button></div>');
    const rw = $('#rwlist');
    if (rw) put(rw, L.peers.length ? L.peers.map((p, i) => `<div class="li enter" style="--i:${i}"><span class="fi">${svg('remote')}</span><div><b>${esc(p.name)}</b><small>${chip(p.status)}</small></div><button class="btn sm primary" data-win="${esc(p.id)}" ${p.status === 'offline' ? 'disabled' : ''}>Open</button></div>`).join('')
      : '<div class="empty">Pair a laptop first, then open any of its windows here.<br><button class="btn sm primary" data-addlap style="margin-top:10px">Add laptop</button></div>');
    const o = L.options; Ctl.mode && Ctl.mode(o.mode); Ctl.wait && Ctl.wait(o.wait);
    $('#lclip').checked = o.clipboard !== false; $('#lfiles').checked = o.files !== false;
    const ctl = L.peers.find(p => p.status === 'control');
    $('#pill').classList.toggle('show', !!ctl); if (ctl) $('#pilltext').textContent = `Controlling ${ctl.name}`;
    const first = L.peers[0];
    if ($('#h-lname')) { $('#h-lname').textContent = first ? first.name : 'Not set up'; $('#h-lstate').textContent = first ? (STATUS[first.status] || first.status) + (L.peers.length > 1 ? ` · +${L.peers.length - 1} more` : '') : 'Share one mouse and keyboard'; }
    $('#l-sub').textContent = L.real ? 'Drag screens to match your desk. The shared edge glows.' : 'Drag screens to match your desk. The shared edge glows.';
  },
  phone(d) {
    S.phone = d; S.picked.clear(); const box = $('#plist'); if (!box) return;
    $('#ptitle').textContent = d.name; $('#pback').disabled = d.parent == null;
    const kind = n => { const e = n.split('.').pop().toLowerCase(); return /^(jpe?g|png|gif|webp|heic|bmp)$/.test(e) ? 'img' : /^(mp4|mkv|mov|webm|avi|3gp)$/.test(e) ? 'video' : /^(mp3|wav|flac|m4a|ogg|opus|aac)$/.test(e) ? 'audio' : /^(zip|rar|7z|tar|gz)$/.test(e) ? 'zip' : 'file'; };
    const sz = s => s < 0 ? '' : s >= 1e9 ? (s / 1e9).toFixed(1) + ' GB' : s >= 1e6 ? (s / 1e6).toFixed(1) + ' MB' : s >= 1e3 ? Math.round(s / 1e3) + ' kB' : s + ' B';
    box.innerHTML = d.items.map((it, i) => `<button class="prow ${it.d ? 'dir' : ''}" role="option" data-i="${i}"><span class="pic">${svg(it.d ? 'folder' : kind(it.n))}</span><b>${esc(it.n)}</b><small>${it.d ? '' : sz(it.s)}</small></button>`).join('');
    $('#pmsg').textContent = d.items.length ? '' : 'This folder is empty. Drop files here to send them.'; R.picked();
  },
  picked() { $$('.prow', $('#plist')).forEach(r => r.classList.toggle('sel', S.picked.has(+r.dataset.i))); const b = $('#psave'); if (b) b.disabled = ![...S.picked].some(i => !S.phone.items[i].d); },
};
const Ctl = {};

/* ================================================================ wiring the pages */
function wire() {
  // overview
  $('#h-drop').addEventListener('click', () => api('choose_files'));
  $('#h-event').addEventListener('click', () => api('event_click'));
  $$('[data-go]').forEach(b => b.addEventListener('click', () => go(b.dataset.go)));
  // phones
  $('#usbbtn').addEventListener('click', () => api('pair_usb'));
  $('#copybtn').addEventListener('click', () => api('copy_link'));
  $('#devlist').addEventListener('click', e => { const b = e.target.closest('[data-forget]'); if (!b) return;
    if (!b.classList.contains('armed')) { b.classList.add('armed'); b.textContent = 'Sure?'; setTimeout(() => { b.classList.remove('armed'); b.textContent = 'Forget'; }, 3000); return; }
    api('forget_device', b.dataset.forget); });
  // laptops
  $('#l-add').addEventListener('click', () => Pair.open());
  $('#peerlist').addEventListener('click', e => {
    const a = e.target.closest('[data-act]'), d = e.target.closest('[data-peer]'), w = e.target.closest('[data-win]');
    if (w) { api('link_open_window', w.dataset.win); return; }
    if (a) { const p = S.link.peers.find(q => q.id === a.dataset.act); p && peerAct(p); } else if (d) Peer.open(d.dataset.peer); else if (e.target.closest('[data-addlap]')) Pair.open();
  });
  const help = { Edge: 'Move past the shared edge', Hotkey: 'Press Ctrl Alt and an arrow', Window: 'Only inside a SyncPad window' };
  Ctl.mode = seg($('#modeseg'), 'Edge', v => { $('#modehelp').textContent = help[v]; api('link_set_option', 'mode', v); });
  const pm = Ctl.mode; Ctl.mode = v => { pm(v); $('#modehelp').textContent = help[v] || ''; };
  Ctl.wait = seg($('#waitseg'), '40 ms', v => api('link_set_option', 'wait', v));
  $('#lclip').addEventListener('change', e => api('link_set_option', 'clipboard', e.target.checked));
  $('#lfiles').addEventListener('change', e => api('link_set_option', 'files', e.target.checked));
  $('#pillrel').addEventListener('click', () => api('link_release'));
  $('#rwlist').addEventListener('click', e => { const w = e.target.closest('[data-win]'); if (w) api('link_open_window', w.dataset.win); else if (e.target.closest('[data-addlap]')) Pair.open(); });
  // files
  $('#f-send').addEventListener('click', () => api('choose_files'));
  $('#f-open').addEventListener('click', () => api('open_folder'));
  $('#pback').addEventListener('click', () => S.phone && S.phone.parent != null && api('phone_list', S.phone.parent));
  $('#preload').addEventListener('click', () => { $('#pmsg').textContent = 'Loading…'; api('phone_list', S.phone ? S.phone.path : ''); });
  $('#pexp').addEventListener('click', () => api('phone_explorer'));
  $('#psave').addEventListener('click', () => api('phone_save', [...S.picked].map(i => S.phone.items[i]).filter(i => !i.d).map(i => ({ path: i.p, name: i.n, size: i.s }))));
  const pl = $('#plist');
  pl.addEventListener('click', e => { const r = e.target.closest('.prow'); if (!r) return; const i = +r.dataset.i;
    if (e.ctrlKey) S.picked.has(i) ? S.picked.delete(i) : S.picked.add(i); else { S.picked.clear(); S.picked.add(i); } R.picked(); });
  pl.addEventListener('dblclick', e => { const r = e.target.closest('.prow'); if (!r) return; const it = S.phone.items[+r.dataset.i];
    if (it.d) { $('#pmsg').textContent = 'Loading…'; api('phone_list', it.p); } else api('phone_open', it.p, it.n, it.s); });
  // settings
  Theme.paint();
  $('#themeseg').addEventListener('click', e => { const b = e.target.closest('button[data-v]'); if (b) Theme.set(b.dataset.v, centerOf(b)); });
  $('#themeseg').addEventListener('keydown', e => { if (e.key !== 'ArrowRight' && e.key !== 'ArrowLeft') return; e.preventDefault(); const o = ['light', 'dark', 'system'];
    const n = o[(o.indexOf(Theme.pref) + (e.key === 'ArrowRight' ? 1 : 2)) % 3]; const b = $(`#themeseg [data-v="${n}"]`); b.focus(); Theme.set(n, centerOf(b)); });
  $$('[data-set]').forEach(i => i.addEventListener('change', async () => {
    const key = i.dataset.set, val = key === 'ui' ? (i.checked ? 'web' : 'classic') : i.checked;
    const s = await api('set_setting', key, val); if (s) { S.settings = s; R.settings(); } }));
  $('#ver-btn').addEventListener('click', () => api('version_click'));
  $('#speed-btn').addEventListener('click', () => api('speed_test'));

  // drag and drop from Explorer: Python receives the paths; the page says where they landed
  let over = null;
  const target = e => e.target.closest && e.target.closest('[data-drop]');
  document.addEventListener('dragover', e => { e.preventDefault(); const t = target(e); const zone = t ? t.dataset.drop : cur === 'files' ? 'send' : 'send';
    if (t !== over) { over?.classList.remove('over'); over = t; t?.classList.add('over'); api('set_drop_target', zone); } });
  document.addEventListener('dragleave', e => { if (!e.relatedTarget) { over?.classList.remove('over'); over = null; } });
  document.addEventListener('drop', e => { e.preventDefault(); over?.classList.remove('over'); over = null; });

  // window controls
  $('#wmin').addEventListener('click', () => api('minimize'));
  $('#wmax').addEventListener('click', () => api('toggle_max').then(m => setMax(m)));
  $('#wclose').addEventListener('click', () => api('close'));
  $('#titlebar').addEventListener('dblclick', e => { if (!e.target.closest('button')) api('toggle_max').then(m => setMax(m)); });
  $('#nav').addEventListener('dblclick', e => { if (e.target === e.currentTarget || e.target.classList.contains('grow')) api('toggle_max').then(m => setMax(m)); });

  // keys
  document.addEventListener('keydown', e => {
    if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'k') { e.preventDefault(); Pal.show(!Pal.open); return; }
    if (e.key === 'Escape') { if (Pal.open) Pal.show(false); else if (Sheet.isOpen) Sheet.close(); else more(false); return; }
    if (e.ctrlKey && /^[1-9]$/.test(e.key) && !Pal.open && !Sheet.isOpen) { const s = SECTIONS[+e.key - 1]; if (s) { e.preventDefault(); go(s.id); } }
    if (e.key === 'F5' || (e.ctrlKey && e.key.toLowerCase() === 'r')) e.preventDefault();
  });
  document.addEventListener('contextmenu', e => { if (!e.target.closest('input')) e.preventDefault(); });
}
function setMax(m) { S.maximized = !!m; $('#wmax').innerHTML = m ? '&#xE923;' : '&#xE922;'; $('#wmax').title = m ? 'Restore' : 'Maximize'; }

/* ================================================================ from Python */
window.SP = {
  recv(batch) {
    for (const { k, d } of batch) {
      try {
        switch (k) {
          case 'status': S.status = d; R.status(); break;
          case 'devices': S.devices = d; R.devices(); break;
          case 'transfers': S.transfers = d; R.transfers(); break;
          case 'update': S.update = d; R.update(); break;
          case 'speed': S.speed = d; R.speed(); break;
          case 'settings': S.settings = d; R.settings(); break;
          case 'qr': S.qr = d; R.qr(); break;
          case 'link': S.link = d; R.link(); break;
          case 'link_found': Pair.found(d); break;
          case 'link_paired': Pair.paired(d.peer, d.ok); break;
          case 'link_request': permission(d.peer, d.code); break;
          case 'link_request_gone': askGone(d, 'The other laptop stopped pairing'); break;
          case 'file_offer_gone': askGone(d, 'Not received: nobody answered in time'); break;
          case 'mirror': MirrorPage.state(d); break;
          case 'mirror_stats': MirrorPage.stats(d); break;
          case 'link_code': Pair.farCode(d); break;
          case 'link_code_gone': Pair.farGone(d); break;
          case 'link_code_failed': Pair.typeFailed(d); break;
          case 'link_sas': Pair.sas(d.peer && d.peer.id, d.code); break;
          case 'file_offer': Sheet.later(() => fileOffer(d)); break;
          case 'phone_list': R.phone(d); break;
          case 'phone_error': if ($('#pmsg')) { $('#pmsg').textContent = d; $('#plist').innerHTML = ''; } break;
          case 'toast': toast(d.text, d.tone); break;
          case 'offer_update': Sheet.later(() => offerUpdate(d)); break;
          case 'go': go(d); break;
        }
      } catch (err) { console.error(k, err); }
    }
  },
  theme: Theme, go, arr: Arr, pal: Pal,
};

async function start() {
  const snap = await api('init');
  if (snap) {
    Object.assign(S, { version: snap.version, settings: snap.settings, status: snap.status, devices: snap.devices, transfers: snap.transfers, update: snap.update, speed: snap.speed || {}, link: snap.link, qr: snap.qr });
    if (snap.theme && snap.theme !== Theme.pref) { Theme.pref = snap.theme; document.documentElement.dataset.theme = Theme.resolve(snap.theme); Theme.paint(); }
    if (snap.mirror) MirrorPage.state(snap.mirror);
    setMax(snap.maximized);
  }
  R.status(); R.devices(); R.transfers(); R.update(); R.speed(); R.settings(); R.qr(); R.link();
  document.activeElement && document.activeElement.blur();
  api('theme_applied', document.documentElement.dataset.theme === 'dark');
  api('ready');
}

buildNav(); wire(); Theme.init(); Pal.init();
go(new URLSearchParams(location.search).get('page') || 'home', true);
document.fonts && document.fonts.ready.then(() => placeIndicator(true));
if (window.pywebview && window.pywebview.api) start(); else window.addEventListener('pywebviewready', start, { once: true });
