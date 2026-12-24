/* SyncPad window · the "Phone screen" section: the phone's screen as live video, with touch and keys going back.
   MirrorPage.mount(el, {api, toast, svg, esc}), unmount(), state(d), stats(d). state and stats may come at any time.
   The picture comes over a WebSocket of its own (H.264, Annex B) and is decoded by the graphics chip.
   While it is live the phone is the page: a chip in the corner, one slim bar beside it, and everything else only when asked for or needed. */
'use strict';
window.MirrorPage = (() => {
  const reduced = matchMedia('(prefers-reduced-motion: reduce)');
  const EASE_OUT = 'cubic-bezier(.23,1,.32,1)';
  const ICONS = {
    back: '<path d="M15 5l-7 7 7 7"/>', home: '<circle cx="12" cy="12" r="7"/>', recents: '<rect x="5.5" y="5.5" width="13" height="13" rx="2.5"/>',
    bell: '<path d="M6 9a6 6 0 1 1 12 0c0 6 2.5 7 2.5 7h-17S6 15 6 9"/><path d="M10 20a2.2 2.2 0 0 0 4 0"/>',
    expand: '<path d="M14 4h6v6M20 4l-7 7M10 20H4v-6M4 20l7-7"/>', shrink: '<path d="M20 10h-6V4M14 10l7-7M4 14h6v6M10 14l-7 7"/>',
    stop: '<rect x="6" y="6" width="12" height="12" rx="2.5"/>', phone: '<rect x="7" y="2.5" width="10" height="19" rx="2.5"/><path d="M11 18.5h2"/>',
    lock: '<rect x="5" y="11" width="14" height="9" rx="2.5"/><path d="M8 11V8a4 4 0 0 1 8 0v3"/>', up: '<path d="M12 19V5m0 0-6 6m6-6 6 6"/>',
    eye: '<path d="M2.5 12S6 5.5 12 5.5 21.5 12 21.5 12 18 18.5 12 18.5 2.5 12 2.5 12z"/><circle cx="12" cy="12" r="2.8"/>',
    camera: '<path d="M4 8.5A1.5 1.5 0 0 1 5.5 7H8l1.6-2.5h4.8L16 7h2.5A1.5 1.5 0 0 1 20 8.5v9a1.5 1.5 0 0 1-1.5 1.5h-13A1.5 1.5 0 0 1 4 17.5z"/><circle cx="12" cy="13" r="3.3"/>',
    more: '<g fill="currentColor" stroke="none"><circle cx="5.5" cy="12" r="1.7"/><circle cx="12" cy="12" r="1.7"/><circle cx="18.5" cy="12" r="1.7"/></g>',
    down: '<path d="M12 5v14m0 0-6-6m6 6 6-6"/>', x: '<path d="M6 6l12 12M18 6 6 18"/>', check: '<path d="m5 12.5 4.5 4.5L19 7.5"/>', cable: '<path d="M9 3v5M15 3v5M6 8h12v3a6 6 0 0 1-12 0zM12 17v4"/>',
    folder: '<path d="M3 7a2 2 0 0 1 2-2h4l2 2h8a2 2 0 0 1 2 2v8a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2z"/>', hand: '<path d="M5 3v15l4-3.6 2.6 6 2.6-1.1-2.6-5.9H17z"/>',
    keys: '<rect x="2.5" y="6" width="19" height="12" rx="2.5"/><path d="M6.5 10h.01M10.2 10h.01M13.8 10h.01M17.5 10h.01M8 14h8"/>', sound: '<path d="M11.5 5L7 9H3.5v6H7l4.5 4z"/><path d="M15.5 9a4 4 0 0 1 0 6M18.5 6.5a8 8 0 0 1 0 11"/>', dark: '<circle cx="12" cy="12" r="8.5"/><path d="M6 18 18 6"/>',
  };
  const icon = n => `<svg viewBox="0 0 24 24" aria-hidden="true">${ICONS[n]}</svg>`;
  const clamp = (v, a, b) => Math.max(a, Math.min(b, v));

  let D = { state: 'none', name: '', via: '', why: '', w: 0, h: 0, control: '', locked: false, ws: null };   // the newest state
  let ST = {};                      // the newest numbers
  let H = null;                     // helpers given to mount
  let U = null;                     // the page while it is mounted
  let geo = { w: 9, h: 20 };        // the picture's shape
  let noVideo = typeof VideoDecoder === 'undefined';
  let expanded = false;
  let viewer = '';                  // the phone that is looking at this laptop's screen
  let tipsDone = false, offered = false;      // the short hints were seen; the way to control was shown by itself once
  const sound = window.PhoneSound.ui({ save: c => H && H.api('mirror_sound', c), send: m => send(m), changed: () => say() });

  /* ================================================================ the picture: socket, decoder, canvas */
  const HEAD = 15, PREFS = ['prefer-hardware', 'no-preference', 'prefer-software'];
  let pref = 0;                     // which of PREFS; goes on when one keeps failing
  let P = null;                     // the running session

  function join(ws) {
    if (P && P.id === ws.port + '/' + ws.key) return;
    leave();
    const p = P = { id: ws.port + '/' + ws.key, sock: null, dec: null, cfg: '', cfgFull: null, picking: 0, hold: [], last: 0, needKey: true, inflight: new Map(),
      outs: 0, errs: [], syncAt: 0, syncTimer: 0, frame: null, drawn: 0, counted: 0, fps: 0, ended: false, paused: null, tick: 0 };
    const s = p.sock = new WebSocket(`ws://127.0.0.1:${ws.port}/${ws.key}`);
    s.binaryType = 'arraybuffer';
    s.onopen = () => { if (p === P) { p.paused = null; watchPause(); sound.joined(); } };
    s.onmessage = e => { if (p !== P) return; if (typeof e.data === 'string') told(e.data); else if (new Uint8Array(e.data, 0, 1)[0] === 0x15) sound.packet(e.data); else picture(p, e.data); };
    s.onclose = () => { if (p !== P) return; p.ended = true; sound.left(); clearTimeout(p.syncTimer); setTimeout(() => { if (p === P) render(); }, 1200); };
    p.tick = setInterval(() => everySecond(p), 1000);
  }
  function leave() {
    const p = P; if (!p) return;
    P = null; sound.left(); release(); clearInterval(p.tick); clearTimeout(p.syncTimer);
    p.frame?.close(); p.frame = null;
    if (p.dec && p.dec.state !== 'closed') p.dec.close();
    try { p.sock.close(); } catch (e) {}
    if (U) { U.pic = U.black = false; U.blackAt = 0; U.shoot = null; U.root.classList.remove('lit'); U.ctx.clearRect(0, 0, U.canvas.width, U.canvas.height); }
  }
  const send = m => { if (P && P.sock.readyState === 1) P.sock.send(JSON.stringify(m)); };
  function told(text) {
    let m; try { m = JSON.parse(text); } catch (e) { return; }
    // The new shape is taken up together with its first picture, unless there is no picture yet.
    if (m.t === 'geom') { release(); if (!U || !U.pic) shape(m.w, m.h, false); }
  }
  function everySecond(p) {
    p.fps = p.drawn - p.counted; p.counted = p.drawn;
    const oldest = p.inflight.values().next().value, now = performance.now();
    if (oldest && ((p.inflight.size > 2 && now - oldest > 1500) || (!p.outs && now - oldest > 2500))) failed(p);     // a decoder that went silent
    sound.second(); line(); around(p);
  }

  /* asks for a whole picture, at most once a second and for as long as one is needed */
  function sync(p = P) {
    if (!p || p !== P || p.ended || p.paused) return;
    const wait = p.syncAt + 1000 - performance.now(); clearTimeout(p.syncTimer);
    if (wait > 0) { p.syncTimer = setTimeout(() => p.needKey && sync(p), wait + 5); return; }
    p.syncAt = performance.now(); send({ t: 'sync' });
    p.syncTimer = setTimeout(() => p.needKey && sync(p), 1005);
  }

  /* "avc1.640033" from the header inside a key picture */
  function codecOf(d) {
    for (let i = 0, end = Math.min(d.length - 7, 400); i < end; i++)
      if (!d[i] && !d[i + 1] && d[i + 2] === 1 && (d[i + 3] & 31) === 7) return 'avc1.' + [d[i + 4], d[i + 5], d[i + 6]].map(b => b.toString(16).padStart(2, '0')).join('').toUpperCase();
    return '';
  }

  function picture(p, buf) {
    if (buf.byteLength < HEAD) return;
    const v = new DataView(buf); if (v.getUint8(0) !== 0x11) return;
    const flags = v.getUint8(1), n = v.getUint32(2);
    if (flags & 8) return;                    // only says it is still there
    const w = v.getUint16(10), h = v.getUint16(12), key = !!(flags & 1), data = new Uint8Array(buf, HEAD);
    // A picture let go of is acknowledged too: the phone sends nothing, not even a key, while it waits for one.
    const skip = () => { p.needKey = true; send({ t: 'ack', n }); sync(p); };
    const gap = p.last && n !== p.last + 1; p.last = n;
    if (p.paused || noVideo) { p.needKey = true; send({ t: 'ack', n }); return; }
    if (!key && (p.needKey || gap)) return skip();
    const chunk = new EncodedVideoChunk({ type: key ? 'key' : 'delta', timestamp: n * 1000, data });
    if (p.picking) { if (key) p.hold = []; if (p.hold.length > 20) { p.hold = []; return skip(); } p.hold.push(chunk); return; }
    if (p.dec && p.dec.decodeQueueSize > 2) {
      if (!key) return skip();
      restart(p);                   // a fresh start is at hand: what is still queued is old
    }
    if (key) {
      p.needKey = false;
      const codec = codecOf(data) || (p.cfgFull && p.cfgFull.codec) || 'avc1.640033', cfg = `${codec} ${w}x${h} ${pref}`;
      if (!p.dec || p.dec.state !== 'configured' || p.cfg !== cfg) { p.hold = [chunk]; choose(p, codec, w, h); return; }
    }
    decode(p, chunk);
  }
  async function choose(p, codec, w, h) {
    const turn = ++p.picking; let found = null, i = pref;
    for (; i < PREFS.length && !found; i++) {
      const c = { codec, codedWidth: w, codedHeight: h, optimizeForLatency: true, hardwareAcceleration: PREFS[i] };
      try { if ((await VideoDecoder.isConfigSupported(c)).supported) found = c; } catch (e) {}
      if (p !== P || turn !== p.picking) return;
    }
    p.picking = 0;
    const chunks = p.hold; p.hold = [];
    if (!found) { noVideo = true; render(); return; }
    pref = i - 1; p.cfg = `${codec} ${w}x${h} ${pref}`; p.cfgFull = found;
    if (!p.dec || p.dec.state === 'closed') make(p); else if (p.dec.state === 'configured') p.dec.configure(found);
    for (const c of chunks) decode(p, c);
  }
  function make(p) {
    p.outs = 0; p.inflight.clear();
    const d = p.dec = new VideoDecoder({
      output: f => {
        if (p !== P || p.dec !== d) { f.close(); return; }
        const n = Math.round(f.timestamp / 1000); p.outs++;
        for (const k of p.inflight.keys()) { if (k > n) break; p.inflight.delete(k); }
        send({ t: 'ack', n });
        if (p.paused || !U) { f.close(); return; }
        p.frame?.close(); p.frame = f;
        if (!U.raf) U.raf = requestAnimationFrame(draw);
      },
      error: e => { if (p === P && p.dec === d) { console.warn('phone screen:', e.message); failed(p); } },
    });
    d.configure(p.cfgFull);
  }
  function restart(p) { p.inflight.clear(); try { p.dec.reset(); p.dec.configure(p.cfgFull); } catch (e) { p.dec = null; } }
  function decode(p, chunk) {
    p.inflight.set(Math.round(chunk.timestamp / 1000), performance.now());
    try { p.dec.decode(chunk); } catch (e) { failed(p); }
  }
  function failed(p) {
    const d = p.dec, now = performance.now(); p.dec = null; p.cfg = ''; p.inflight.clear(); p.needKey = true;
    if (d && d.state !== 'closed') try { d.close(); } catch (e) {}
    p.errs = p.errs.filter(t => now - t < 15000); p.errs.push(now);
    if (p.errs.length > 2 && pref < PREFS.length - 1) { pref++; p.errs = []; }
    sync(p);
  }

  function draw() {
    if (!U) return;
    U.raf = 0; const p = P, f = p && p.frame; if (!f) return;
    p.frame = null;
    const w = f.displayWidth, h = f.displayHeight;
    if (!U.pic || Math.abs(w * geo.h / (h * geo.w) - 1) > .02) shape(w, h, U.pic);
    if (U.vw !== w || U.vh !== h) { U.vw = w; U.vh = h; sharpen(false); }
    U.ctx.drawImage(f, 0, 0, U.canvas.width, U.canvas.height);
    if (U.shoot) U.shoot(f);
    f.close(); p.drawn++; U.drawnAt = performance.now();
    if (!U.pic) { U.pic = true; render(); }
  }
  /* Twice the dots that are seen, at most what the phone sends: small text shrunk in two steps stays readable.
     What is on it stays until the next picture. */
  function sharpen(keep) {
    const c = U.canvas, vw = U.vw || geo.w, vh = U.vh || geo.h, k = Math.min(1, 2 * U.sw * devicePixelRatio / vw);
    const w = Math.max(1, Math.round(vw * k)), h = Math.max(1, Math.round(vh * k));
    if (c.width === w && c.height === h) return;
    // The phone sends a smaller picture for a while: it is drawn larger. A new size would empty the canvas, seen as a black flash.
    if (!keep && U.pic && w < c.width && Math.abs(w * c.height / (h * c.width) - 1) < .02) return;
    let old = null;
    if (keep && U.pic) { old = document.createElement('canvas'); old.width = c.width; old.height = c.height; old.getContext('2d').drawImage(c, 0, 0); }
    c.width = w; c.height = h; U.ctx.imageSmoothingQuality = 'medium';
    if (!old) return;
    U.ctx.drawImage(old, 0, 0, w, h);
    const at = performance.now(); clearTimeout(U.again);      // a still phone sends nothing by itself
    U.again = setTimeout(() => { if (U && U.drawnAt < at) sync(); }, 400);
  }

  /* ---------- not looked at: the phone need not send */
  const seen = () => !!U && !document.hidden && (!U.page || U.page.classList.contains('show'));
  function watchPause() {
    const p = P, v = !seen();
    if (v) release();
    sound.seen(!v);
    if (!p || p.paused === v || p.sock.readyState !== 1) return;
    const first = p.paused === null; p.paused = v;
    if (!first || v) send({ t: 'pause', v });
    if (v) { p.frame?.close(); p.frame = null; clearTimeout(p.syncTimer); } else if (!first) { p.needKey = true; sync(p); }
  }

  /* ================================================================ size and shape */
  function shape(w, h, turn) {
    if (!w || !h) return;
    const flips = (w > h) !== (geo.w > geo.h);
    const same = Math.abs(w * geo.h / (h * geo.w) - 1) < .001;
    geo = { w, h }; if (same || !U) return;
    release(); moving(() => fit(), turn && flips ? (w > h ? -90 : 90) : 0);
  }
  /* runs change(), and lets the frame travel from where it was */
  function moving(change, deg = 0) {
    const f = U.frame, a = f.getBoundingClientRect(); change();
    const b = f.getBoundingClientRect();
    if (reduced.matches || !a.width || !b.width || !f.animate) return;
    const x = a.left + a.width / 2 - b.left - b.width / 2, y = a.top + a.height / 2 - b.top - b.height / 2;
    if (!deg && Math.abs(x) + Math.abs(y) + Math.abs(a.width - b.width) < 1) return;
    const s = deg ? `rotate(${deg}deg) scale(${a.width / b.height})` : `scale(${a.width / b.width},${a.height / b.height})`;
    U.anim?.cancel(); U.anim = f.animate([{ transform: `translate(${x}px,${y}px) ${s}` }, { transform: 'none' }], { duration: deg ? 360 : 300, easing: EASE_OUT });
  }
  /* The phone goes in the middle, as large as fits. The bar stands beside it or lies below it, whichever leaves the picture larger,
     and only what would lie under the chip in the corner costs room at the top. */
  function fit() {
    if (!U) return;
    // While there is no picture the words stand on the left and the phone, in its natural size, on the right.
    const idle = !live() && U.root.clientWidth >= 740; U.root.classList.toggle('idle', idle);
    const home = idle ? U.root : U.screen; if (U.over.parentNode !== home) { const had = U.over.contains(document.activeElement); home === U.root ? U.frame.before(U.over) : U.lock.after(U.over); if (had) U.over.querySelector('button')?.focus(); }
    const W = U.root.clientWidth, Ht = U.root.clientHeight; if (!W || !Ht) return;
    const pad = expanded ? 6 : 8, m = expanded ? 10 : 18, c = U.corner, cw = c.offsetLeft + c.offsetWidth + 14, ch = c.offsetTop + c.offsetHeight + 12;
    const long = [...U.bar.querySelectorAll('.mbtn')].filter(b => !b.closest('[hidden]')).length * 38 + 28;
    if (idle) {
      const gw = Math.min(geo.w, geo.h), gh = Math.max(geo.w, geo.h), tw = Math.round(clamp(W * .33, 260, 420)), from = 36 + tw, p = 7;
      const k = Math.min((Math.min(Ht - 72, 760) - 2 * p) / gh, (W - from - 80 - 2 * p) / gw, 400 / gw), w = Math.floor(gw * k), h = Math.floor(gh * k), x = Math.round(from + (W - from - w) / 2 - p), y = Math.round((Ht - h) / 2 - p);
      box(x, y, w, h, p, w * .13);
      for (const [n, v] of Object.entries({ '--tw': tw + 'px', '--top': ch + 'px', '--free': tw + 'px', '--foot': '18px', '--pw': w + 'px' })) U.root.style.setProperty(n, v);
      U.root.classList.remove('rail', 'inward'); U.root.classList.add('aside');
      return sharpen(true);
    }
    const place = rail => {
      const aw = W - 2 * m - (rail ? 2 * 62 : 0) - 2 * pad, room = Ht - 2 * m - (rail ? 0 : 58) - 2 * pad;
      for (const top of [0, Math.max(0, ch - m)]) {
        const k = Math.max(120 / Math.min(geo.w, geo.h), Math.min(aw / geo.w, (room - top) / geo.h));
        const w = Math.floor(geo.w * k), h = Math.floor(geo.h * k), x = Math.round((W - w) / 2 - pad), y = Math.max(m, Math.round(m + top + (room - top - h) / 2));
        if (top || x >= cw || y >= ch) return { rail, k, w, h, x, y };
      }
    };
    const a = place(true), b = place(false), t = long < Ht - 2 * m && a.k * 1.02 > b.k ? a : b, r = clamp(Math.min(t.w, t.h) * .1, 12, 30);
    box(t.x, t.y, t.w, t.h, pad, r);
    const right = t.x + t.w + pad * 2, foot = t.y + t.h + pad * 2, over = Math.round(Math.min(t.w, t.h) * .3) + 40;
    U.root.classList.toggle('rail', t.rail); U.root.classList.toggle('inward', t.rail && W - right - 64 < 230);      // no room for the volume beside the bar
    U.bar.style.left = (t.rail ? right + 14 : Math.round(W / 2)) + 'px'; U.bar.style.top = (t.rail ? Math.round(t.y + t.h / 2 + pad) : foot + 12) + 'px';
    U.box = { x: t.x, y: t.y, w: t.w + pad * 2, h: t.h + pad * 2, over };
    const g = U.glow.style; g.left = t.x - over + 'px'; g.top = t.y - over + 'px'; g.width = U.box.w + over * 2 + 'px'; g.height = U.box.h + over * 2 + 'px';
    // Words stand in the free space on the left, or over the lower end of the phone where there is none.
    const free = t.x - 48, aside = free >= 210; U.root.classList.toggle('aside', aside);
    for (const [k, v] of Object.entries({ '--free': Math.min(free, 320) + 'px', '--top': ch + 'px', '--mid': Math.round(t.y + t.h / 2) + 'px', '--edge': W - t.x + 22 + 'px', '--foot': Ht - foot + 18 + 'px', '--pw': U.box.w - 28 + 'px' })) U.root.style.setProperty(k, v);
    if (U.pop) popAt();
    sharpen(true);
  }
  function box(x, y, w, h, pad, r) {
    const s = U.frame.style; U.sw = w;
    s.left = x + 'px'; s.top = y + 'px'; s.width = w + pad * 2 + 'px'; s.height = h + pad * 2 + 'px'; s.padding = pad + 'px'; s.borderRadius = r + pad + 'px'; U.screen.style.borderRadius = r + 'px';
    U.frame.classList.toggle('tight', h < 330); U.frame.classList.toggle('wide', w > h);
  }

  /* ---------- the lock screen: the time, and wallpapers that take turns (docs/design/wallpapers.py) */
  const WALLS = ['sand', 'water', 'silk', 'snow', 'copper'], TURN = 15;
  let wall = Math.floor(Math.random() * WALLS.length);
  function clock() {
    const d = new Date(), t = new Intl.DateTimeFormat([], { hour: 'numeric', minute: '2-digit' }).formatToParts(d).filter(p => p.type !== 'dayPeriod').map(p => p.value).join('').trim();
    put(U.clock, `${t}<small>${H.esc(d.toLocaleDateString([], { weekday: 'long', day: 'numeric', month: 'long' }))}</small>`);
  }
  async function nextWall() {
    const u = U, i = (wall + 1) % WALLS.length, [a, b] = u.walls, to = a.classList.contains('on') ? b : a;
    to.src = `walls/${WALLS[i]}.webp`;
    try { await to.decode(); } catch (e) { return; }
    if (U !== u) return;
    wall = i; for (const w of u.walls) w.classList.toggle('on', w === to);
  }
  function lockTick() {
    if (!U || !seen() || shows()) return;
    clock();
    if (++U.wallAge >= TURN) { U.wallAge = 0; nextWall(); }
  }

  function expand(on) {
    if (!U || expanded === on) return;
    if (on && !U.root.classList.contains('shown')) return;
    popClose();
    moving(() => { expanded = on; U.root.classList.toggle('exp', on); fit(); });
    render();
  }

  /* ================================================================ touch, wheel and keys */
  const drives = () => D.state === 'live' && !D.locked && (D.control === 'shell' || D.control === 'addon') && !!P && !P.ended;
  let T = null;                     // the finger that is down
  const wheel = { x: 0, y: 0, px: 0, py: 0, raf: 0 };

  function place(e) {
    const r = U.screen.getBoundingClientRect(), f = v => Math.round(clamp(v, 0, 1) * 65535);
    return { x: f((e.clientX - r.left) / r.width), y: f((e.clientY - r.top) / r.height) };
  }
  function flush() {
    const t = T; if (!t) return;
    if (t.raf) { cancelAnimationFrame(t.raf); t.raf = 0; }
    if (t.x !== t.sx || t.y !== t.sy) { t.sx = t.x; t.sy = t.y; send({ t: 'touch', a: 1, x: t.x, y: t.y }); }
  }
  function lift(a) {
    const t = T; if (!t) return;
    if (a === 2) flush();
    if (t.raf) cancelAnimationFrame(t.raf);
    T = null; send({ t: 'touch', a, x: t.x, y: t.y });
    try { U && U.screen.releasePointerCapture(t.id); } catch (e) {}
  }
  function release() { lift(3); }
  const nav = a => send({ t: 'nav', a });

  function pointers(scr) {
    scr.addEventListener('pointerdown', e => {
      if (e.target.closest('button')) return;
      if (D.state !== 'live' || !U.pic) return;
      if (e.button === 1) e.preventDefault();
      if (!drives()) { hint(e); return; }
      focusPhone(true);
      if (e.pointerType === 'mouse' && e.button === 2) { nav('back'); used('back'); return; }
      if (e.pointerType === 'mouse' && e.button === 1) { nav('home'); return; }
      if (e.button !== 0 || T || U.anim?.playState === 'running') return;
      const at = place(e); T = { id: e.pointerId, ...at, sx: at.x, sy: at.y, raf: 0 };
      try { scr.setPointerCapture(e.pointerId); } catch (err) {}
      send({ t: 'touch', a: 0, ...at }); used('tap');
    });
    scr.addEventListener('pointermove', e => {
      if (!T || e.pointerId !== T.id) return;
      if (e.pointerType === 'mouse' && !(e.buttons & 1)) { lift(2); return; }     // let go outside the window
      Object.assign(T, place(e));
      if (!T.raf) T.raf = requestAnimationFrame(() => { if (T) { T.raf = 0; flush(); } });
    });
    scr.addEventListener('pointerup', e => { if (T && e.pointerId === T.id && e.button === 0) { Object.assign(T, place(e)); lift(2); } });
    scr.addEventListener('pointercancel', e => { if (T && e.pointerId === T.id) release(); });
    scr.addEventListener('lostpointercapture', e => { if (T && e.pointerId === T.id) release(); });
    scr.addEventListener('mousedown', e => { if (!e.target.closest('button')) e.preventDefault(); });      // the keys stay with the phone; no middle-button scrolling
    scr.addEventListener('contextmenu', e => e.preventDefault());
    scr.addEventListener('dragstart', e => e.preventDefault());
    scr.addEventListener('wheel', e => {
      if (D.state !== 'live') return;
      e.preventDefault(); if (e.ctrlKey || !drives()) return;
      // A mouse wheel says 120 per notch itself; a touchpad counts in dots, 100 to a notch.
      const units = (d, wd) => e.deltaMode === 1 ? d * 40 : e.deltaMode === 2 ? d * 480 : wd && wd % 120 === 0 && Math.abs(wd) !== Math.abs(3 * d) ? -wd : d * 1.2;
      wheel.x += units(e.deltaX, e.wheelDeltaX); wheel.y -= units(e.deltaY, e.wheelDeltaY);
      Object.assign(wheel, (at => ({ px: at.x, py: at.y }))(place(e)));
      if (!wheel.raf) wheel.raf = requestAnimationFrame(() => {
        wheel.raf = 0; const dx = clamp(Math.trunc(wheel.x), -32767, 32767), dy = clamp(Math.trunc(wheel.y), -32767, 32767);
        wheel.x -= dx; wheel.y -= dy; if (dx || dy) send({ t: 'scroll', x: wheel.px, y: wheel.py, dx, dy });
      });
    }, { passive: false });
    // Pointing at the phone is enough to type on it, unless something else is being typed into.
    scr.addEventListener('pointerenter', () => focusPhone(false));
    scr.addEventListener('pointerleave', () => { if (U && U.byHover && document.activeElement === U.type) U.type.blur(); });
  }
  function focusPhone(meant) {
    if (!U || !drives() || document.querySelector('.palette.open,.sheet.open')) return;
    const a = document.activeElement; if (!meant && U.pop && U.pop.contains(a)) return;
    if (a !== U.type) {
      if (!meant && a && (/^(INPUT|TEXTAREA|SELECT)$/.test(a.tagName) || a.isContentEditable)) return;
      U.byHover = !meant; U.type.focus({ preventScroll: true });
    } else if (meant) U.byHover = false;
  }

  const KEYS = { Enter: 'enter', Backspace: 'backspace', Delete: 'delete', Tab: 'tab', ArrowLeft: 'left', ArrowRight: 'right', ArrowUp: 'up', ArrowDown: 'down',
    Home: 'home', End: 'end', PageUp: 'pageup', PageDown: 'pagedown' };
  function type(s) {
    s = s.replace(/\r\n?/g, '\n'); used('type');
    const all = Array.from(s); for (let i = 0; i < all.length; i += 4000) send({ t: 'text', s: all.slice(i, i + 4000).join('') });
  }
  function keyboard(box) {
    const empty = () => { const s = box.value; box.value = ''; if (s && drives()) type(s); };
    box.addEventListener('keydown', e => {
      if (e.isComposing || e.keyCode === 229) return;
      const mine = () => { e.preventDefault(); e.stopPropagation(); };
      if (e.key === 'Escape') { mine(); if (expanded) expand(false); else nav('back'); return; }
      if (e.key === 'Tab' && (e.shiftKey || e.ctrlKey)) return;             // Shift+Tab is the way out by keyboard
      const m = [e.ctrlKey && 'ctrl', e.shiftKey && 'shift', e.altKey && 'alt'].filter(Boolean);
      if (KEYS[e.key]) { if (!e.altKey && !e.metaKey) { mine(); send({ t: 'key', k: KEYS[e.key], m }); } return; }
      if (e.ctrlKey && !e.altKey && !e.metaKey && /^[acxz]$/i.test(e.key)) { mine(); send({ t: 'key', k: e.key.toLowerCase(), m }); }
    });
    box.addEventListener('input', e => { if (!e.isComposing) empty(); });
    box.addEventListener('compositionend', () => setTimeout(empty, 0));
    box.addEventListener('paste', e => { e.preventDefault(); const s = e.clipboardData && e.clipboardData.getData('text/plain'); if (s && drives()) type(s); });
    box.addEventListener('focus', () => U.frame.classList.add('typing'));
    box.addEventListener('blur', () => { if (U) { U.byHover = false; U.frame.classList.remove('typing'); } box.value = ''; });
  }
  /* clicked, but this is only for looking: show how to change that, the first time by itself */
  function hint(e) {
    e.stopPropagation(); const b = U.look; if (b.hidden || U.pop) return;
    if (!offered) { offered = true; popOpen('control', b); return; }
    b.classList.remove('nudge'); void b.offsetWidth; b.classList.add('nudge');
  }

  /* ================================================================ what is on the page */
  /* Live, but the way from here to the picture broke: the laptop has nothing to start, only this page has to connect again. */
  const start = () => { if (D.state === 'live' && P && P.ended && D.ws) { leave(); join(D.ws); render(); } else call('mirror_start'); }, stop = () => call('mirror_stop');
  function call(name) {
    if (!U || U.busy) return; U.busy = true; paintBusy();
    const done = () => { if (U) { U.busy = false; paintBusy(); } };
    clearTimeout(U.busyTimer); U.busyTimer = setTimeout(done, name === 'mirror_setup' ? 6000 : 1500);
    Promise.resolve(H.api(name)).catch(() => H.toast('That did not work. Try again.', 'warn'));
  }
  function paintBusy() { U.root.querySelectorAll('[data-do]').forEach(b => { b.disabled = U.busy; }); }

  const LOST = { user: ['Stopped', 'Start again whenever you like.'], locked: ['The phone locked', 'Unlock it, then start again.'],
    replaced: ['Shown somewhere else', 'Another laptop took over. Start again to see it here.'], error: ['The picture stopped', 'Start again to go on.'],
    lost: ['Connection lost', 'Start again once the phone is back.'], timeout: ['Nobody answered', 'Start again, then tap Start on the phone.'] };
  /* icon, title, text, button, what it does, quiet */
  function screenText() {
    const n = D.name || 'your phone';
    if (noVideo && D.state !== 'none') return ['eye', 'No video on this laptop', 'Update Microsoft Edge WebView2, then open SyncPad again.'];
    switch (D.state) {
      case 'none': return ['phone', 'No phone yet', 'Pair one first. It takes a few seconds.', 'Pair a phone', 'pair'];
      case 'away': return ['phone', 'Open SyncPad on the phone', D.why === 'lost' ? 'The connection was lost. It comes back by itself.' : 'It connects by itself.'];
      case 'old': return ['up', 'Update SyncPad on the phone', 'There: More, Settings, Check now.'];
      case 'asking': return ['', 'Tap Start on the phone', 'Nothing is shown before you do.', 'Cancel', 'stop', true];
      case 'denied': return ['phone', 'Not shared', 'The question on the phone was closed. Start asks again.', 'Start', 'start'];
      case 'stopped': { const [a, b] = LOST[D.why] || LOST.lost; return [D.why === 'locked' ? 'lock' : 'phone', a, b, 'Start', 'start']; }
      case 'live': if (P && P.ended) return ['phone', ...LOST.error, 'Start', 'start'];
        if (D.locked) return ['lock', 'The phone is locked', 'Unlock it and the picture comes back.', 'Stop', 'stop', true];
        return ['', 'Waiting for the picture', ''];
      default: return ['phone', n, 'See and use it here. The phone asks you first.', 'Start', 'start'];
    }
  }
  const put = (el, html) => { if (el._html !== html) { el._html = html; el.innerHTML = html; return true; } };
  const live = () => D.state === 'live' && !(P && P.ended) && !noVideo;
  const shows = () => live() && !!U && U.pic && !D.locked;
  const reach = () => D.control === 'shell' || D.control === 'addon';      // set up, even if it has to wait right now

  /* ---------- the small sheets: "more" and "control". Only one is open. */
  const WAYS = {
    cable: ['Turn on <b>USB debugging</b> on the phone<small>In its Settings, tap Build number seven times. It is then under Developer options.</small>', 'Plug the phone into this laptop',
      'Press the button here<small>Again after the phone was restarted.</small>'],
    addon: ['Open SyncPad on the phone', 'Tap <b>More</b>, then <b>Share screen</b>', 'Install the <b>SyncPad Control</b> add-on'],
  };
  const steps = list => `<ol class="msteps">${list.map(s => `<li><span>${s}</span></li>`).join('')}</ol>`;
  function controlHtml() {
    if (reach()) return `<div class="mdone"><i>${icon('check')}</i><b>Ready. Use the phone from here</b></div>`;
    const top = text => `<h2>Use the phone from here</h2><p>${text}</p>`;
    if (D.control === 'off') return U.asked
      ? `${top('Look at the phone and tap <b>Allow</b>.')}<div class="mwait"><span class="spin"></span>Waiting for the phone</div><p class="msmall">No question there? In SyncPad on the phone: More, Share screen, turn on <b>Let my laptop control this phone</b>.</p><button class="btn sm ghost" data-do="ask">Ask again</button>`
      : `${top('Click, swipe and type on it from this laptop. The phone has to allow it once.')}<button class="btn primary" data-do="ask">Ask the phone</button>`;
    const way = U.way || (D.via === 'USB' ? 'cable' : 'addon'), tab = (k, t) => `<button role="radio" aria-checked="${k === way}" data-way="${k}">${t}</button>`;
    return `${top('Right now you only see it. Pick a way to click and type too.')}<div class="seg mseg" role="radiogroup" aria-label="How to set it up" style="--i:${way === 'cable' ? 0 : 1}"><span class="thumb"></span>${tab('cable', 'With the cable')}${tab('addon', 'Without')}</div>
      ${steps(WAYS[way])}${way === 'cable' ? '<button class="btn primary" data-do="setup">Set up over the cable</button>' : '<p class="msmall">This page notices by itself. With the cable it feels a little better.</p>'}`;
  }
  function moreHtml() {
    const row = (act, ic, text, small = '') => `<button class="mrow" data-more="${act}">${icon(ic)}<span>${text}${small ? `<small>${small}</small>` : ''}</span></button>`;
    return `${reach() ? '' : row('control', 'hand', 'Use the phone from here', 'You only see it now')}${D.control === 'addon' && D.via === 'USB' ? row('setup', 'cable', 'Control it over the cable', 'Feels better than the add-on') : ''}${row('send', 'up', 'Send files to the phone', 'Or drop them on it')}${row('folder', 'folder', 'Open the SyncPad folder', 'Pictures and received files')}
      ${reach() ? '<dl class="mkeys"><dt>Click, hold, drag</dt><dd>Tap, press, swipe</dd><dt>Right click</dt><dd>Back</dd><dt>Middle click</dt><dd>Home</dd><dt>Wheel</dt><dd>Scroll</dd><dt>Keyboard</dt><dd>Types on the phone</dd><dt>Ctrl V</dt><dd>Types what you copied</dd></dl>' : ''}
      <p class="msmall">Banking and password apps stay black here. Calls and some music and video apps stay silent. Hear sound twice? Turn the phone down.</p>`;
  }
  const popHtml = () => U.pop.dataset.kind === 'control' ? controlHtml() : moreHtml();
  function popOpen(kind, by, keys = false) {
    popClose(); const p = U.pop = document.createElement('div');
    p.className = 'mpop'; p.dataset.kind = kind; p.tabIndex = -1; p.setAttribute('role', 'dialog'); p.setAttribute('aria-label', kind === 'control' ? 'Use the phone from here' : 'More');
    U.popBy = by; by.setAttribute('aria-expanded', 'true'); put(p, popHtml()); U.root.append(p); popAt(); void p.offsetWidth; p.classList.add('open');
    if (keys) (p.querySelector('button') || p).focus();
  }
  /* beside or above what opened it, and never outside the page */
  function popAt() {
    const p = U.pop, r = U.root.getBoundingClientRect(), b = U.popBy.getBoundingClientRect(), W = r.width, Ht = r.height, w = p.offsetWidth, h = Math.min(p.offsetHeight, Ht - 20);
    const l = b.left - r.left, t = b.top - r.top; let x, y;
    if (p.dataset.kind === 'control' && U.popBy === U.look) { if (U.look.hidden) return; x = U.corner.offsetLeft; y = t + b.height + 10; }
    else if (U.root.classList.contains('rail')) { x = l + b.width + 14; if (x + w > W - 10) x = l - w - 14; y = t + b.height / 2 - h / 2; }
    else { x = l + b.width / 2 - w / 2; y = t - h - 14; }
    x = clamp(x, 10, Math.max(10, W - w - 10)); y = clamp(y, 10, Math.max(10, Ht - h - 10));
    p.style.left = Math.round(x) + 'px'; p.style.top = Math.round(y) + 'px'; p.style.transformOrigin = `${Math.round(clamp(l + b.width / 2 - x, 0, w))}px ${Math.round(clamp(t + b.height / 2 - y, 0, h))}px`;
  }
  function popClose() {
    const p = U && U.pop; if (!p) return;
    const inside = p.contains(document.activeElement), by = U.popBy; U.pop = U.popBy = null; by.setAttribute('aria-expanded', 'false');
    p.classList.remove('open'); p.inert = true; setTimeout(() => p.remove(), 180);
    if (inside) (by.offsetParent && !by.disabled ? by : U.type).focus({ preventScroll: true });
  }
  const popTurn = (kind, by, e) => U.pop && U.pop.dataset.kind === kind ? popClose() : popOpen(kind, by, e && !e.detail);

  /* ---------- the one line of words, there only while something needs the person or a file is on its way */
  let quiet = '';                   // the line that was closed by hand
  let F = null, before = null;      // the file that is shown on its way; the transfers that were over before the page looked
  function words() {
    if (F) return F;
    if (!shows()) return null;
    return sound.say() || (U.black ? { key: 'black', ic: 'dark', title: 'This app hides its screen', text: 'Banking and password apps stay black here.' } : null);
  }
  function say() {
    if (!U) return;
    const w = words(), key = w ? w.key : ''; if (key !== quiet) quiet = '';
    const on = !!w && !quiet, e = H.esc;
    if (on) put(U.say, `${icon(w.ic)}<div><b>${e(w.title)}</b>${w.text ? `<small>${w.text}</small>` : ''}${w.part >= 0 ? '<i class="bar"><i></i></i>' : ''}${w.button ? `<button class="btn sm primary" data-sound="again">${w.button}</button>` : ''}</div>${w.part >= 0 ? '' : `<button class="ibtn" data-quiet aria-label="Close">${icon('x')}</button>`}`);
    if (on && w.part >= 0) U.say.querySelector('.bar i').style.width = w.part * 100 + '%';
    U.say.classList.toggle('on', on); U.say.inert = !on;
  }
  /* what goes to this phone; app.js hands over all transfers whenever they change */
  function files(list) {
    const first = !before; before = before || new Set(); let show = null;
    for (const t of list || []) {
      if (!t.to_phone || t.laptop || (D.id && t.dev && t.dev !== D.id)) continue;
      const over = t.state !== 'active' && t.state !== 'waiting';
      if (over) { if (before.has(t.id)) continue; before.add(t.id); if (first) continue; }
      const name = `<q>${String(t.name).replace(/[&<>"]/g, c => `&#${c.charCodeAt(0)};`)}</q>`;
      if (!show || !over) show = t.state === 'active' ? { key: 'f' + t.id, ic: 'up', title: 'Sending to the phone', text: name, part: t.size > 0 ? Math.min(1, t.done / t.size) : 1 }
        : t.state === 'waiting' ? { key: 'w' + t.id, ic: 'up', title: 'Goes when the phone connects', text: name } : t.state === 'done' ? { key: 'd' + t.id, ic: 'check', title: 'On the phone', text: name, end: true }
        : { key: 'x' + t.id, ic: 'x', title: 'Not sent', text: name, end: true };
    }
    if (!U) return;
    if (show && show.key[0] === 'w' && live()) show = null;       // it starts in a moment
    if (!show && F && F.end) return;                      // stays a moment
    F = show; clearTimeout(U.fileTimer); if (F && F.end) U.fileTimer = setTimeout(() => { F = null; say(); }, 3500);
    say();
  }

  /* ---------- three hints, once: each goes when it was followed, all of them after a while */
  const TIPS = [['tap', 'hand', 'Click to tap, drag to swipe'], ['back', 'back', 'Right click goes back'], ['type', 'keys', 'Just type, it lands on the phone']];
  function tips() {
    if (tipsDone || D.tips !== true || U.tipping || !shows() || !drives()) return;
    U.tipping = true;
    U.timers.push(setTimeout(() => {
      if (!U || !shows()) { if (U) U.tipping = false; return; }
      U.tips.innerHTML = TIPS.map(([k, ic, text], i) => `<li data-tip="${k}" style="--i:${i}">${icon(ic)}${text}</li>`).join('');
      U.timers.push(setTimeout(() => { if (U) { U.tips.querySelectorAll('li').forEach(l => l.classList.add('gone')); tipsOver(); } }, 14000));
    }, 900));
  }
  function used(k) {
    if (tipsDone || !U || !U.tips.firstChild) return;
    const l = U.tips.querySelector(`[data-tip=${k}]`); if (!l || l.classList.contains('gone')) return;
    l.classList.add('gone'); if (!U.tips.querySelector('li:not(.gone)')) tipsOver();
  }
  function tipsOver() { if (tipsDone) return; tipsDone = true; H.api('mirror_tips_seen'); U.timers.push(setTimeout(() => { if (U) U.tips.innerHTML = ''; }, 500)); }

  /* ---------- every other second, and only when a new picture came: the light around the phone, and whether the picture is black.
     The picture is drawn very small onto a canvas of its own, which stays on the graphics chip; only that one is ever read. */
  function around(p) {
    if (p !== P || !U || !shows() || p.paused) return;
    const now = performance.now();
    if (U.drawnAt > U.litAt && now - U.litAt > 1900) {
      U.litAt = now;
      const b = U.box, full = Math.max(b.w, b.h) + 2 * b.over, k = 72 / full, w = Math.round((b.w + 2 * b.over) * k), h = Math.round((b.h + 2 * b.over) * k), o = b.over * k;
      const c = U.lights[U.lamp ^= 1], x = c.getContext('2d');
      c.width = w; c.height = h; x.filter = `blur(${(o * .36).toFixed(1)}px) saturate(1.5)`;
      x.drawImage(U.canvas, o, o, w - 2 * o, h - 2 * o);
      U.probe.drawImage(c, o + (w - 2 * o) * .3, o + (h - 2 * o) * .3, (w - 2 * o) * .4, (h - 2 * o) * .4, 0, 0, 8, 8);
      U.lights[U.lamp].classList.add('on'); U.lights[U.lamp ^ 1].classList.remove('on'); U.root.classList.add('lit');
      const d = U.probe.getImageData(0, 0, 8, 8).data; let most = 0, all = 0;
      for (let i = 0; i < d.length; i += 4) { const v = Math.max(d[i], d[i + 1], d[i + 2]); all += v; if (v > most) most = v; }
      U.glow.style.setProperty('--lit', clamp((all / 64 - 24) / 90, 0, 1).toFixed(2));       // a dark picture gives no light
      U.blackAt = most > 3 ? 0 : U.blackAt || now;
    }
    const black = !!U.blackAt && now - U.blackAt > 2500;
    if (black !== U.black) { U.black = black; say(); }
  }

  /* ---------- a picture of the screen: copied, saved, and left in the corner for a moment */
  /* As sharp as the phone sends it. The page may show it smaller; then the next picture is taken instead, and asked for. */
  function whole() {
    const c = document.createElement('canvas'), x = c.getContext('2d', { alpha: false }), old = () => { c.width = U.canvas.width; c.height = U.canvas.height; x.drawImage(U.canvas, 0, 0); return c; };
    if (U.canvas.width >= U.vw) return Promise.resolve(old());
    return new Promise(done => {
      const u = U, late = setTimeout(() => { u.shoot = null; done(U === u && u.pic ? old() : null); }, 700);
      u.shoot = f => { u.shoot = null; clearTimeout(late); c.width = f.displayWidth; c.height = f.displayHeight; x.drawImage(f, 0, 0); done(c); };
      sync();
    });
  }
  async function snap() {
    if (!shows() || U.snapping) return;
    const u = U; u.snapping = true; const no = () => H.toast('The picture could not be saved', 'warn');
    if (!reduced.matches) u.flash.animate([{ opacity: .75 }, { opacity: 0 }], { duration: 380, easing: 'ease-out' });
    try {
      const c = await whole(), blob = c && await new Promise(r => c.toBlob(r, 'image/png'));
      const url = blob && await new Promise(r => { const f = new FileReader(); f.onload = () => r(f.result); f.onerror = () => r(null); f.readAsDataURL(blob); });
      if (!url) { if (U === u) no(); return; }
      if (U === u) thumb(url, c.width, c.height);
      const got = await H.api('mirror_picture', url.slice(url.indexOf(',') + 1));
      if (U !== u) return;
      if (!got || !got.name) { u.thumb.classList.remove('on'); no(); return; }
      u.thumb.lastChild.textContent = got.copied ? 'Copied and saved' : 'Saved';
      u.thumb.firstChild.dataset.ready = '1';
    } catch (e) { if (U === u) { u.thumb.classList.remove('on'); no(); } } finally { u.snapping = false; }
  }
  function thumb(url, w, h) {
    const t = U.thumb, k = Math.min(150 / w, 150 / h), img = t.firstChild, f = U.frame.getBoundingClientRect();
    img.src = url; delete img.dataset.ready; img.style.width = Math.round(w * k) + 'px'; img.style.height = Math.round(h * k) + 'px'; t.lastChild.textContent = ''; t.inert = false; t.classList.add('on');
    const b = img.getBoundingClientRect();
    if (!reduced.matches) img.animate([{ transform: `translate(${f.left - b.left}px,${f.top - b.top}px) scale(${f.width / b.width})`, borderRadius: '6px' }, { transform: 'none' }], { duration: 520, easing: 'cubic-bezier(.3,1.18,.5,1)' });
    stay();
  }
  function stay() {
    clearTimeout(U.thumbTimer);
    U.thumbTimer = setTimeout(() => { if (!U) return; if (U.dragged || U.thumb.matches(':hover,:focus-within')) return stay(); U.thumb.classList.remove('on'); U.thumb.inert = true; }, 6000);
  }

  function render() {
    if (!U) return;
    const on = live(), shown = shows(), e = H.esc;
    if (!shown && expanded) { expanded = false; U.root.classList.remove('exp'); fit(); }
    U.root.dataset.state = D.state; U.root.classList.toggle('live', on); U.root.classList.toggle('shown', shown); U.root.classList.toggle('drives', drives());
    if (!shown) {
      const [ic, title, text, button, act, quiet] = screenText(), had = U.over.contains(document.activeElement);
      const changed = put(U.over, `<div class="mmsg">${ic ? '' : '<span class="spin"></span>'}<b>${e(title)}</b>${text ? `<p>${e(text)}</p>` : ''}${button ? `<button class="btn ${quiet ? 'mquiet' : 'primary'}" data-do="${act}">${e(button)}</button>` : ''}</div>`);
      if (changed) { U.busy = false; if (had) U.over.querySelector('button')?.focus(); }
    }
    U.over.inert = shown;
    // the corner: the page's name, or while it is live the phone's
    U.head.hidden = on; U.chip.hidden = !on; U.look.hidden = !on || D.locked || reach();
    U.sub.textContent = viewer ? `${viewer} is viewing this laptop` : ''; U.sub.hidden = !viewer;
    U.name.textContent = D.name || 'Phone'; U.eye.hidden = !viewer; U.eye.title = viewer ? `${viewer} is viewing this laptop` : '';
    // the bar
    U.bar.inert = !on; U.nav.hidden = !reach();
    U.bar.querySelectorAll('[data-nav]').forEach(b => { b.disabled = !drives(); });
    const x = U.bar.querySelector('[data-expand]'), label = expanded ? 'Shrink (Esc)' : 'Fill the window (F11)';
    x.disabled = U.bar.querySelector('[data-snap]').disabled = !shown; x.dataset.tip = label; x.setAttribute('aria-label', label); put(x, icon(expanded ? 'shrink' : 'expand'));
    const typing = drives() && shown; U.type.disabled = !typing;
    U.canvas.setAttribute('aria-label', `The screen of ${D.name || 'the phone'}`);
    // files dropped on the phone go to it
    const takes = !!D.id && D.state !== 'none'; U.root.classList.toggle('takes', takes);
    if (takes) { U.frame.dataset.drop = `phone:${D.id}`; U.land.textContent = `Drop to send to ${D.name || 'the phone'}`; } else delete U.frame.dataset.drop;
    if (U.pop) {
      if (!on || D.locked) popClose();
      else if (put(U.pop, popHtml())) { U.busy = false; popAt(); }
      if (U.pop && U.pop.dataset.kind === 'control' && reach() && !U.donePop) { const p = U.donePop = U.pop; U.timers.push(setTimeout(() => { if (U) { U.donePop = null; if (U.pop === p) popClose(); } }, 1700)); }
    }
    // The chip and the page's name take different room, so the phone may move a little.
    const corner = [on, D.name, !!viewer, U.look.hidden, U.nav.hidden].join();
    if (corner !== U.cornerWas) { const first = !U.cornerWas; U.cornerWas = corner; if (first) fit(); else moving(fit); }
    paintBusy(); line(); say(); tips();
  }
  function line() {
    if (!U || D.state !== 'live') return;
    const bits = [D.via, P && U.pic ? (P.fps ? `${P.fps} fps` : 'still') : ''].filter(Boolean).join(' · ');
    if (U.line.textContent !== bits) U.line.textContent = bits;
    U.chip.title = [ST.ms != null ? `Decoding takes ${Math.round(ST.ms)} ms` : '', sound.line()].filter(Boolean).join('\n');
  }

  const barButton = (attr, ic, label, cls = '') => `<button class="mbtn ${cls}" ${attr} aria-label="${label}" data-tip="${label}">${icon(ic)}</button>`;
  function mount(el, helpers) {
    if (U) unmount();
    H = { api: () => Promise.resolve(null), toast: () => {}, svg: () => '', esc: s => String(s ?? '').replace(/[&<>"']/g, c => `&#${c.charCodeAt(0)};`), ...helpers };
    // The bar comes before the phone: once the keys go to the phone, Shift Tab is the way back to it.
    el.innerHTML = `<div class="mir">
      <div class="mglow" aria-hidden="true"><canvas width="2" height="2"></canvas><canvas width="2" height="2"></canvas></div>
      <div class="mcorner"><header class="mhead"><h1>Phone screen</h1><p class="sub" data-sub hidden></p></header>
        <button class="mchip" aria-expanded="false" hidden><i class="mdot"></i><b></b><span class="meye" hidden>${icon('eye')}<span>sees this laptop</span></span><span class="mfacts"><span data-line></span></span></button><button class="mlook" aria-haspopup="dialog" aria-expanded="false" hidden>${icon('eye')}View only</button></div>
      <div class="mbar" role="toolbar" aria-label="Phone buttons"><span class="mnav">${barButton('data-nav="back"', 'back', 'Back')}${barButton('data-nav="home"', 'home', 'Home')}${barButton('data-nav="recents"', 'recents', 'Recent apps')}${barButton('data-nav="notifications"', 'bell', 'Notifications')}<span class="msep"></span></span>
        ${sound.bar}${barButton('data-snap', 'camera', 'Take a picture')}${barButton('data-expand', 'expand', 'Fill the window (F11)')}${barButton('data-pop aria-haspopup="dialog" aria-expanded="false"', 'more', 'More and help')}<span class="msep"></span>${barButton('data-do="stop"', 'stop', 'Stop', 'mstop')}</div>
      <div class="mframe"><div class="mscreen"><canvas width="2" height="2" role="img"></canvas><div class="mlock" aria-hidden="true"><img class="on" alt="" draggable="false" src="walls/${WALLS[wall]}.webp"><img alt="" draggable="false"><i class="mcam"></i><div class="mclock"></div><i class="mhome"></i></div><div class="mover" role="status"></div><div class="mflash"></div>
        <textarea class="mtype" aria-label="Phone screen. What you type goes to the phone. Shift Tab leaves." autocomplete="off" autocorrect="off" autocapitalize="off" spellcheck="false" disabled></textarea>
        <div class="mland" aria-hidden="true"><span>${icon('down')}</span><b></b></div></div></div>
      <ul class="mtips" role="status"></ul><div class="msay" role="status" inert></div>
      <div class="mthumb" role="status" inert><img alt="The picture you took. Open it." role="button" tabindex="0" draggable="true"><span></span></div>
    </div>`;
    const q = s => el.querySelector(s), root = q('.mir'), probe = document.createElement('canvas'); probe.width = probe.height = 8;
    U = { el, root, page: el.closest('.page'), sub: q('[data-sub]'), frame: q('.mframe'), screen: q('.mscreen'), canvas: q('.mscreen canvas'), over: q('.mover'), lock: q('.mlock'), clock: q('.mclock'), walls: [...root.querySelectorAll('.mlock img')], wallAge: 0, type: q('.mtype'), flash: q('.mflash'), land: q('.mland b'),
      corner: q('.mcorner'), head: q('.mhead'), chip: q('.mchip'), name: q('.mchip b'), eye: q('.meye'), line: q('[data-line]'), look: q('.mlook'), bar: q('.mbar'), nav: q('.mnav'), tips: q('.mtips'), say: q('.msay'), thumb: q('.mthumb'),
      glow: q('.mglow'), lights: [...root.querySelectorAll('.mglow canvas')], lamp: 0, litAt: 0, probe: probe.getContext('2d', { willReadFrequently: true }), black: false, blackAt: 0, shoot: null, box: null, timers: [],
      pop: null, popBy: null, asked: false, way: '', ctx: null, pic: false, raf: 0, sw: 0, vw: 0, vh: 0, drawnAt: 0, byHover: false, busy: false, off: [] };
    U.ctx = U.canvas.getContext('2d', { alpha: false, desynchronized: true });
    U.page?.classList.add('mirpage');
    pointers(U.screen); keyboard(U.type); sound.mount(root);
    U.bar.addEventListener('mousedown', e => { if (e.target.tagName !== 'INPUT' && U.frame.classList.contains('typing')) e.preventDefault(); });      // the keys stay with the phone
    root.addEventListener('click', e => {
      if (e.target === U.thumb.firstChild) return void openThumb();
      const b = e.target.closest('button'); if (!b || b.disabled) return; const d = b.dataset;
      if (d.nav) nav(d.nav); else if (d.sound) sound.click(d.sound); else if ('expand' in d) expand(!expanded); else if ('snap' in d) snap();
      else if ('pop' in d) popTurn('more', b, e); else if (b === U.look) popTurn('control', b, e);
      else if (b === U.chip) b.setAttribute('aria-expanded', b.classList.toggle('open'));
      else if ('quiet' in d) { quiet = (words() || {}).key || ''; say(); }
      else if (d.way) { U.way = d.way; put(U.pop, popHtml()); popAt(); U.pop.querySelector(`[data-way=${d.way}]`).focus(); }
      else if (d.more === 'control') popOpen('control', U.look.hidden ? U.popBy : U.look, !e.detail);
      else if (d.more) { popClose(); if (d.more === 'setup') call('mirror_setup'); else if (d.more === 'send') H.api('choose_files', D.id ? `phone:${D.id}` : 'send'); else H.api('open_folder'); }
      else if (d.do === 'pair') window.SP && window.SP.go && window.SP.go('phones');
      else if (d.do === 'start') start(); else if (d.do === 'stop') stop(); else if (d.do === 'setup') call('mirror_setup');
      else if (d.do === 'ask') { H.api('mirror_ask'); U.asked = true; put(U.pop, popHtml()); popAt(); if (!e.detail) U.pop.querySelector('button').focus(); }
    });
    root.addEventListener('keydown', e => {
      if (e.target === U.thumb.firstChild && (e.key === 'Enter' || e.key === ' ')) { e.preventDefault(); openThumb(); }
      if (e.target.dataset.way && /^Arrow(Left|Right)$/.test(e.key)) { e.preventDefault(); U.pop.querySelector('[data-way][aria-checked=false]').click(); }
    });
    const on = (t, n, f, o) => { t.addEventListener(n, f, o); U.off.push(() => t.removeEventListener(n, f, o)); };
    // The small picture can be dragged into a folder or a chat. On this window it is no file to send.
    U.thumb.addEventListener('dragstart', e => { U.dragged = true; e.dataTransfer.effectAllowed = 'copy'; }); U.thumb.addEventListener('dragend', () => { if (U) U.dragged = false; });
    for (const n of ['dragover', 'drop']) on(window, n, e => { if (U.dragged) { e.stopPropagation(); if (n === 'drop') e.preventDefault(); } }, true);
    on(window, 'blur', release); on(document, 'visibilitychange', watchPause);
    on(document, 'pointerdown', e => { if (U.pop && !U.pop.contains(e.target) && !U.popBy.contains(e.target)) popClose(); }, true);
    on(document, 'keydown', e => {
      if (!seen() || document.querySelector('.palette.open,.sheet.open')) return;
      const mine = () => { e.preventDefault(); e.stopPropagation(); };
      if (e.key === 'F11' && U.root.classList.contains('shown')) { mine(); if (!e.repeat) expand(!expanded); }
      else if (e.key === 'Escape' && U.pop) { mine(); popClose(); } else if (e.key === 'Escape' && expanded) { mine(); expand(false); }
    }, true);
    const ro = new ResizeObserver(() => fit()); ro.observe(root); U.off.push(() => ro.disconnect());
    if (U.page) { const mo = new MutationObserver(watchPause); mo.observe(U.page, { attributes: true, attributeFilter: ['class'] }); U.off.push(() => mo.disconnect()); }
    if (!noVideo) VideoDecoder.isConfigSupported({ codec: 'avc1.64002A' }).then(r => { if (!r.supported) { noVideo = true; render(); } }).catch(() => {});
    clock(); const beat = setInterval(lockTick, 1000); U.off.push(() => clearInterval(beat));
    render();
    if (P) { P.needKey = true; watchPause(); sync(); }        // the session goes on; this new page needs a whole picture
  }
  function openThumb() { if (U.thumb.firstChild.dataset.ready) H.api('mirror_picture_open'); }
  /* Takes the page away. A running session stays, paused, for the next mount. */
  function unmount() {
    if (!U) return;
    release(); const u = U; expanded = false;
    cancelAnimationFrame(u.raf); [...u.timers, u.fileTimer, u.thumbTimer].forEach(clearTimeout); F = null; clearTimeout(u.again); clearTimeout(u.busyTimer); u.off.forEach(f => f()); u.anim?.cancel(); u.page?.classList.remove('mirpage');
    U = null; sound.unmount(); watchPause(); u.el.innerHTML = '';
  }
  function state(d) {
    D = { ...D, why: '', ws: null, ...d };
    if (D.state === 'live') {
      if (!(P && U && U.pic)) shape(D.w, D.h, false);
      if (D.ws && D.ws.port && !noVideo) join(D.ws);
      if (!drives()) release();
    } else { leave(); ST = {}; }
    sound.state(D);
    render();
  }
  function stats(d) { ST = d || {}; line(); }
  /* the phone looks at this laptop's screen: its name, or nothing */
  function viewing(name) { if (viewer === name) return; viewer = name; render(); }
  return { mount, unmount, state, stats, viewing, files };
})();
