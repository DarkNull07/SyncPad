/* Overview's stage: each device in its own pane, and files dragged onto them. Uses app.js's helpers
   (S, api, svg, esc, put, up, connText, Spring), so nothing here runs before start(). */
'use strict';
const Desk = {
  was: null,                 // transfer id -> state, to see one finish
  /* every device files can go to: the phones that are here (or the last one that was), then the laptops */
  devs() {
    const phones = S.devices.filter(d => d.live), rest = phones.length ? phones : S.devices.slice(0, 1);
    const out = rest.map(d => ({ key: 'phone:' + d.id, id: d.id, kind: 'phone', name: d.name, live: d.live,
      status: d.live ? 'connected' : 'searching', meta: d.live ? d.via + HubPage.delay(d.id) + (S.status.viewing ? ' · viewing your screen' : '') : 'Open SyncPad on the phone' }));
    const laps = [...S.link.peers].sort((a, b) => up(b) - up(a));
    return out.concat(laps.map(p => ({ key: 'laptop:' + p.id, id: p.id, kind: 'laptop', name: p.name, live: up(p), status: p.status, meta: connText(p) })));
  },
  /* a phone takes files while it is away (they wait for it); a laptop has to be there */
  takes: d => d.live || d.kind === 'phone',

  render() {
    const box = $('#desk'); if (!box) return;
    const ds = this.devs(), here = ds.filter(d => d.live);
    $('#h-title').textContent = here.length > 1 ? `${here.length} connected` : here.length ? 'Connected' : ds.length ? 'Waiting for your devices' : 'Pair a device';
    $('#h-sub').textContent = here.length ? here.map(d => d.name).join(', ').replace(/, ([^,]*)$/, ' and $1') + (here.length > 1 ? ' are ready' : ' is ready') : ds.length ? 'Open SyncPad on them. They find this laptop by themselves.' : 'Use your phone or another laptop with this one.';
    const want = ds.map(d => ({ ...d }));
    if (!ds.some(d => d.kind === 'phone')) want.unshift({ key: 'none:phone', kind: 'phone', none: true, name: 'No phone yet', meta: 'Pairing takes a few seconds' });
    if (!ds.some(d => d.kind === 'laptop')) want.push({ key: 'none:laptop', kind: 'laptop', none: true, name: 'No laptop yet', meta: 'Use another laptop from this one' });
    const old = new Map([...box.children].map(e => [e.dataset.key, e]));
    want.forEach((d, i) => {
      let el = old.get(d.key); old.delete(d.key);
      if (!el) { el = document.createElement('section'); el.className = 'pane'; el.dataset.key = d.key; el.style.setProperty('--i', i); el.innerHTML = PANE(d); if (!d.none) el.dataset.drop = d.key; }
      if (box.children[i] !== el) box.insertBefore(el, box.children[i] || null);
      this.pane(el, d);
    });
    old.forEach(e => e.remove());
    HubPage.render(ds);
    put($('#dock'), ds.map(d => `<div class="dtile ${this.takes(d) ? '' : 'off'}" data-drop="${esc(d.key)}">${svg(d.kind)}<div><b>${esc(d.name)}</b><small>${d.live ? 'Drop to send' : d.kind === 'phone' ? 'Goes when it connects' : 'Not connected'}</small></div></div>`).join(''));
  },
  pane(el, d) {
    el.classList.toggle('none', !!d.none); el.classList.toggle('off', !d.none && !d.live);
    const q = s => $(`[data-${s}]`, el), txt = (n, t) => { if (n.textContent !== t) n.textContent = t; };
    txt(q('nm'), d.name); put(q('bat'), d.live ? HubPage.battery(d.id) : ''); put(q('chip'), d.none ? '' : chip(d.status));
    const act = S.transfers.filter(t => t.state === 'active' && this.owner(t) === d.id), size = act.reduce((n, t) => n + Math.max(0, t.size), 0), done = act.reduce((n, t) => n + t.done, 0);
    const p = act.length && size ? Math.min(1, done / size) : 0, t = act[0], going = act.length > 0;
    el.classList.toggle('in', going && !t.to_phone);
    q('dev').style.setProperty('--p', going ? Math.max(.03, p) : el.dataset.ok ? 1 : 0);
    txt(q('mt'), going ? (t.stalled ? 'Connection lost. It goes on by itself' : [act.length > 1 ? `${act.length} files` : t.name, t.rate, t.left].filter(Boolean).join(' · ')) : d.meta); q('mt').title = q('mt').textContent;
    const over = el.classList.contains('over');
    const lab = el.dataset.ok ? ['ok', svg('check')] : going && !over ? ['', size ? `<b>${Math.floor(p * 100)}%</b>` : svg(t.to_phone ? 'up' : 'down')] : over ? ['', (going ? '' : svg('down')) + `<span>${d.live ? 'Drop here' : 'Goes later'}</span>`] : ['', d.none ? svg('plus') : svg(d.kind === 'phone' ? 'mouse' : 'control')];
    const l = q('lab'); l.className = 'lab ' + lab[0]; put(l, lab[1]);
    const btn = (a, label, cls = '') => `<button class="btn sm ${cls}" data-act="${a}">${label}</button>`;
    put(q('acts'), d.none ? btn('pair', d.kind === 'phone' ? 'Pair a phone' : 'Add a laptop', 'go')
      : d.live ? btn('open', d.kind === 'phone' ? 'Phone screen' : 'View and control') + btn('send', 'Send files', 'go') : d.status === 'offline' ? btn('connect', 'Connect', 'go') : btn('why', 'Why not?') + btn('page', d.kind === 'phone' ? 'Phones' : 'Laptops'));
  },
  owner(t) { return t.dev || (t.laptop ? '' : (S.devices.find(d => d.live) || S.devices[0] || {}).id); },

  /* ---------- transfers, here and on the Files page */
  transfers() {
    const seen = new Map(S.transfers.map(t => [t.id, t.state]));
    if (this.was) for (const t of S.transfers) if (t.state === 'done' && this.was.has(t.id) && this.was.get(t.id) !== 'done') this.finished(this.owner(t));
    this.was = seen;
    this.rows($('#translist'), S.transfers, 'Files you send and receive show up here.<br>Drop files or folders on this window to send them.');
    const rec = $('#h-recent'); if (rec) { $('#h-recwrap').classList.toggle('empty', !S.transfers.length); $('#h-all').hidden = S.transfers.length < 4; this.rows(rec, S.transfers.slice(0, 3), ''); if (!S.transfers.length) put(rec, '<div class="rhint">Drop files or folders on a device to send them</div>'); }
    this.render();
  },
  rows(box, list, empty) {
    if (!box) return;
    if (!list.length) { box.dataset.sig = ''; if (empty) put(box, `<div class="empty">${empty}</div>`); return; }
    const sig = list.map(t => t.id + t.state).join();
    if (box.dataset.sig !== sig) {
      const had = new Set($$('[data-t]', box).map(e => e.dataset.t));
      box.dataset.sig = sig;
      box.innerHTML = list.map((t, i) => `<div class="li ${had.has(String(t.id)) ? '' : 'enter'}" style="--i:${Math.min(i, 8)}" data-t="${t.id}"><span class="fi ${t.state === 'failed' ? 'bad' : t.state === 'waiting' ? 'muted' : ''}">${svg(t.to_phone ? 'up' : 'down')}</span><div><b>${esc(t.name)}</b><small data-note></small><i class="bar" ${t.state === 'active' ? '' : 'hidden'}><i data-bar></i></i></div>${t.state === 'waiting' || t.state === 'active' ? `<button class="btn sm" data-rm>${t.state === 'active' ? 'Cancel' : 'Remove'}</button>` : t.state === 'done' && t.has_path ? '<button class="btn sm" data-open>Open</button>' : ''}</div>`).join('');
    }
    for (const t of list) {
      const row = box.querySelector(`[data-t="${t.id}"]`); if (!row) continue;
      const way = `${t.to_phone ? 'to' : 'from'} ${t.with}`, many = t.count > 1 ? `${t.count} files, ` : '';
      row.querySelector('[data-note]').textContent = t.state === 'active' ? (t.stalled ? `Connection lost at ${t.sdone}. It goes on by itself` : [t.size > 0 ? `${t.sdone} of ${t.ssize} ${way}` : `${t.sdone} ${way}`, t.rate, t.left].filter(Boolean).join(' · '))
        : t.state === 'waiting' ? (t.laptop ? `Waiting for ${t.with} to accept` : 'Waiting for the phone') : t.state === 'failed' ? `${t.note || 'Failed'}, ${way}` : `${many}${t.ssize} ${way}`;
      const bar = row.querySelector('[data-bar]'); bar.style.width = (t.size > 0 ? Math.min(100, t.done / t.size * 100) : 100) + '%'; bar.classList.toggle('live', t.state === 'active');
    }
  },
  click(e) {
    const b = e.target.closest('button'), id = e.target.closest('[data-t]')?.dataset.t; if (!b || !id) return;
    if ('rm' in b.dataset) api('remove_transfer', id); else if ('open' in b.dataset) api('open_transfer', id);
  },
  el(id) { return $$('#desk .pane, #dmap .mnode').find(p => p.dataset.key.endsWith(':' + id) && p.offsetParent); },
  finished(id) {
    const el = this.el(id); if (!el) return;
    el.dataset.ok = 1; this.burst(el); clearTimeout(el._ok);
    el._ok = setTimeout(() => { delete el.dataset.ok; this.render(); }, 1700);
  },
  burst(el) {
    if (RMq.matches || cur !== 'home') return;
    const b = $('.burst', el); b.animate([{ opacity: .9, transform: 'scale(.92)' }, { opacity: 0, transform: 'scale(1.35)' }], { duration: 650, easing: EASE });
  },

  wire() {
    $('#desk').addEventListener('click', e => {
      const b = e.target.closest('[data-act]'); if (!b) return; const [kind, id] = b.closest('.pane').dataset.key.split(':'), phone = kind === 'phone' || id === 'phone';
      switch (b.dataset.act) {
        case 'send': api('choose_files', `${kind}:${id}`); break;
        case 'open': if (phone) go('screen'); else api('link_view', id, false); break;
        case 'connect': api('link_connect', id); break;
        case 'why': HubPage.why(id); break;
        case 'pair': go(phone ? 'phones' : 'laptops'); if (!phone) Pair.open(); break;
        case 'page': go(phone ? 'phones' : 'laptops'); break;
      }
    });
    $('#h-recent').addEventListener('click', e => this.click(e)); $('#translist').addEventListener('click', e => this.click(e));
    Drag.wire();
  },
};
const PANE = d => `<div class="ptop"><span class="k">${d.kind === 'phone' ? 'Phone' : 'Laptop'}</span><span class="grow"></span><span data-bat></span><span data-chip></span></div>
 <div class="art"><div class="dev ${d.kind === 'phone' ? 'dphone' : 'dlap'}" data-dev><div class="scr"><i class="fill"></i><span class="lab" data-lab></span></div><i class="burst"></i></div></div>
 <div class="pbot"><div><div class="v" data-nm></div><div class="m" data-mt></div></div><div class="pacts" data-acts></div></div>`;

/* ================================================================ files dragged in from Explorer
   Python receives the paths themselves; the page only says which device they were dropped on. */
const Drag = {
  on: false, over: null, told: null, x: 0, y: 0, fan: null, sx: null, sy: null, dog: 0,
  files: e => [...(e.dataTransfer?.types || [])].includes('Files'),
  zone: e => e.target.closest?.('[data-drop]') || null,
  dev: z => z && Desk.devs().find(d => d.key === z.dataset.drop),

  start(e) {
    this.on = true; this.told = null; document.body.classList.add('dragging');
    this.x = e.clientX; this.y = e.clientY;
    const n = e.dataTransfer.items?.length || 1, few = Math.min(n, 3);
    const f = this.fan = document.createElement('div'); f.className = 'fan';
    f.innerHTML = Array.from({ length: few }, (_, i) => `<i class="fcard" style="--n:${i - (few - 1) / 2}">${svg('file')}</i>`).join('') + (n > 1 ? `<em>${n}</em>` : '');
    document.body.append(f);
    const place = () => { f.style.transform = `translate(${this.sx.v}px,${this.sy.v}px) rotate(${Math.max(-14, Math.min(14, this.sx.vel / 90))}deg)`; };
    this.sx = new Spring(e.clientX, .78, .24, place); this.sy = new Spring(e.clientY - 46, .78, .24, place); place();
  },
  move(e) {
    clearTimeout(this.dog); this.dog = setTimeout(() => this.end(), 1500);       // Explorer went away without saying so
    if (!this.on) this.start(e);
    this.x = e.clientX; this.y = e.clientY;
    const z = this.zone(e), d = this.dev(z), ok = !d || Desk.takes(d);
    e.dataTransfer.dropEffect = ok ? 'copy' : 'none';
    if (z !== this.over) this.hover(ok ? z : null);
    const to = z && ok ? z.dataset.drop : 'send';
    if (to !== this.told) { this.told = to; api('set_drop_target', to); }
    const dev = this.over && $('.dev', this.over); let tx = e.clientX, ty = e.clientY - 46;
    if (dev) {                                                                   // the files lean towards the device, the device towards the files
      const r = dev.getBoundingClientRect(), cx = r.left + r.width / 2, cy = r.top + r.height / 2;
      tx += (cx - tx) * .22; ty += (cy - ty) * .22;
      if (!RMq.matches) { dev.style.setProperty('--rx', Math.max(-14, Math.min(14, (e.clientX - cx) / 12)).toFixed(1)); dev.style.setProperty('--ry', Math.max(-10, Math.min(10, (cy - e.clientY) / 14)).toFixed(1)); }
    }
    else if (this.over?.classList.contains('dtile')) ty = this.over.getBoundingClientRect().top - 22;      // not over its name
    this.sx.to(tx); this.sy.to(ty);
    $('#dock').classList.toggle('on', cur !== 'home' && !!$('#dock').children.length);
  },
  hover(z) {
    const old = this.over; this.over = z;
    if (old) { old.classList.remove('over'); this.rest(old); }
    if (z) z.classList.add('over');
    Desk.render();
  },
  rest(z) { const dev = $('.dev', z); if (dev) dev.animate([{ transform: getComputedStyle(dev).transform }, { transform: 'none' }], { duration: RMq.matches ? 0 : 450, easing: 'cubic-bezier(.34,1.4,.64,1)' }).onfinish = () => {}; dev?.style.removeProperty('--rx'); dev?.style.removeProperty('--ry'); },
  end() {
    clearTimeout(this.dog); if (!this.on) return;
    this.on = false; document.body.classList.remove('dragging'); $('#dock').classList.remove('on');
    const f = this.fan; this.fan = null; this.sx.set(this.sx.v); this.sy.set(this.sy.v);
    if (f) { const a = f.animate([{ opacity: 1 }, { opacity: 0 }], { duration: 140, fill: 'forwards' }); a.onfinish = () => f.remove(); }
    this.hover(null);
  },
  drop(e) {
    const z = this.over, names = [...(e.dataTransfer?.files || [])].map(f => f.name);
    let into = z && ($('.dev', z) || z);
    if (!into) { const d = Desk.devs().find(q => q.live); into = d && cur === 'home' && $('.dev', Desk.el(d.id)); }
    const r = into && into.getBoundingClientRect(), x = this.sx ? this.sx.v : e.clientX, y = this.sy ? this.sy.v : e.clientY;
    this.end();
    if (r && names.length && !RMq.matches) this.fly(names, x, y, r.left + r.width / 2, r.top + r.height / 2, into);
  },
  icon(name) { const x = name.split('.').pop().toLowerCase(); return !name.includes('.') ? 'folder' : /^(jpe?g|png|gif|webp|heic|bmp)$/.test(x) ? 'img' : /^(mp4|mkv|mov|webm|avi)$/.test(x) ? 'video' : /^(mp3|wav|flac|m4a|ogg)$/.test(x) ? 'audio' : /^(zip|rar|7z)$/.test(x) ? 'zip' : 'file'; },
  /* each file arcs into the device, which gives a little as it lands */
  fly(names, x, y, tx, ty, into) {
    names.slice(0, 6).forEach((name, i) => {
      const c = document.createElement('i'); c.className = 'fcard fly'; c.innerHTML = svg(this.icon(name)); document.body.append(c);
      const side = i % 2 ? 1 : -1, bx = (x + tx) / 2 + side * (18 + i * 7), by = Math.min(y, ty) - 54 - i * 6, at = (px, py, s, rot) => `translate(${px - 23}px,${py - 29}px) rotate(${rot}deg) scale(${s})`;
      const steps = 14, frames = Array.from({ length: steps + 1 }, (_, k) => { const t = k / steps, u = 1 - t;
        return { transform: at(u * u * x + 2 * u * t * bx + t * t * tx, u * u * y + 2 * u * t * by + t * t * ty, 1 - .78 * t * t, side * 26 * Math.sin(t * Math.PI)), opacity: t > .9 ? 0 : 1 }; });
      const a = c.animate(frames, { duration: 520, delay: i * 60, easing: 'cubic-bezier(.45,.05,.55,.95)', fill: 'both' });
      a.onfinish = () => { c.remove(); into.isConnected && into.animate([{ scale: 1 }, { scale: 1.055, offset: .35 }, { scale: .985, offset: .7 }, { scale: 1 }], { duration: 300, easing: 'ease-out' }); };
    });
  },
  wire() {
    document.addEventListener('dragover', e => { e.preventDefault(); if (this.files(e)) this.move(e); });
    document.addEventListener('dragleave', e => { if (!e.relatedTarget) this.end(); });
    document.addEventListener('drop', e => { e.preventDefault(); this.drop(e); });
    addEventListener('blur', () => { if (!this.on) return; clearTimeout(this.dog); this.dog = setTimeout(() => this.end(), 1500); });
  },
};
