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
  mouse: '<path d="M5 3v15l4-3.6 2.6 6 2.6-1.1-2.6-5.9H17z"/>', view: '<rect x="2.5" y="4" width="19" height="13" rx="2"/><path d="M8 21h8M10 8v5l4-2.5z"/>',
  warn: '<path d="M12 4 2.8 19.5h18.4z"/><path d="M12 10v4M12 16.8v.2"/>', cable: '<path d="M9 3v5M15 3v5M6 8h12v3a6 6 0 0 1-12 0zM12 17v4"/>',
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
  { id: 'clip', label: 'Clipboard history', icon: 'clip', group: 'Transfer', place: 'more', isNew: true },
  { id: 'p2p', label: 'Phone to phone', icon: 'p2p', group: 'Transfer', place: 'more', isNew: true },
  { id: 'activity', label: 'Activity', icon: 'clock', group: 'App', place: 'more', isNew: true },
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
  if (id === 'remote') id = 'laptops';      // its own page until 0.8.3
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
  if (id === 'p2p' && prev !== 'p2p') PhonesPage.mount($('.page[data-page="p2p"]'), { api, svg, esc, go });
  if (id !== 'p2p' && prev === 'p2p') PhonesPage.unmount();
  if (id === 'activity') HubPage.load();
  if (id === 'clip' && prev !== 'clip') ClipsPage.mount($('.page[data-page="clip"]'), { api, toast, svg, esc, Sheet, closeX, switchHtml, seg });
  if (id !== 'clip' && prev === 'clip') ClipsPage.unmount();
}

/* ================================================================ palette (Ctrl K) */
Object.assign(I, {
  search: '<circle cx="11" cy="11" r="7"/><path d="m20 20-3.5-3.5"/>', moon: '<path d="M20.5 13.2A8.5 8.5 0 1 1 10.8 3.5a6.6 6.6 0 0 0 9.7 9.7z"/>',
  toggle: '<rect x="2" y="6" width="20" height="12" rx="6"/><circle cx="16" cy="12" r="2.4"/>',
});
/* other words people type for a page. Shown nowhere, only searched. */
const PAGE_WORDS = {
  home: 'home start dashboard status', phones: 'android mobile pair pairing qr code scan wifi', laptops: 'computer pc desktop kvm wifi cable pair arrange monitors',
  files: 'transfer send receive share drop downloads photos airdrop', screen: 'mirror mirroring cast scrcpy display android control', clip: 'copy paste copied clips pinned recent',
  activity: 'history timeline log events recent when connected',
  p2p: 'transfer mobile send files clipboard text another second share between phones', settings: 'options preferences configure wifi version about',
};
const Pal = {
  open: false, sel: 0, items: [], from: null, at: '',
  /* g: heading, words: synonyms, top: suggested while nothing is typed (smallest first), quiet: only found by searching */
  entries() {
    const e = [], peers = S.link.peers, upd = S.update || {}, live = S.devices.some(d => d.live);
    const add = (g, label, icon, words, run, o) => e.push({ g, label, icon, words, run, ...o });
    SECTIONS.forEach((s, i) => add('Go to', s.label, s.icon, `open go page ${PAGE_WORDS[s.id] || ''}`, () => go(s.id),
      s.soon ? { hint: 'Soon', soon: true, quiet: true } : { keys: i < 9 ? ['Ctrl', i + 1] : null }));
    if (peers.some(p => p.status === 'control')) add('Actions', 'Return control to this laptop', 'laptop', 'stop release back mouse keyboard', () => api('link_release'), { top: 0 });
    for (const p of peers) {
      add('Laptops', p.name, 'laptop', 'laptop computer pc details permissions', () => { go('laptops'); Peer.open(p.id); }, { hint: STATUS[p.status] || p.status, live: up(p) });
      add('Laptops', `View and control · ${p.name}`, 'view', 'remote desktop anydesk teamviewer rdp screen window mirror', () => api('link_view', p.id, false), { top: up(p) ? 2 : null });
    }
    for (const d of S.devices) add('Phones', d.name, 'phone', 'phone android mobile', () => go('phones'), { hint: d.live ? 'Connected' : 'Paired', live: d.live });
    const A = (...a) => add('Actions', ...a);
    A('Send files to the phone', 'up', 'transfer share upload photos airdrop', () => api('choose_files'), { top: S.devices.length ? (live ? 1 : 4) : null });
    A('Search the clipboard history', 'clip', 'find copied paste clips recent pinned', () => { go('clip'); ClipsPage.search(); });
    A('Open received files', 'folder', 'downloads folder explorer transfer', () => api('open_folder'));
    A('Pair a phone over USB', 'usb', 'add connect cable android mobile', () => api('pair_usb'), { top: S.devices.length ? null : 3 });
    A('Copy pairing link', 'link', 'add phone connect pair share qr code', () => api('copy_link'), { top: S.devices.length ? null : 3 });
    A('Add a laptop', 'plus', 'pair new connect computer pc wifi code', () => { go('laptops'); Pair.open(); }, { top: peers.length ? null : 3 });
    A('Share mouse and keyboard with a laptop', 'mouse', 'kvm cursor pointer synergy barrier edge', () => { go('laptops'); if (!S.link.peers.length) Pair.open('share'); });
    A('View and control a laptop', 'view', 'remote desktop anydesk teamviewer rdp screen mirror', () => { go('laptops'); if (!S.link.peers.length) Pair.open('view'); });
    A('Connect laptops with a cable', 'cable', 'usb usbc usb4 thunderbolt ethernet lan wire fast', () => { go('laptops'); Cable.open(); });
    A('Test internet speed', 'speed', 'wifi ping bandwidth network slow lag', () => { go('settings'); api('speed_test'); });
    A(upd.state === 'ready' ? `Restart and update to ${upd.latest}` : upd.state === 'available' ? `Get SyncPad ${upd.latest}` : upd.state === 'downloading' ? `Cancel the download of ${upd.latest}` : upd.state === 'failed' || upd.state === 'stopped' ? `Download SyncPad ${upd.latest}` : 'Check for updates', 'refresh', 'update upgrade new version check updates download cancel', () => api('version_click', upd.state),
      { top: upd.state === 'ready' ? 5 : null });
    const T = (label, icon, words, v) => add('Appearance', label, icon, `${words} mode theme color appearance`, () => Theme.set(v, null), { hint: Theme.pref === v ? 'In use' : '' });
    T('Switch to dark theme', 'moon', 'night black', 'dark'); T('Switch to light theme', 'sun', 'day white bright', 'light'); T('Follow Windows theme', 'screen', 'system auto automatic', 'system');
    // the switches on the Settings page, by their own words: opens the page with the switch focused
    for (const box of $$('.page[data-page="settings"] .li input[data-set]')) { const li = box.closest('.li');
      add('Settings', $('b', li).textContent, 'toggle', `setting option turn ${$('small', li).textContent} ${{ autostart: 'startup boot login', usb: 'cable', clipsync: 'clipboard paste sync', remote: 'internet wifi away', helper: 'uac password login' }[box.dataset.set] || ''}`,
        () => { go('settings'); li.scrollIntoView({ block: 'center' }); box.focus({ focusVisible: true }); }, { hint: box.checked ? 'On' : 'Off', quiet: true }); }
    return e;
  },

  /* ---- matching: every typed word must start a word of the label or its synonyms, or sit inside the label */
  fold: s => String(s ?? '').replace(/[À-ɏ]/g, c => c.normalize('NFD')[0]).replace(/[A-Z]/g, c => c.toLowerCase()),   // same length as s
  split: s => [...s.matchAll(/[\p{L}\p{N}\p{M}]+/gu)].map(m => ({ w: m[0], at: m.index })),
  terms(q) {
    q = this.fold(q).trim().toLowerCase().replace(/\bwi[\s-]fi\b/g, 'wifi');
    const all = this.split(q).map(x => x.w), t = all.filter(w => !/^(a|an|the|to|my|of|on|in|with|and|for|how|this)$/.test(w));
    return t.length ? t : all.length ? all : q ? [q] : [];
  },
  /* one letter missing, extra, wrong or swapped, for words of four letters or more */
  close(a, b) {
    if (a.length < 4 || a[0] !== b[0]) return false;
    let i = 0; while (i < a.length && a[i] === b[i]) i++;
    const r = a.slice(i), s = b.slice(i);
    return s.startsWith(r.slice(1)) || s.slice(1).startsWith(r) || s.slice(1).startsWith(r.slice(1)) || (r[0] === s[1] && r[1] === s[0] && s.slice(2).startsWith(r.slice(2)));
  },
  match(e, terms, loose) {
    const label = this.fold(e.label).toLowerCase(), same = label.length === e.label.length, lw = this.split(label), kw = this.split(this.fold(e.words).toLowerCase());
    let score = 0; const marks = [];
    for (const t of terms) {
      const i = lw.findIndex(x => x.w.startsWith(t)), at = i < 0 ? label.indexOf(t) : lw[i].at;
      if (i >= 0) score += 10 + (i === 0 ? 4 : 0) + (lw[i].w === t ? 1 : 0) + 3 * t.length / label.length;
      else if (t.length > 1 && kw.some(x => x.w.startsWith(t))) { score += kw.some(x => x.w === t) ? 6 : 4; continue; }
      else if (at >= 0 && (t.length > 1 || !lw.length)) score += 3;
      else if (loose && [...lw, ...kw].some(x => this.close(t, x.w))) { score += 1; continue; }
      else return null;
      if (same) marks.push([at, at + t.length]);
    }
    if (terms.length > 1 && label.includes(terms.join(' '))) score += 4;
    return { ...e, score: e.soon ? score / 4 : e.g === 'Go to' ? score + 1 : score, marks };
  },
  /* the label with its matched letters marked; every piece is escaped on its own */
  mark(s, marks) {
    let out = '', at = 0;
    for (const [a, b] of [...(marks || [])].sort((x, y) => x[0] - y[0] || y[1] - x[1])) { if (b <= at) continue; const f = Math.max(a, at); out += esc(s.slice(at, f)) + `<mark>${esc(s.slice(f, b))}</mark>`; at = b; }
    return out + esc(s.slice(at));
  },

  show(on) {
    if (on === this.open) return;
    this.open = on; $('#palette').classList.toggle('open', on); $$('[data-palette]').forEach(b => b.setAttribute('aria-expanded', on));
    if (on) { const f = document.activeElement; this.from = f && f !== document.body ? f : null; scrim(true, () => this.show(false));
      more(false); this.at = ''; $('#palin').value = ''; this.fill(''); $('#palin').focus(); return; }
    if (!Sheet.isOpen) scrim(false);          // a question that came up meanwhile keeps its own
    if (document.activeElement === $('#palin')) { $('#palin').blur(); if (this.from && this.from.isConnected) this.from.focus({ preventScroll: true }); }
    this.from = null;
  },
  fill(q) {
    const terms = this.terms(q), all = this.entries(); let list;
    if (!terms.length) {
      const top = all.filter(e => e.top != null).sort((a, b) => a.top - b.top).slice(0, 4);
      list = [...top.map(e => ({ ...e, g: 'Suggested' })), ...all.filter(e => !e.quiet && !top.includes(e))];
    } else {
      const find = loose => all.map(e => this.match(e, terms, loose)).filter(Boolean);
      list = find(false); if (!list.length) list = find(true);
      list.sort((a, b) => b.score - a.score);
    }
    const groups = new Map(); for (const e of list) groups.has(e.g) ? groups.get(e.g).push(e) : groups.set(e.g, [e]);      // the best hit's heading comes first
    this.items = [...groups.values()].flat(); this.sel = 0;
    const pl = $('#pallist'), n = this.items.length; let i = 0;
    pl.innerHTML = [...groups].map(([g, es], k) => `<div role="group" aria-labelledby="palg${k}"><div class="pg" id="palg${k}">${esc(g)}</div>${es.map(e => this.row(e, i++)).join('')}</div>`).join('');
    pl.hidden = !n; $('#palnone').hidden = !!n; if (!n) { const s = q.trim(); $('#palnone b').textContent = `Nothing found for “${s.length > 40 ? s.slice(0, 40) + '…' : s}”`; }
    $('#palcount').textContent = !terms.length ? '' : n ? `${n} result${n === 1 ? '' : 's'}` : 'No results';
    $('#palin').setAttribute('aria-expanded', !!n); this.pick(0);
  },
  row(e, i) {
    const hint = e.keys ? `<span class="pk" aria-hidden="true">${e.keys.map(k => `<kbd>${esc(k)}</kbd>`).join('')}</span>` : e.hint ? `<small class="${e.soon ? 'pi-soon' : e.live ? 'pi-on' : ''}">${esc(e.hint)}</small>` : '';
    return `<div class="pi${e.soon ? ' later' : ''}" role="option" id="pal${i}" data-i="${i}" aria-selected="false"><span class="pi-i">${svg(e.icon)}</span><span class="pi-l">${this.mark(e.label, e.marks)}</span>${hint}</div>`;
  },
  pick(i, still) {
    const n = this.items.length, inp = $('#palin'), pl = $('#pallist'); if (!n) { inp.removeAttribute('aria-activedescendant'); return; }
    this.sel = i; $$('.pi', pl).forEach((b, k) => { b.classList.toggle('sel', k === i); b.setAttribute('aria-selected', k === i); });
    inp.setAttribute('aria-activedescendant', 'pal' + i);
    if (!still) { if (i) $('#pal' + i).scrollIntoView({ block: 'nearest' }); else pl.scrollTop = 0; }
  },
  move(d) { const n = this.items.length; if (n) this.pick((this.sel + d + n) % n); },
  run(i) { const e = this.items[i ?? this.sel]; if (!e) return; if (this.from && this.from.matches('[data-palette]')) this.from = null; this.show(false); e.run(); },
  /* every key while it is open comes through here (wire) */
  key(e) {
    if (e.isComposing) return;
    const inp = $('#palin'), last = this.items.length - 1; if (document.activeElement !== inp) inp.focus();
    const page = d => this.pick(Math.max(0, Math.min(last, this.sel + d)));
    const act = { Escape: () => this.show(false), Tab: () => {}, Enter: () => { if (!e.repeat) this.run(); }, ArrowDown: () => this.move(1), ArrowUp: () => this.move(-1), PageDown: () => page(6), PageUp: () => page(-6),
      Home: () => this.pick(0), End: () => this.pick(Math.max(0, last)) }[e.key];
    if (!act || (e.shiftKey && /^(Home|End)$/.test(e.key))) return;          // Shift+Home still selects the typed text
    e.preventDefault(); act();
  },
  init() {
    const p = $('#palette'), pl = $('#pallist'), row = e => { const b = e.target.closest('.pi'); return b ? +b.dataset.i : -1; }; let down = null;
    $('#palin').addEventListener('input', e => this.fill(e.target.value));
    pl.addEventListener('click', e => { const i = row(e); if (i >= 0) this.run(i); });
    // only a mouse that really moved selects: rows also slide under a resting pointer
    pl.addEventListener('mousemove', e => { const at = e.screenX + ',' + e.screenY, moved = this.at && this.at !== at, i = row(e); this.at = at; if (moved && i >= 0 && i !== this.sel) this.pick(i, true); });
    p.addEventListener('mousedown', e => { down = e.target; if (e.target !== $('#palin') && e.target !== pl) e.preventDefault(); });      // typing goes on after a click
    p.addEventListener('click', e => { if (e.target === p && down === p) this.show(false); });
    document.addEventListener('focusin', e => { if (this.open && !p.contains(e.target)) this.show(false); });      // a question from another device took over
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
  open(html, onClose) { const b = $('#sheetbox'); b.classList.remove('wide'); b.scrollTop = 0; b.innerHTML = html; this.onClose = onClose || null; $('#sheet').classList.add('open'); scrim(true, () => this.close()); setTimeout(() => { const f = $('[autofocus]', b) || $('.btn', b); f && f.focus(); }, 60); return b; },
  step(html) { const b = $('#sheetbox'); b.innerHTML = `<div class="step">${html}</div>`; return b; },
  close(silent) { if (!$('#sheet').classList.contains('open')) return; $('#sheet').classList.remove('open'); scrim(false); const f = this.onClose; this.onClose = null; if (f && !silent) f();
    const n = this.next.shift(); if (n) setTimeout(() => this.later(n), 280); },
  get isOpen() { return $('#sheet').classList.contains('open'); },
};
const closeX = '<button class="ibtn x" data-close aria-label="Close">' + svg('x') + '</button>';
$('#sheetbox').addEventListener('click', e => { if (e.target.closest('[data-close]')) Sheet.close(); });
const codeHtml = c => { c = String(c || '').padStart(6, '0'); return `<div class="code" aria-label="Code ${c.split('').join(' ')}">${[...c.slice(0, 3)].map((d, i) => `<span style="--i:${i}">${d}</span>`).join('')} ${[...c.slice(3)].map((d, i) => `<span style="--i:${i + 3}">${d}</span>`).join('')}</div>`; };
const switchHtml = (key, label, help, on) => `<label class="ctl sw"><div><b>${esc(label)}</b>${help ? `<small>${esc(help)}</small>` : ''}</div><input type="checkbox" data-perm="${key}" ${on ? 'checked' : ''}><span class="track"><span class="knob"></span></span></label>`;

/* pairing on this laptop (A). intent: what the person wants the other laptop for, 'share' or 'view' */
const WAYS = {
  share: { title: 'Share mouse and keyboard', short: 'Share mouse', what: 'The pointer moves from this screen onto the other laptop.' },
  view: { title: 'View and control', short: 'View and control', what: "The other laptop's screen opens in a window here." },
};
const THERE = '<b>On the other laptop:</b> open SyncPad, go to Laptops, press Set up (or Add laptop), then ';
const Pair = {
  peer: null, intent: 'share',
  open(intent) {
    this.peer = null; this.mode = null; this.perms = null; S.found.clear(); this.pick = !intent; if (intent) this.intent = intent; const w = WAYS[this.intent];
    const choose = `<div class="seg" id="wayseg" role="radiogroup" aria-label="What do you want to do?"><span class="thumb"></span>${Object.entries(WAYS).map(([k, v]) => `<button role="radio" data-v="${k}">${v.short}</button>`).join('')}</div>`;
    Sheet.open(`${closeX}<div class="step"><h2>${this.pick ? 'Add a laptop' : w.title}</h2>${this.pick ? choose : ''}<p class="sub" id="wayline">${w.what}</p>
      <div class="far first"><b>Open SyncPad on the other laptop</b><small>If it is on the same Wi-Fi, it shows up here.</small>
      <div class="scan"><span class="radar"></span><span id="scanline" role="status">Looking for laptops…</span></div><div class="found short" id="found"></div></div>
      <div class="far"><b>Not in the list, or somewhere else?</b><small id="farline2"></small>
        <div class="acts"><button class="btn" data-type>Type a code</button><button class="btn" data-show>Show a code</button></div></div>
      <p class="note">You can also use a cable. <button class="lnk" data-cable>Which cables work?</button></p></div>`, () => this.cancel());
    const words = () => { $('#wayline').textContent = WAYS[this.intent].what;
      $('#farline2').textContent = this.intent === 'view' ? 'Use a code. The laptop that shows it is the one that will be seen and controlled.' : 'Use a code. One laptop shows it, the other types it.'; };
    if (this.pick) seg($('#wayseg'), this.intent, v => { this.intent = v; words(); });
    words();
    $('#sheetbox [data-type]').addEventListener('click', () => this.type()); $('#sheetbox [data-show]').addEventListener('click', () => this.show());
    $('#sheetbox [data-cable]').addEventListener('click', () => { const back = this.pick ? null : this.intent; this.cancel(); Cable.open(() => this.open(back)); });
    api('link_discover');
    clearTimeout(this._slow); this._slow = setTimeout(() => { const l = $('#scanline'); if (l && !S.found.size) l.textContent = 'Still looking. Is SyncPad open on the other laptop?'; }, 9000);
  },
  back() { const i = this.pick ? null : this.intent; this.cancel(); this.open(i); },
  found(p) {
    S.found.set(p.id, p); const box = $('#found'); if (!box) return;
    let row = box.querySelector(`[data-peer="${CSS.escape(p.id)}"]`);
    const html = `<span class="fi">${svg('laptop')}</span><div><b>${esc(p.name)}</b><small>On this network</small></div><span class="btn sm primary">Pair</span>`;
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
    const perms = this.perms || { control: true, clipboard: true, files: 'ask' };      // the person asked for this: a code nobody types does nothing
    const b = Sheet.step(`${closeX}<h2>Type this on the other laptop</h2><p class="sub">${THERE}Type a code.</p>
      <div id="farcode"><div class="code long pending">${'<span>·</span>'.repeat(5)} ${'<span>·</span>'.repeat(5)}</div></div>
      <div class="scan" id="farline"><span class="spin"></span>Getting a code…</div>
      <div class="perms"><p class="note">After pairing, the other laptop</p>${switchHtml('control', 'Can control this laptop', this.intent === 'view' ? 'It sees this screen, and its mouse and keyboard work here' : 'Its mouse and keyboard work here, and it can see this screen', perms.control)}${switchHtml('clipboard', 'Share clipboard', '', perms.clipboard)}${switchHtml('files', 'Ask before receiving files', '', perms.files === 'ask')}</div>
      ${this.farNote()}<div class="acts"><button class="btn ghost" data-back>Back</button><button class="btn" data-copy disabled>Copy code</button></div>`);
    const val = k => b.querySelector(`[data-perm="${k}"]`).checked;
    const read = () => (this.perms = { control: val('control'), clipboard: val('clipboard'), files: val('files') ? 'ask' : 'yes' });
    $$('.perms input', b).forEach(i => i.addEventListener('change', () => api('link_code_perms', read())));
    b.querySelector('[data-back]').addEventListener('click', () => this.back());
    b.querySelector('[data-copy]').addEventListener('click', async () => { if (await api('link_copy_code', this.far)) toast('Code copied', 'ok'); });
    this.farBind(); this.far = null; api('link_show_code', read(), this.intent);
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
    const b = Sheet.step(`${closeX}<h2>Type the code</h2><p class="sub">${THERE}Show a code.</p>
      <input class="codein" id="codein" maxlength="14" placeholder="XXXXX-XXXXX" autocomplete="off" autocapitalize="characters" spellcheck="false" aria-label="Pairing code">
      <div class="scan" id="typeline" role="status"></div>${this.farNote()}
      <div class="acts"><button class="btn ghost" data-back>Back</button><button class="btn primary" data-go disabled>Pair</button></div>`);
    const f = $('#codein'), go = b.querySelector('[data-go]'), clean = () => f.value.toUpperCase().replace(/[^A-Z0-9]/g, '').slice(0, 10);
    f.addEventListener('input', () => { const end = f.selectionStart === f.value.length, c = clean(); if (end) f.value = c.length > 5 ? c.slice(0, 5) + '-' + c.slice(5) : c; go.disabled = c.length !== 10 || this.busy; });
    const send = () => { if (clean().length !== 10 || this.busy) return; this.busy = true; f.disabled = go.disabled = true; $('#typeline').className = 'scan'; $('#typeline').innerHTML = '<span class="spin"></span>Looking for that laptop…'; api('link_type_code', clean(), this.intent); };
    f.addEventListener('keydown', e => { if (e.key === 'Enter') { e.preventDefault(); send(); } }); go.addEventListener('click', send);
    b.querySelector('[data-back]').addEventListener('click', () => this.back());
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
    const code = await api('link_start_pair', p.id, this.intent);
    if (code && /^\d{6}$/.test(code)) this.sas(p.id, code);
  },
  sas(id, code) {
    if (!Sheet.isOpen || !this.peer || (id && this.peer.id !== id) || this.code === code) return;
    this.code = code; const box = $('#paircode'); if (!box) return;
    box.innerHTML = codeHtml(code);
    const s = $('#pairsub'); if (s) s.textContent = `Check that ${this.peer.name} shows the same code, turn on “Can control this laptop” there, then press Allow.`;
  },
  paired(peer, ok) {
    if (!Sheet.isOpen || !(this.peer || this.mode)) return;
    if (this.mode && !ok) return;
    const shown = this.mode === 'show', view = this.intent === 'view', name = esc(peer.name);
    this.peer = null; this.mode = null; this.busy = false; clearInterval(this._tick);
    const can = peer.perms && peer.perms.control;
    const say = !view ? 'Next: show SyncPad where that laptop stands on your desk. Then move the pointer past that edge of this screen.'
      : shown ? (can ? `${name} can now see and control this laptop.` : `${name} cannot control this laptop yet. You can allow it under Options.`) : 'Its screen opens in a window now. Click in the window to use that laptop.';
    const both = !view && !can ? `<div class="perms">${switchHtml('control', `Let ${peer.name} use this laptop too`, 'Its mouse and keyboard can come here, and it can see this screen', false)}</div>` : '';
    Sheet.step(ok
      ? `<div class="done"><div class="check">${svg('check')}</div><h2>Paired with ${name}</h2><p class="sub">${say}</p></div>${both}<div class="acts"><button class="btn primary" data-done autofocus>${view ? 'Done' : 'Show where it stands'}</button></div>`
      : `<div class="done"><div class="check bad">${svg('x')}</div><h2>Not paired</h2><p class="sub">${name} declined, or the codes did not match.</p></div><div class="acts"><button class="btn ghost" data-close>Close</button><button class="btn primary" data-again>Try again</button></div>`);
    Sheet.onClose = null;
    const b = $('#sheetbox'); b.querySelector('[data-perm]')?.addEventListener('change', e => api('link_set_perms', peer.id, { control: e.target.checked }));
    b.querySelector('[data-done]')?.addEventListener('click', () => { Sheet.close(); go('laptops'); if (!view) setTimeout(() => $('#mapcard').scrollIntoView({ block: 'nearest', behavior: RMq.matches ? 'auto' : 'smooth' }), 80); });
    b.querySelector('[data-again]')?.addEventListener('click', () => this.open(this.pick ? null : this.intent));
  },
  cancel() { api('link_stop_discover'); clearInterval(this._tick); if (this.mode === 'show') api('link_cancel_code'); if (this.mode === 'type') api('link_cancel_type'); this.mode = null; this.busy = false; if (this.peer) api('link_cancel_pair', this.peer.id); this.peer = null; clearTimeout(this._slow); },
};

/* ================================================================ which cables work */
const END = {        // plug ends, 18 wide, middle at y 15; drawn on the left and mirrored on the right
  c: '<rect x="1" y="10" width="15" height="10" rx="4.5"/><path d="M5.5 15h6"/>', a: '<path d="M16 8.5H1.5v13H16z"/><rect class="f" x="4" y="11" width="9" height="3.4"/>',
  e: '<path d="M16 7.5H1.5v15H16z"/><path d="M4.5 7.5v4M7.5 7.5v4M10.5 7.5v4"/>',
};
const plug = (l, r, mid = '') => `<svg class="plug" viewBox="0 0 104 30" aria-hidden="true">${END[l]}<path d="M16 15H88"/><g transform="matrix(-1 0 0 1 104 0)">${END[r]}</g>${mid}</svg>`;
const BOLT = '<path class="bolt" d="m54.5 3-9 13h6l-2 11 9-14h-6z"/>', BOX = x => `<rect class="f" x="${x}" y="9" width="20" height="12" rx="3"/>`;
const CABLES = [
  [plug('c', 'c', BOLT), 'USB-C to USB-C, if both have USB4 or Thunderbolt', 'Look for a lightning bolt or “USB4” beside the port.', 'best', 'Works, fastest'],
  [plug('e', 'e'), 'Network (Ethernet) cable', 'Between the network ports of the two laptops.', 'yes', 'Works'],
  [plug('a', 'e', BOX(24)), 'USB-to-Ethernet adapter and a network cable', 'For any USB port. One adapter per laptop without a network port.', 'yes', 'Works'],
  [plug('a', 'a', BOX(42)), 'Special USB “link” or “transfer” cable', 'With a small box in the middle. Works if Windows sees it as a network.', '', 'Some work'],
  [plug('c', 'c'), 'USB-C to USB-C without USB4 or Thunderbolt', 'Charges, but carries nothing between two laptops.', 'no', 'Does not work'],
  [plug('a', 'c'), 'USB-A to USB-C', 'Made for phones and other devices, not for two laptops.', 'no', 'Does not work'],
  [plug('a', 'a'), 'USB-A to USB-A', 'Do not plug it in. It can damage a port.', 'never', 'Never'],
];
const rate = n => !n ? '' : n >= 1000 ? `${+(n / 1000).toFixed(1)} Gbit/s` : `${n} Mbit/s`;
const Cable = {
  now() {
    const c = S.link.cable || {}, kind = { usb4: 'USB-C cable', ethernet: 'Network cable' }[c.kind] || 'Cable', sp = rate(c.mbps);
    if (c.blocked) return ['warn', '<b>Cable plugged in</b>, but Windows does not let SyncPad use it yet.'];
    if (c.state === 'on') return ['on', `<b>Connected by cable</b>${sp ? ` · ${sp}` : ''}`];
    if (c.found === 'no_address') return ['wait', '<b>Cable plugged in</b> · Windows is setting it up, this takes a few seconds'];
    if (c.found === 'usb4_no_network') return ['warn', '<b>USB-C cable plugged in</b>, but Windows made no network over it. Unplug it and plug it in again, or use a network cable.'];
    if (c.state === 'waiting') return ['wait', `<b>${kind} plugged in</b>${sp ? ` · ${sp}` : ''} · ${S.link.peers.length ? 'waiting for SyncPad on the other laptop' : 'now set up the other laptop'}`];
    return ['', ''];
  },
  btn: () => S.link.cable?.blocked ? `<button class="btn sm primary" data-allow ${Cable.asking ? 'disabled' : ''}>${Cable.asking ? 'Windows is asking…' : 'Allow on this cable'}</button>` : '',
  async allow() { if (this.asking) return; this.asking = true; this.paint(); try { await api('link_allow_cable'); } finally { this.asking = false; this.paint(); } },
  paint() {
    const [st, text] = this.now(), l = $('#cableline');
    if (l) { l.className = 'cableline ' + st; put(l, `${svg('cable')}<span>${text || 'A cable between the laptops is faster than Wi-Fi.'}</span>${this.btn()}<button class="lnk" data-cables>Which cables work?</button>`); }
    const n = $('#cablenow'); if (n) put(n, `<i class="dot ${st === 'on' ? '' : 'off'}"></i><span>${text || 'Now: no cable between two laptops found.'}</span>${this.btn()}`);
  },
  open(back) {
    const c = S.link.cable, p = c && (c.ports || { usb4: c.usb4 });
    const has = (on, yes, no) => on ? `<span>${svg('check')}${yes}</span>` : on === false ? `<span class="no">${no}</span>` : '';
    const box = Sheet.open(`${closeX}<div class="step"><h2>Connect with a cable</h2><p class="sub">Nothing to set up: plug it in and SyncPad uses it. Unplug it and SyncPad goes back to Wi-Fi.</p>
      ${p ? `<div class="has">This laptop has ${has(p.usb4, 'USB4 or Thunderbolt', 'no USB4 or Thunderbolt found')}${has(p.ethernet, 'Network port', 'no network port found')}${has(p.usb, 'USB', '')}</div>` : ''}
      <ul class="cables">${CABLES.map(([pic, b, small, v, word]) => `<li>${pic}<div><b>${b}</b><small>${small}</small></div><span class="vd ${v}">${word}</span></li>`).join('')}</ul>
      <div class="now" id="cablenow" role="status"></div><div class="last"><p class="note">Phones are different: any USB cable that carries data works for a phone.</p>${back ? '<button class="btn ghost sm" data-back>Back</button>' : ''}</div></div>`, null);
    box.querySelector('[data-close]').setAttribute('autofocus', '');
    box.classList.add('wide'); this.paint();
    box.querySelector('#cablenow').addEventListener('click', e => { if (e.target.closest('[data-allow]')) this.allow(); });
    box.querySelector('[data-back]')?.addEventListener('click', back);
  },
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
    <div class="perms">${switchHtml('control', 'Can control this laptop', 'It sees this screen, and its mouse and keyboard work here', false)}${switchHtml('clipboard', 'Share clipboard', '', true)}${switchHtml('files', 'Ask before receiving files', '', true)}</div>
    <p class="note">Turn on the first one if you want to use this laptop from ${esc(peer.name)}. You can change it later in Laptops, Options.</p>
    <div class="acts"><button class="btn ghost" data-deny>Deny</button><button class="btn primary" data-allow autofocus>Allow</button></div></div>`, () => api('link_confirm_pair', peer.id, false, null));
  const val = k => box.querySelector(`[data-perm="${k}"]`).checked;
  box.querySelector('[data-deny]').addEventListener('click', () => Sheet.close());
  box.querySelector('[data-allow]').addEventListener('click', () => {
    api('link_confirm_pair', peer.id, true, { control: val('control'), clipboard: val('clipboard'), files: val('files') ? 'ask' : 'yes' });
    Sheet.close(true);
  });
}

/* what a phone may do here (rights.py) */
const CANS = [['control', 'Mouse and keyboard', 'Also starts apps and unlocks this laptop', 'control this laptop'], ['view', 'See the screen', 'This laptop\'s screen on the phone', 'see the screen'], ['files', 'Files', 'Look at, open and change the files here', 'open files'], ['clip', 'Clipboard', 'Copy on one, paste on the other', 'use the clipboard']];
const LEVELS = [['yes', 'Always'], ['ask', 'Ask me'], ['no', 'Never']];
const listed = (a, w) => a.length > 1 ? `${a.slice(0, -1).join(', ')} ${w} ${a[a.length - 1]}` : a[0] || '';
const canText = d => { const c = d.can; if (!c || !c.control) return ''; const of = v => CANS.filter(x => c[x[0]] === v).map(x => x[3]);
  if (of('yes').length === CANS.length) return 'May do everything';
  return [['yes', 'May '], ['ask', 'Asks first to '], ['no', 'May not ']].map(([v, w]) => { const l = of(v); return l.length ? w + listed(l, v === 'no' ? 'or' : 'and') : ''; }).filter(Boolean).join('. '); };
const Cans = {
  id: null,
  open(id) {
    const d = S.devices.find(x => x.id === id); if (!d || !d.can) return; this.id = id;
    const rows = CANS.map(([k, label, help]) => `<div class="ctl"><div><b id="can-${k}">${esc(label)}</b><small data-help="${k}">${esc(help)}</small></div><div class="seg small ${k === 'clip' ? 'two' : ''}" role="radiogroup" aria-labelledby="can-${k}" data-key="${k}"><span class="thumb"></span>${LEVELS.filter(l => k !== 'clip' || l[0] !== 'ask').map(([v, w]) => `<button role="radio" data-v="${v}">${w}</button>`).join('')}</div></div>`).join('');
    const box = Sheet.open(`${closeX}<div class="step cansheet"><h2 tabindex="-1" autofocus>What ${esc(d.name)} may do</h2><p class="sub">Always works by itself. With Ask me, a question comes up on this laptop.</p><div class="perms">${rows}</div>
      <p class="note">These count for everything SyncPad does, over any connection. A phone used as a Bluetooth keyboard or mouse is paired with Windows itself: remove it in Windows Settings, Bluetooth.</p></div>`, () => { this.id = null; });
    this.paint = {}; $$('.seg', box).forEach(el => { const k = el.dataset.key; this.paint[k] = seg(el, d.can[k], async v => { if (!await api('device_can', id, k, v)) { toast('That could not be changed. Open it again.', 'warn'); } }); });
    this.look();
  },
  look() {
    if (!this.id) return; const d = S.devices.find(x => x.id === this.id); if (!d) { Sheet.close(); return; }
    for (const [k, , help] of CANS) { this.paint[k](d.can[k]); const h = $(`[data-help="${k}"]`); if (h) h.textContent = (d.can.now || []).includes(k) ? 'Allowed for now, until it has been away for five minutes' : help; }
  },
};

/* a paired laptop's details */
const STATUS = { searching: 'Looking for it', connected: 'Connected', control: 'In use from here', locked: 'Locked', offline: 'Disconnected' };
const up = p => ['connected', 'control', 'locked'].includes(p.status);
const VIA = { cable: 'Cable', lan: 'Wi-Fi', internet: 'Internet' };
const chip = st => `<span class="chip ${esc(st)}"><i></i>${esc(STATUS[st] || st)}</span>`;
const Peer = {
  open(id) {
    const p = S.link.peers.find(q => q.id === id); if (!p) return;
    const perms = p.perms || {}, n = esc(p.name);
    const box = Sheet.open(`${closeX}<div class="step"><h2>${n}</h2><p class="sub">${chip(p.status)} ${esc(connText(p))}</p>
      <div class="perms"><p class="note">What ${n} may do</p>${switchHtml('control', 'Can control this laptop', 'It sees this screen, and its mouse and keyboard work here', !!perms.control)}${switchHtml('clipboard', 'Share the clipboard', '', perms.clipboard !== false)}${switchHtml('files', 'Ask before receiving files', '', perms.files !== 'yes')}${switchHtml('internet', 'Connect over the internet', 'For when it is in another place. Turn this on there too', !!perms.internet)}${HubPage.leaseHtml(p)}</div>
      <div class="acts"><button class="btn danger" data-forget>Forget</button><button class="btn" data-look ${up(p) ? '' : 'disabled'} title="Its screen in a window, without controlling it">Only watch it</button><button class="btn" data-act>${actLabel(p)}</button></div></div>`);
    HubPage.leaseWire(box, p);
    // Only the one that changed: another may have ended meanwhile, such as an hour of control.
    box.querySelector('.perms').addEventListener('change', e => { const k = e.target.dataset.perm, on = e.target.checked; if (k) api('link_set_perms', p.id, { [k]: k === 'files' ? (on ? 'ask' : 'yes') : on }); });
    const f = box.querySelector('[data-forget]');
    f.addEventListener('click', () => { if (!f.classList.contains('armed')) { f.classList.add('armed'); f.textContent = 'Forget for good?'; return; } api('link_forget', p.id); Sheet.close(); });
    box.querySelector('[data-look]').addEventListener('click', () => { api('link_view', p.id, true); Sheet.close(); });
    box.querySelector('[data-act]').addEventListener('click', () => { peerAct(p); Sheet.close(); });
  },
};
/* how it is connected, in words */
const connText = p => !up(p) ? (p.status === 'searching' ? `Open SyncPad on ${p.name}. It connects by itself.` : 'You disconnected it.')
  : [VIA[p.via] + (p.via === 'cable' && p.mbps ? ` ${rate(p.mbps)}` : ''), p.rtt != null ? `${Math.max(1, Math.round(p.rtt))} ms delay` : ''].filter(x => x && !x.startsWith('undefined')).join(' · ');
const actLabel = p => p.status === 'offline' ? 'Connect' : p.status === 'control' ? 'Return control' : p.status === 'searching' ? 'Stop looking' : 'Disconnect';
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
  sc: 20, ox: 0, oy: 0, els: {}, drag: null, springs: {}, center: null, sig: '',
  laps() { return S.link.arrangement || []; },
  render() {
    const A = $('#arrange'); if (!A) return;
    const laps = this.laps(), ids = new Set(laps.map(l => l.id));
    for (const id of Object.keys(this.els)) if (!ids.has(id)) { this.els[id].remove(); delete this.els[id]; delete this.springs[id]; }
    for (const l of laps) {
      let el = this.els[l.id]; const peer = S.link.peers.find(p => p.id === l.id);
      if (!el) {
        el = document.createElement('div'); el.className = 'lap ' + (l.local ? 'me' : 'peer enter'); el.dataset.id = l.id; if (!l.local) { el.tabIndex = 0; el.setAttribute('role', 'button'); } A.append(el); this.els[l.id] = el;
        if (!l.local) this.bindDrag(el, l.id);
      }
      el._l = l; el.classList.toggle('off', !!peer && !up(peer));
      if (peer) el.setAttribute('aria-label', `${l.name}, ${({ left: 'to the left of', right: 'to the right of', top: 'above', bottom: 'below' })[this.side(l.id)]} this laptop. Use the arrow keys to move it.`);
      const bs = this.bounds([l]);
      const prim = l.rects.find(r => r.primary) || l.rects[0];
      put(el, l.rects.map((r, i) => {
        const main = r === prim;
        return `<div class="mon" data-mon="${esc(r.id)}" style="left:${(r.r[0] - bs[0]) * this.sc + 3}px;top:${(r.r[1] - bs[1]) * this.sc + 3}px;width:${(r.r[2] - r.r[0]) * this.sc - 6}px;height:${(r.r[3] - r.r[1]) * this.sc - 6}px">`
          + (main ? `<span class="nm">${esc(l.name)}</span>` : `<small>Screen ${i + 1}</small>`)
          + '</div>';
      }).join(''));
      el.style.width = (bs[2] - bs[0]) * this.sc + 'px'; el.style.height = (bs[3] - bs[1]) * this.sc + 'px';
    }
    this.marks();
    this.place();
  },
  /* where two laptops touch: [x0, y0, x1, y1] on the plane, seen from `a`, with the side of `a` it is on */
  touches(a, b) {
    const out = [], near = (p, q) => Math.abs(p - q) < .06;
    for (const { r: m } of a.rects) for (const { r: o } of b.rects) {
      const t = Math.max(m[1], o[1]), d = Math.min(m[3], o[3]), l = Math.max(m[0], o[0]), r = Math.min(m[2], o[2]);
      if (d - t > .2) { if (near(m[2], o[0])) out.push(['right', m[2], t, m[2], d]); else if (near(m[0], o[2])) out.push(['left', m[0], t, m[0], d]); }
      if (r - l > .2) { if (near(m[3], o[1])) out.push(['bottom', l, m[3], r, m[3]]); else if (near(m[1], o[3])) out.push(['top', l, m[1], r, m[1]]); }
    }
    return out;
  },
  /* the side of this laptop where that one stands */
  side(id) {
    const me = this.laps().find(l => l.local), o = this.laps().find(l => l.id === id); if (!me || !o) return '';
    const t = this.touches(me, o)[0]; if (t) return t[0];
    const a = this.bounds([me]), b = this.bounds([o]); return b[0] + b[2] >= a[0] + a[2] ? 'right' : 'left';
  },
  /* the shared edges, marked for good: "The pointer crosses here" */
  marks() {
    const M = $('#marks'), laps = this.laps(), k = this.sc; let html = '', said = false;
    if (S.link.options.edge !== false) laps.forEach((a, i) => laps.slice(i + 1).forEach(b => {
      for (const [side, x0, y0, x1, y1] of this.touches(a, b)) { const v = side === 'left' || side === 'right', x = x0 * k, y = y0 * k, w = (x1 - x0) * k, h = (y1 - y0) * k;
        html += `<i style="left:${x - (v ? 2 : 0)}px;top:${y - (v ? 0 : 2)}px;width:${v ? 4 : w}px;height:${v ? h : 4}px"></i>`;
        if (!said && (a.local || b.local)) { said = true; html += v ? `<span style="left:${x}px;top:${y + h + 10}px">The pointer crosses here</span>` : `<span class="mid" style="left:${x + w / 2}px;top:${y}px">The pointer crosses here</span>`; } } }));
    put(M, html);
  },
  bounds(laps) {
    let x0 = 1e9, y0 = 1e9, x1 = -1e9, y1 = -1e9;
    for (const l of laps) for (const r of l.rects) { x0 = Math.min(x0, r.r[0]); y0 = Math.min(y0, r.r[1]); x1 = Math.max(x1, r.r[2]); y1 = Math.max(y1, r.r[3]); }
    return x0 > x1 ? [0, 0, 16, 10] : [x0, y0, x1, y1];
  },
  /* chooses the scale and centre; animate=true springs the centre (re-centring after a drop) */
  fit(first) {
    const A = $('#arrange'); if (!A || !A.offsetWidth) return;
    const b = this.bounds(this.laps());
    const sc = Math.max(2, Math.min((A.offsetWidth - 56) / (b[2] - b[0]), (A.offsetHeight - 66) / (b[3] - b[1]), 30));      // the label sits below
    const resc = Math.abs(sc - this.sc) > .01; this.sc = sc;
    const cx = A.offsetWidth / 2 - (b[0] + b[2]) / 2 * sc, cy = A.offsetHeight / 2 - 12 - (b[1] + b[3]) / 2 * sc;
    if (!this.center) this.center = { x: new Spring(cx, 1, .45, v => { this.ox = v; this.place(); }), y: new Spring(cy, 1, .45, v => { this.oy = v; this.place(); }) };
    if (first || resc) { this.center.x.set(cx); this.center.y.set(cy); } else { this.center.x.to(cx); this.center.y.to(cy); }
    if (resc || first) this.render();
  },
  /* each laptop's place in px on the stage; peers have springs (x, y in px of plane offset) */
  pos(id) { const s = this.springs[id]; if (s && (s.x.raf || s.y.raf || this.drag?.id === id)) return { x: s.x.v, y: s.y.v }; const l = this.laps().find(q => q.id === id); const b = this.bounds([l]); return { x: b[0] * this.sc, y: b[1] * this.sc }; },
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
    const M = $('#marks'); M.style.transform = `translate(${this.ox}px,${this.oy}px)`;
    M.classList.toggle('off', !!this.drag || Object.values(this.springs).some(q => q.x.raf || q.y.raf));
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
      this.commit(id, n.s);
    };
    el.addEventListener('pointerup', up); el.addEventListener('pointercancel', up);
    el.addEventListener('keydown', e => {
      if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); Peer.open(id); return; }
      const want = { ArrowLeft: 'left', ArrowRight: 'right', ArrowUp: 'top', ArrowDown: 'bottom' }[e.key]; if (!want) return; e.preventDefault();
      const me = this.laps().find(l => l.local).rects.map(r => r.r), b = this.bounds([this.laps().find(l => l.id === id)]);
      const s = this.slots(id).filter(q => q.side === want && me.includes(q.o)).sort((p, q) => Math.hypot(p.x - b[0], p.y - b[1]) - Math.hypot(q.x - b[0], q.y - b[1]))[0]; if (!s) return;
      const sp = this.spring(id), p = this.pos(id); sp.x.set(p.x); sp.y.set(p.y); sp.x.d = sp.y.d = 1; sp.x.to(s.x * this.sc); sp.y.to(s.y * this.sc); this.commit(id, s);
    });
  },
  /* tell Python; it snaps and saves the same way, then sends the new arrangement */
  commit(id, s) { const l = this.laps().find(q => q.id === id), lb = this.bounds([l]); return api('link_move', id, l.ox + (s.x - lb[0]), l.oy + (s.y - lb[1])); },
};
addEventListener('resize', () => { placeIndicator(true); if (cur === 'laptops') Arr.fit(true); });

/* ================================================================ rendering each part of the state */
/* only when it differs: replacing the same rows again would replay their entrance and drop the focus */
const put = (el, html) => { if (el._html !== html) { el._html = html; el.innerHTML = html; } };
const R = {
  status() {
    const st = S.status; if (!$('#h-title')) return;
    Desk.render();
    const usb = $('#usbbtn');
    if (usb) { usb.disabled = st.usb !== 'ready'; usb.textContent = { noadb: 'USB needs adb', waiting: 'Allow on phone', off: 'Plug in the phone', ready: 'Pair over USB' }[st.usb] || 'Pair over USB'; }
    const addr = `${st.address} · port ${st.port} · away ${st.away}`; $('#addr') && ($('#addr').textContent = addr); $('#set-addr') && ($('#set-addr').textContent = addr + ` · SyncPad ${S.version}`);
    // phone screen page
    this.watching(); R.event();
  },
  watching() { MirrorPage.viewing(S.status.viewing ? S.status.phone || 'A phone' : ''); },
  event() {
    const e = $('#h-event'); if (!e) return; const u = S.update; let html = '';
    if (S.status.helper_old) html = 'The lock-screen helper is from another version. <b>Update it</b> (Windows asks first)';
    else if (u.state === 'ready') html = `SyncPad ${esc(u.latest)} is ready. <b>Restart and update</b>`;
    else if (u.state === 'available') html = `SyncPad ${esc(u.latest)} is out. <b>Get it</b>`;
    e.hidden = !html; e.innerHTML = html;
  },
  qr() { const img = $('#qr'); if (img && S.qr && img.src !== S.qr) { img.classList.remove('on'); img.onload = () => img.classList.add('on'); img.src = S.qr; } },
  devices() {
    const box = $('#devlist'); if (!box) return; Desk.render();
    put(box, S.devices.length ? S.devices.map((d, i) => `<div class="li enter" style="--i:${i}"><span class="dot ${d.live ? '' : 'off'}"></span><div><b>${esc(d.name)}</b><small>${d.live ? 'Connected' : esc(d.last || 'Paired')}${d.old ? ' · probably an old pairing of the same phone' : ''}${canText(d) ? `<span class="cans">${esc(canText(d))}</span>` : ''}</small></div>${d.can && d.can.control ? `<button class="btn sm" data-can="${esc(d.id)}" aria-label="Permissions for ${esc(d.name)}">Permissions</button>` : ''}<button class="btn sm danger" data-forget="${esc(d.id)}">Forget</button></div>`).join('')
      : '<div class="empty">No phone paired yet. Scan the code with SyncPad on the phone.</div>');
  },
  transfers() { Desk.transfers(); MirrorPage.files(S.transfers); },
  update() {
    const u = S.update; if (!$('#ver-line')) return;
    $('#ver-name').textContent = `SyncPad ${S.version}`; $('#ver-line').textContent = u.text || '';
    const down = u.state === 'downloading', bar = $('#ver-bar'); bar.hidden = !down;
    if (down) { const p = Math.round((u.share || 0) * 100); bar.firstElementChild.style.width = p + '%'; bar.setAttribute('aria-valuenow', p); }
    $('#set-sub').textContent = `SyncPad ${S.version} · ${down ? `Downloading ${u.latest}` : u.text || ''}`;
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
    $('#plrow').hidden = !(s.startpanel && s.phonelink);
  },
  link() {
    const L = S.link, P = L.peers, box = $('#peerlist'); if (!box) return;
    const o = L.options, edge = o.edge !== false, shared = P.filter(p => p.sharing !== false), map = shared.length > 0 && (L.arrangement || []).length > 1;
    $('#l-none').hidden = $('#l-needs').hidden = P.length > 0; $('#l-add').hidden = $('#l-share').hidden = !P.length;
    $('#l-sub').textContent = P.length ? 'Turn on what you want to do with each laptop.' : 'Two ways to use another laptop from this one. Pick one to start.';
    // one card per laptop; a card stays the same element, so nothing flickers and the focus stays
    const old = new Map([...box.children].map(e => [e.dataset.id, e]));
    P.forEach((p, i) => { let el = old.get(p.id); old.delete(p.id); if (!el) { el = document.createElement('article'); el.className = 'card peer'; el.dataset.id = p.id; el.innerHTML = PEER; } if (box.children[i] !== el) box.insertBefore(el, box.children[i] || null); peerCard(el, p, edge); });
    old.forEach(e => e.remove());
    // the map and the settings, only the ones that matter now
    $('#l-share').classList.toggle('alone', !map); $('#mapcard').hidden = !map; $$('[data-share-only]').forEach(e => { e.hidden = !map; }); $('#waitrow').hidden = !map || !edge;
    const many = shared.length > 1; $('#maptitle').textContent = many ? 'Where are the other laptops?' : 'Where is the other laptop?'; $('#mapsub').textContent = many ? 'Drag them to where they stand on your desk' : 'Drag it to where it stands on your desk';
    $('#lcross').checked = edge; $('#crosshelp').textContent = edge ? 'Move the pointer past the edge to change laptops' : 'Off: only with the keys below';
    const w = parseInt(o.wait) || 0; Ctl.wait(w < 20 ? '0 ms' : w < 80 ? '40 ms' : '120 ms');
    $('#waithelp').textContent = w < 20 ? 'As soon as the pointer touches the edge' : w < 80 ? 'After a short push against the edge' : 'After a longer push, so never by accident';
    if (map) { const at = s => shared.filter(p => Arr.side(p.id) === s), to = (s, word) => { const l = at(s); return l.length === 1 ? `Go to ${esc(l[0].name)}` : l.length ? `Go to the laptop ${word}` : ''; };
      let l = to('left', 'on the left'), r = to('right', 'on the right'); if (!l && !r) r = to('top', 'above') || to('bottom', 'below');
      const K = (...k) => `<span class="keys">${k.map(x => `<kbd>${x}</kbd>`).join('')}</span>`;
      put($('#keylist'), (l ? K('Ctrl', 'Alt', '←') + `<span>${l}</span>` : '') + (r ? K('Ctrl', 'Alt', '→') + `<span>${r}</span>` : '') + K('Scroll Lock') + '<span>Come back to this laptop</span>' + K('Ctrl', 'Alt', 'Esc') + '<span>Hold them to stop everything at once</span>'); }
    $('#lclip').checked = o.clipboard !== false; $('#lfiles').checked = o.files !== false;
    $('#filehelp').textContent = map && edge ? 'Drag a file across the edge, or copy and paste it' : 'Copy a file on one, paste it on the other';
    Cable.paint();
    if (map) { Arr.render(); if (cur === 'laptops' && !Arr.drag) Arr.fit(!Arr.shown); Arr.shown = cur === 'laptops'; } else Arr.shown = false;
    const ctl = P.find(p => p.status === 'control');
    $('#pill').classList.toggle('show', !!ctl); if (ctl) $('#pilltext').textContent = `Using ${ctl.name}`;
    Desk.render();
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
/* one paired laptop on the Laptops page */
const PEER = `<div class="who"><span class="fi">${svg('laptop')}</span><div><b data-nm></b><div class="st"><span data-chip></span><span data-conn></span><button class="lnk" data-connect hidden>Connect</button><button class="lnk" data-why hidden>Why?</button></div></div></div>
  <button class="act share" role="switch" data-share>${svg('mouse')}<span><b>Share mouse and keyboard</b><small data-sh></small></span><span class="track"><span class="knob"></span></span></button>
  <button class="act view" data-view>${svg('view')}<span><b data-vb></b><small data-vs></small></span></button>
  <button class="btn ghost sm opt" data-peer>Options</button><p class="tip" data-tip hidden></p>`;
function peerCard(el, p, edge) {
  const q = s => $(`[data-${s}]`, el), txt = (s, t) => { const e = q(s); if (e.textContent !== t) e.textContent = t; }, on = p.sharing !== false, live = up(p), side = Arr.side(p.id);
  txt('nm', p.name); put(q('chip'), chip(p.status)); txt('conn', connText(p)); q('connect').hidden = p.status !== 'offline'; q('why').hidden = p.status !== 'searching';
  const sh = q('share'); sh.classList.toggle('on', on); sh.setAttribute('aria-checked', on);
  txt('sh', !on ? 'Off' : p.status === 'control' ? 'Your mouse is on that laptop now' : !live ? 'On, as soon as it connects' : edge ? `On: cross at the ${side || 'shared'} edge` : `On: press Ctrl+Alt+${side === 'left' ? '←' : '→'}`);
  const v = q('view'); v.classList.toggle('on', !!p.viewing); v.disabled = !live && !p.viewing; txt('vb', p.viewing ? 'Close its window' : 'View and control'); txt('vs', p.viewing ? 'Its screen is open' : live ? 'Its screen in a window here' : 'When it is connected');
  q('peer').setAttribute('aria-label', `Options for ${p.name}`);
  const n = esc(p.name), tip = q('tip');
  const t = S.link.options.paused ? ['calm', 'Sharing is paused on this laptop.', '<button class="btn sm" data-resume>Resume</button>']
    : p.used_by ? ['calm', `<b>${n} is using this laptop now.</b> To stop it, hold Ctrl+Alt+Esc.`, '']
    : p.denied ? ['', `<b>${n} does not allow this yet.</b> On ${n}: open SyncPad, Laptops, Options, and turn on “Can control this laptop”. Then try again here.`, ''] : null;
  tip.hidden = !t; if (t) { tip.classList.toggle('calm', t[0] === 'calm'); put(tip, `${svg(t[0] ? 'laptop' : 'warn')}<span>${t[1]}</span>${t[2]}`); }
}

/* ================================================================ wiring the pages */
function wire() {
  // overview
  Desk.wire(); HubPage.wire(); Codes.wire();
  $('#h-event').addEventListener('click', () => api('event_click'));
  $$('[data-go]').forEach(b => b.addEventListener('click', () => go(b.dataset.go)));
  // phones
  $('#usbbtn').addEventListener('click', () => api('pair_usb'));
  $('#copybtn').addEventListener('click', () => api('copy_link'));
  $('#devlist').addEventListener('click', e => { const c = e.target.closest('[data-can]'); if (c) { Cans.open(c.dataset.can); return; } const b = e.target.closest('[data-forget]'); if (!b) return;
    if (!b.classList.contains('armed')) { b.classList.add('armed'); b.textContent = 'Sure?'; setTimeout(() => { b.classList.remove('armed'); b.textContent = 'Forget'; }, 3000); return; }
    api('forget_device', b.dataset.forget); });
  // laptops
  $('#l-add').addEventListener('click', () => Pair.open());
  $$('[data-setup]').forEach(b => b.addEventListener('click', () => Pair.open(b.dataset.setup)));
  $('#peerlist').addEventListener('click', e => {
    const b = e.target.closest('button'), id = e.target.closest('.peer')?.dataset.id, p = S.link.peers.find(q => q.id === id); if (!b || !p) return; const d = b.dataset;
    if ('share' in d) { p.sharing = p.sharing === false; R.link(); api('link_share', id, p.sharing); }
    else if ('view' in d) { if (p.viewing) api('link_view_close', id); else api('link_view', id, false); }
    else if ('why' in d) HubPage.why(id);
    else if ('connect' in d) api('link_connect', id); else if ('resume' in d) api('link_set_option', 'paused', false); else if ('peer' in d) Peer.open(id);
  });
  $('#cableline').addEventListener('click', e => { if (e.target.closest('[data-allow]')) Cable.allow(); else if (e.target.closest('[data-cables]')) Cable.open(); });
  const opt = (k, v) => { S.link.options[k] = v; R.link(); };
  Ctl.wait = seg($('#waitseg'), '40 ms', v => { opt('wait', v); api('link_set_option', 'wait', v); });
  $('#lcross').addEventListener('change', e => { opt('edge', e.target.checked); api('link_mode', { edge: e.target.checked }); });
  $('#lclip').addEventListener('change', e => { opt('clipboard', e.target.checked); api('link_set_option', 'clipboard', e.target.checked); });
  $('#lfiles').addEventListener('change', e => { opt('files', e.target.checked); api('link_set_option', 'files', e.target.checked); });
  $('#pillrel').addEventListener('click', () => api('link_release'));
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
  $('#ver-btn').addEventListener('click', () => api('version_click', S.update.state || ''));
  $('#speed-btn').addEventListener('click', () => api('speed_test')); $('#plbtn').addEventListener('click', () => api('start_settings'));

  // window controls
  $('#wmin').addEventListener('click', () => api('minimize'));
  $('#wmax').addEventListener('click', () => api('toggle_max').then(m => setMax(m)));
  $('#wclose').addEventListener('click', () => api('close'));
  $('#titlebar').addEventListener('dblclick', e => { if (!e.target.closest('button')) api('toggle_max').then(m => setMax(m)); });
  $('#nav').addEventListener('dblclick', e => { if (e.target === e.currentTarget || e.target.classList.contains('grow')) api('toggle_max').then(m => setMax(m)); });

  // keys
  document.addEventListener('keydown', e => {
    if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'k') { e.preventDefault(); if (!e.repeat && (Pal.open || !Sheet.isOpen)) Pal.show(!Pal.open); return; }
    if (Pal.open && !Sheet.isOpen) Pal.key(e);
    else if (e.key === 'Escape') { if (Sheet.isOpen) Sheet.close(); else more(false); return; }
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
          case 'devices': S.devices = d; R.devices(); Cans.look(); break;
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
          case 'clips': ClipsPage.state(d); break;
          case 'hub': HubPage.state(d); break;
          case 'codes': Codes.state(d); break;
          case 'code_new': Codes.share(d); break;
          case 'mirror': MirrorPage.state(d); break;
          case 'mirror_stats': MirrorPage.stats(d); break;
          case 'p2p': PhonesPage.state(d); break;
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
          case 'maximized': setMax(d); break;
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
    if (snap.p2p) PhonesPage.state(snap.p2p);
    if (snap.hub) HubPage.state(snap.hub);
    Codes.state(snap.codes || []);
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
{ // Nobody looks while another program is in use, but moving pictures would keep the graphics chip busy.
  let away = 0; const calm = on => document.documentElement.classList.toggle('away', on);
  window.addEventListener('blur', () => { clearTimeout(away); away = setTimeout(calm, 10000, true); });
  window.addEventListener('focus', () => { clearTimeout(away); calm(false); });
}
if (window.pywebview && window.pywebview.api) start(); else window.addEventListener('pywebviewready', start, { once: true });
