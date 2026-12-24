/* Devices at a glance: the map, battery and delay, quick actions, "Why?", the activity page and permissions that end.
   Python's side is hub.py. Uses app.js's helpers, so nothing here runs before start(). */
'use strict';
const HubPage = {
  d: { self: null, dev: {}, log: 0, actions: [], relay: [] },
  look: localStorage.getItem('syncpad-look') === 'map' ? 'map' : 'side',
  list: [], who: '', sheet: null,

  state(d) { const log = this.d.log; this.d = d; if (!$('#desk')) return; Desk.render(); if (d.log !== log && cur === 'activity') this.load(); },
  of(id) { return this.d.dev[id] || {}; },
  delay(id) { const r = this.of(id).rtt; return r == null ? '' : ` · ${Math.max(1, r)} ms`; },
  battery(id) {
    const h = id === 'self' ? this.d.self || {} : this.of(id); if (h.battery == null) return '';
    const low = h.battery <= 20 && !h.charging;
    return `<span class="bat${low ? ' low' : ''}${h.charging ? ' chg' : ''}" title="${h.battery}%${h.charging ? ', charging' : ''}"><i style="--b:${h.battery / 100}"></i>${h.charging ? '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M13 3 5 14h6l-1 7 8-11h-6z"/></svg>' : ''}${h.battery}%<span class="vh">${h.charging ? ' charging' : ' battery'}</span></span>`;
  },

  /* ---------- Overview: side by side or as a map */
  render(ds) {
    const map = $('#dmap'); if (!map) return;
    const on = this.look === 'map' && ds.length > 0;
    $('#h-look').hidden = !ds.length; $('#desk').hidden = on; map.hidden = !on;
    if (on) this.map(map, ds);
    this.quick();
  },
  /* phones to the left, laptops to the right (or where they stand on the desk), this laptop in the middle */
  spots(ds) {
    const L = [], R = [];
    for (const d of ds) (d.kind === 'phone' ? L : Arr.side(d.id) === 'left' ? L : R).push(d);
    if (!L.length && R.length > 2) L.push(R.pop()); if (!R.length && L.length > 2) R.push(L.pop());
    const col = (a, x) => a.map((d, i) => ({ d, x, y: (i + .5) / a.length }));
    return [...col(L, .14), ...col(R, .86)];
  },
  map(box, ds) {
    if (!box.firstChild) box.innerHTML = '<svg class="wires" aria-hidden="true"></svg><div class="mme"><div class="dev dlap"><div class="scr"></div></div><b>This laptop</b><span data-self></span></div><div class="mnodes"></div>';
    const spots = this.spots(ds), most = Math.max(...[.14, .86].map(x => spots.filter(q => q.x === x).length));
    box.style.minHeight = most * 165 + 'px';
    const W = box.clientWidth || 900, H = box.clientHeight || 360, cx = W / 2, cy = H / 2 - 8;
    put($('[data-self]', box), this.battery('self'));
    const wires = [], tags = [];
    for (const { d, x, y } of spots) {
      const px = x * W, py = y * H - 6, side = px < cx ? -1 : 1, x0 = cx + side * 74, x1 = px - side * 62, mid = (x0 + x1) / 2;
      const t = S.transfers.filter(q => q.state === 'active' && Desk.owner(q) === d.id), way = this.way(d);
      const path = `M${x0} ${cy}C${mid} ${cy} ${mid} ${py} ${x1} ${py}`;
      wires.push(`<path class="wire ${d.live ? way.k : 'away'}" d="${path}"/>`);
      if (t.length) wires.push(`<path class="wire flow ${t[0].to_phone ? '' : 'back'}" d="${path}"/>`);
      const words = !d.live ? '' : t.length && t[0].rate ? t[0].rate : [way.t, this.of(d.id).rtt != null ? `${Math.max(1, this.of(d.id).rtt)} ms` : ''].filter(Boolean).join(' · ');
      if (words) tags.push(`<span class="mtag${this.d.relay.includes(d.id) ? ' slow' : ''}" style="left:${mid}px;top:${(cy + py) / 2}px">${esc(words)}</span>`);
    }
    put($('.wires', box), wires.join('')); $('.wires', box).setAttribute('viewBox', `0 0 ${W} ${H}`);
    const nodes = $('.mnodes', box), old = new Map([...nodes.querySelectorAll('.mnode')].map(e => [e.dataset.key, e]));
    let tagBox = $('.mtags', nodes); if (!tagBox) { tagBox = document.createElement('div'); tagBox.className = 'mtags'; nodes.append(tagBox); } put(tagBox, tags.join(''));
    for (const { d, x, y } of spots) {
      let el = old.get(d.key); old.delete(d.key);
      if (!el) { el = document.createElement('button'); el.className = 'mnode'; el.dataset.key = el.dataset.drop = d.key; nodes.append(el);
        el.innerHTML = `<div class="dev ${d.kind === 'phone' ? 'dphone' : 'dlap'}"><div class="scr"><i class="fill"></i><span class="lab"></span></div><i class="burst"></i></div><b></b><small></small>`; }
      el.style.left = x * 100 + '%'; el.style.top = `calc(${y * 100}% + 4px)`; el.classList.toggle('off', !d.live);
      const t = S.transfers.filter(q => q.state === 'active' && Desk.owner(q) === d.id), size = t.reduce((n, q) => n + Math.max(0, q.size), 0), p = size ? t.reduce((n, q) => n + q.done, 0) / size : 0;
      $('.dev', el).style.setProperty('--p', t.length ? Math.max(.03, p) : el.dataset.ok ? 1 : 0);
      put($('.lab', el), t.length && size ? `<b>${Math.floor(p * 100)}%</b>` : svg(d.kind === 'phone' ? 'phone' : 'laptop'));
      put(el.children[1], esc(d.name));
      put(el.children[2], d.live ? this.battery(d.id) || 'Connected' : d.status === 'offline' ? 'Disconnected' : 'Looking for it');
      el.setAttribute('aria-label', `${d.name}, ${d.live ? 'connected' : 'not connected'}. ${d.live ? 'Open' : 'See why'}`);
    }
    old.forEach(e => e.remove());
  },
  way(d) {
    const v = d.kind === 'phone' ? (d.meta || '').split(' · ')[0] : VIA[(S.link.peers.find(p => p.id === d.id) || {}).via] || '';
    return { t: v + (this.d.relay.includes(d.id) ? ' (relay)' : ''), k: /USB|Cable/.test(v) ? 'cable' : /Internet/.test(v) ? 'net' : 'air' };
  },

  /* ---------- quick actions */
  ACTS: {
    send: ['up', 'Send files', () => api('choose_files', 'send')],
    clip: ['clip', 'Clipboard history', () => go('clip')],
    view: ['view', 'View a laptop', () => { const p = S.link.peers.filter(up); if (p.length === 1) api('link_view', p[0].id, false); else { go('laptops'); if (!p.length) toast('No laptop is connected'); } }],
    screen: ['screen', 'Phone screen', () => go('screen')],
    folder: ['folder', 'Received files', () => api('open_folder')],
    speed: ['speed', 'Internet speed', () => { go('settings'); api('speed_test'); }],
    pause: ['mouse', 'Pause sharing', () => api('link_set_option', 'paused', !S.link.options.paused)],
    p2p: ['p2p', 'Phone to phone', () => go('p2p')],
    code: ['qr', 'Send with a code', () => { go('files'); Codes.pick(false); }],
  },
  quick() {
    const name = k => k === 'pause' && S.link.options.paused ? 'Resume sharing' : this.ACTS[k][1];
    put($('#quick'), this.d.actions.filter(k => this.ACTS[k]).map(k => `<button class="qa" data-qa="${k}">${svg(this.ACTS[k][0])}<span>${name(k)}</span></button>`).join('')
      + `<button class="qa edit" data-qa-edit aria-label="Choose quick actions" title="Choose quick actions">${svg('plus')}${this.d.actions.length ? '' : '<span>Quick actions</span>'}</button>`);
  },
  edit() {
    const on = new Set(this.d.actions);
    const box = Sheet.open(`${closeX}<div class="step"><h2>Quick actions</h2><p class="sub">Up to six, on your Overview.</p><div class="perms">${Object.entries(this.ACTS).map(([k, a]) => switchHtml(k, a[1], '', on.has(k))).join('')}</div><div class="acts"><button class="btn primary" data-close>Done</button></div></div>`);
    box.querySelector('.perms').addEventListener('change', e => {
      const k = e.target.dataset.perm; if (e.target.checked && on.size >= 6) { e.target.checked = false; toast('Six is the most. Turn one off first'); return; }
      e.target.checked ? on.add(k) : on.delete(k); this.d.actions = [...on]; this.quick(); api('hub_actions', [...on]);
    });
  },

  /* ---------- why is it not connecting? */
  async why(id) {
    const r = await api('hub_diagnose', id); if (!r) return;
    Sheet.open('', () => { this.sheet = null; }); this.sheet = id; this.checks(r);
  },
  checks(r, busy) {
    const first = r.checks.find(c => c.state === 'bad' && c.fix), word = { ok: 'Fine', bad: 'Problem', unknown: 'Not known' };
    const box = Sheet.step(`${closeX}<h2>${r.ok ? `${esc(r.name)} is connected` : `Why ${esc(r.name)} is not connected`}</h2>${first ? `<p class="fixit"><b>Try this first</b>${esc(first.fix)}</p>` : ''}
      <ul class="checks">${r.checks.map((c, i) => `<li class="${c.state}" style="--i:${i}"><span class="ci" role="img" aria-label="${word[c.state]}">${c.state === 'unknown' ? '?' : svg(c.state === 'ok' ? 'check' : 'x')}</span><div><b>${esc(c.title)}</b>${c.text ? `<small>${esc(c.text)}</small>` : ''}${c.fix && c !== first ? `<small class="fx">${esc(c.fix)}</small>` : ''}</div></li>`).join('')}</ul>
      <div class="acts"><button class="btn" data-copyrep>Copy report</button><button class="btn primary" data-recheck ${busy ? 'disabled' : ''}>${busy ? 'Checking…' : 'Check again'}</button></div>`);
    box.querySelector('[data-copyrep]').addEventListener('click', async () => toast(await api('hub_report', r.id) ? 'Copied. It holds no addresses or keys' : 'Could not copy', 'ok'));
    box.querySelector('[data-recheck]').addEventListener('click', async () => {
      this.checks(r, true); await api('hub_diagnose', r.id, true); await new Promise(f => setTimeout(f, 4000));      // as long as the tries take
      if (this.sheet !== r.id) return; const n = await api('hub_diagnose', r.id); if (n && this.sheet === r.id) this.checks(n);
    });
  },

  /* ---------- permissions that end */
  leaseHtml(p) {
    return `<div class="lease"><b id="ls-h">For how long</b><div class="seg small" role="radiogroup" aria-labelledby="ls-h"><span class="thumb"></span><button role="radio" data-v="always">Always</button><button role="radio" data-v="session">This session</button><button role="radio" data-v="hour">1 hour</button></div><small data-lease></small></div>`;
  },
  leaseWire(box, p) {
    const l = this.of(p.id).lease || { how: 'always' }, note = box.querySelector('[data-lease]');
    const say = (how, mins) => { note.textContent = how === 'always' ? 'Until you change it' : (how === 'session' ? 'Until it disconnects or SyncPad closes.' : `${mins ? `${mins} more min` : 'For 1 hour'}, or until SyncPad closes.`) + ' Then control turns off and files ask again.'; };
    say(l.how, l.mins);
    seg(box.querySelector('.lease .seg'), l.how, async v => { say(v); if (await api('hub_lease', p.id, v) === false) toast('Could not change that', 'warn'); });
  },

  /* ---------- the activity page */
  ICON: { on: 'link', off: 'x', file: 'files', bad: 'warn', use: 'view', perm: 'control' },
  async load() { this.list = await api('hub_activity') || []; this.paint(); },
  paint() {
    const names = new Map(); for (const e of this.list) if (e.dev && !names.has(e.dev)) names.set(e.dev, e.name || 'A device');
    if (!names.has(this.who)) this.who = '';
    put($('#ac-dev'), `<option value="">All devices</option>` + [...names].map(([k, n]) => `<option value="${esc(k)}">${esc(n)}</option>`).join('')); $('#ac-dev').value = this.who;
    const list = this.list.filter(e => !this.who || e.dev === this.who), day = t => new Date(t * 1000).toDateString(), today = new Date().toDateString(), yest = new Date(Date.now() - 864e5).toDateString();
    let html = '', was = '';
    for (const e of list) {
      const d = day(e.at); if (d !== was) { html += `${was ? '</div>' : ''}<div class="k sect">${d === today ? 'Today' : d === yest ? 'Yesterday' : esc(new Date(e.at * 1000).toLocaleDateString(undefined, { weekday: 'long', day: 'numeric', month: 'long' }))}</div><div class="alist">`; was = d; }
      html += `<div class="arow ${esc(e.kind)}"><time>${new Date(e.at * 1000).toLocaleTimeString(undefined, { hour: '2-digit', minute: '2-digit' })}</time><span class="ai">${svg(this.ICON[e.kind] || 'clock')}</span><span>${e.name ? `<b>${esc(e.name)}</b> ` : ''}${esc(e.text)}</span></div>`;
    }
    put($('#ac-list'), html ? html + '</div>' : '<div class="empty">Nothing yet. Connections, files and who used this laptop show up here.</div>');
    $('#ac-clear').hidden = !this.list.length;
  },

  wire() {
    Object.assign(I, { clock: '<circle cx="12" cy="12" r="9"/><path d="M12 7v5l3.5 2"/>' });
    $$('[data-goto=activity] .mi').forEach(e => { e.innerHTML = svg('clock'); });
    seg($('#h-look'), this.look, v => { this.look = v; localStorage.setItem('syncpad-look', v); Desk.render(); });
    $('#quick').addEventListener('click', e => { const b = e.target.closest('button'); if (!b) return; if ('qaEdit' in b.dataset) this.edit(); else this.ACTS[b.dataset.qa][2](); });
    $('#dmap').addEventListener('click', e => { const n = e.target.closest('.mnode'); if (!n) return; const [kind, id] = n.dataset.key.split(':');
      if (n.classList.contains('off')) this.why(id); else if (kind === 'laptop') Peer.open(id); else go('screen'); });
    new ResizeObserver(() => { if (cur === 'home' && this.look === 'map') Desk.render(); }).observe($('#dmap'));
    $('#ac-dev').addEventListener('change', e => { this.who = e.target.value; this.paint(); });
    const c = $('#ac-clear'); c.addEventListener('click', async () => {
      if (!c.classList.contains('armed')) { c.classList.add('armed'); c.textContent = 'Clear all?'; setTimeout(() => { c.classList.remove('armed'); c.textContent = 'Clear'; }, 3000); return; }
      if (await api('hub_clear')) this.load(); });
  },
};
