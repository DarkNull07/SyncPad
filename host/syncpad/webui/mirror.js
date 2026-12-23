/* SyncPad window · the "Phone screen" section: the phone's screen as live video, with touch and keys going back.
   MirrorPage.mount(el, {api, toast, svg, esc}), unmount(), state(d), stats(d). state and stats may come at any time.
   The picture comes over a WebSocket of its own (H.264, Annex B) and is decoded by the graphics chip. */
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
    laptop: '<rect x="4" y="5" width="16" height="11" rx="1.5"/><path d="M2 19h20"/>',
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
  const sound = window.PhoneSound.ui({ save: c => H && H.api('mirror_sound', c), send: m => send(m), toast: t => H && H.toast(t) });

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
    if (U) { U.pic = false; U.ctx.clearRect(0, 0, U.canvas.width, U.canvas.height); }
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
    sound.second(); line();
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
    const s = deg ? `rotate(${deg}deg) scale(${a.width / b.height})` : `scale(${a.width / b.width},${a.height / b.height})`;
    U.anim?.cancel(); U.anim = f.animate([{ transform: `translate(${x}px,${y}px) ${s}` }, { transform: 'none' }], { duration: deg ? 360 : 300, easing: EASE_OUT });
  }
  function fit() {
    if (!U) return;
    const W = U.root.clientWidth, Ht = U.root.clientHeight; if (!W || !Ht) return;
    // The cards go beside the phone, or below it where that leaves more room for the picture.
    const beside = Math.min((W - 340) / geo.w, (Ht - 60) / geo.h), under = Math.min(W / geo.w, (Ht - 320) / geo.h);
    U.root.classList.toggle('below', !expanded && geo.w > geo.h && under > beside * 1.08);
    const pad = expanded ? 6 : 8, aw = U.view.clientWidth - pad * 2 - 2, ah = U.view.clientHeight - pad * 2 - 2;
    const k = Math.max(120 / Math.min(geo.w, geo.h), Math.min(aw / geo.w, ah / geo.h));
    U.sw = Math.floor(geo.w * k); const sh = Math.floor(geo.h * k), r = clamp(Math.min(U.sw, sh) * .1, 12, 30);
    const s = U.frame.style;
    s.width = U.sw + pad * 2 + 'px'; s.height = sh + pad * 2 + 'px'; s.padding = pad + 'px'; s.borderRadius = r + pad + 'px'; U.screen.style.borderRadius = r + 'px';
    U.frame.classList.toggle('tight', sh < 330);
    U.bar.style.translate = `0 ${-Math.max(0, Math.floor((U.view.clientHeight - sh - pad * 2) / 2))}px`;     // right under the phone
    sharpen(true);
  }
  function expand(on) {
    if (!U || expanded === on) return;
    if (on && !U.pic) return;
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
      if (!drives()) { hint(); return; }
      focusPhone(true);
      if (e.pointerType === 'mouse' && e.button === 2) { nav('back'); return; }
      if (e.pointerType === 'mouse' && e.button === 1) { nav('home'); return; }
      if (e.button !== 0 || T || U.anim?.playState === 'running') return;
      const at = place(e); T = { id: e.pointerId, ...at, sx: at.x, sy: at.y, raf: 0 };
      try { scr.setPointerCapture(e.pointerId); } catch (err) {}
      send({ t: 'touch', a: 0, ...at });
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
    const a = document.activeElement;
    if (a !== U.type) {
      if (!meant && a && (/^(INPUT|TEXTAREA|SELECT)$/.test(a.tagName) || a.isContentEditable)) return;
      U.byHover = !meant; U.type.focus({ preventScroll: true });
    } else if (meant) U.byHover = false;
  }

  const KEYS = { Enter: 'enter', Backspace: 'backspace', Delete: 'delete', Tab: 'tab', ArrowLeft: 'left', ArrowRight: 'right', ArrowUp: 'up', ArrowDown: 'down',
    Home: 'home', End: 'end', PageUp: 'pageup', PageDown: 'pagedown' };
  function type(s) {
    s = s.replace(/\r\n?/g, '\n');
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
  /* clicked, but this is only for looking: point to the card that says how to change that */
  function hint() { const c = U.cards.querySelector('.mctl'); if (!c || c.classList.contains('nudge')) return; c.classList.add('nudge'); setTimeout(() => c.classList.remove('nudge'), 700);
    if (expanded) H.toast(D.control === 'off' ? 'View only. Press Ask the phone first.' : 'View only. Set up control first.'); }

  /* ================================================================ what is on the page */
  /* Live, but the way from here to the picture broke: the laptop has nothing to start, only this page has to connect again. */
  const start = () => { if (D.state === 'live' && P && P.ended && D.ws) { leave(); join(D.ws); render(); } else call('mirror_start'); }, stop = () => call('mirror_stop');
  function call(name) {
    if (!U || U.busy) return; U.busy = true; paintBusy();
    const done = () => { if (U) { U.busy = false; paintBusy(); } };
    clearTimeout(U.busyTimer); U.busyTimer = setTimeout(done, name === 'mirror_setup' ? 4000 : 1500);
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
      case 'away': return ['phone', 'Open SyncPad on the phone', D.why === 'lost' ? 'The connection was lost. It comes back by itself.' : `${n} connects by itself.`];
      case 'old': return ['up', 'Update SyncPad on the phone', 'There: More, Settings, Check now.'];
      case 'asking': return ['phone', 'Tap Start on the phone', 'Android asks there each time.', 'Cancel', 'stop', true];
      case 'denied': return ['phone', 'Not shared', 'The question on the phone was closed. Start asks again.', 'Start', 'start'];
      case 'stopped': { const [a, b] = LOST[D.why] || LOST.lost; return [D.why === 'locked' ? 'lock' : 'phone', a, b, 'Start', 'start']; }
      case 'live': if (P && P.ended) return ['phone', ...LOST.error, 'Start', 'start'];
        if (D.locked) return ['lock', 'The phone is locked', 'Unlock it and the picture comes back.', 'Stop', 'stop', true];
        return ['', 'Waiting for the picture', ''];
      default: return ['phone', n, 'Shows its screen here, live.', 'Start', 'start'];
    }
  }
  const card = (k, v, m, cls = '') => `<div class="card ${cls}"><div class="k">${k}</div><div class="v sm">${v}</div>${m}</div>`;
  function cardsHtml() {
    const live = D.state === 'live' && !(P && P.ended), c = D.control; let html = '';
    if (live) html += card('Right now', `<span class="mdot"></span>Live`, `<div class="m" data-line></div>`);
    if (c === 'none' && ['ready', 'live', 'stopped'].includes(D.state)) html += card('Control', 'Set up control', `<div class="mway"><b>With the cable</b><small>Feels best. Needs USB debugging, once after each phone restart.</small><button class="btn sm primary" data-do="setup">Set up over the cable</button></div>
      <div class="mway"><b>Without a cable</b><small>In SyncPad on the phone: More, Share screen, install the SyncPad Control add-on.</small></div>`, 'mctl');
    else if (c === 'off' && live) html += card('Control', 'View only', '<div class="m">To click and type here, allow it on the phone once.</div><button class="btn sm primary" data-do="ask">Ask the phone</button><div class="m masked" hidden>Look at the phone and tap <b>Allow</b>. No question there? Open SyncPad on the phone, then <b>More</b>, <b>Share screen</b>, and turn on <b>Let my laptop control this phone</b>.</div>', 'mctl');
    else if (live && D.locked) html += card('Control', 'Waits for the phone', '<div class="m">It goes on when the phone is unlocked.</div>');
    else if (live && drives()) html += card('Control', 'Use it like a touchscreen', `<div class="m mkeys"><span>Click, hold and drag</span><i>Tap, press, swipe</i><span>Right button</span><i>Back</i><span>Middle button</span><i>Home</i><span>Wheel</span><i>Scroll</i><span>Keyboard</span><i>Types on the phone</i></div>${c === 'addon' && D.via === 'USB' ? '<button class="btn sm" data-do="setup">Use the cable, it feels better</button>' : ''}`);
    else if (!live && D.state !== 'none') html += card('How', 'Start here, agree on the phone', '<div class="m">Nothing is shown until you tap Start in Android’s own question. You can stop from either side.</div>');
    return html + '<p class="note mnote">Protected apps, such as banking and passwords, stay black.</p>';
  }
  const put = (el, html) => { if (el._html !== html) { el._html = html; el.innerHTML = html; return true; } };

  function render() {
    if (!U) return;
    const live = D.state === 'live' && !(P && P.ended) && !noVideo, shown = live && U.pic && !D.locked;
    if (!shown && expanded) { expanded = false; U.root.classList.remove('exp'); fit(); }
    U.root.dataset.state = D.state; U.root.classList.toggle('live', live); U.root.classList.toggle('shown', shown); U.root.classList.toggle('drives', drives());
    U.sub.textContent = live && D.name ? `${D.name}, live on this laptop` : 'See and use your phone from this laptop';
    if (!shown) {
      const [ic, title, text, button, act, quiet] = screenText(), e = H.esc, had = U.over.contains(document.activeElement);
      const changed = put(U.over, `<div class="mmsg"><span class="mic">${ic ? icon(ic) : '<span class="spin"></span>'}</span><b>${e(title)}</b>${text ? `<p>${e(text)}</p>` : ''}${button ? `<button class="btn ${quiet ? 'mquiet' : 'primary'}" data-do="${act}">${e(button)}</button>` : ''}</div>`);
      if (changed) { U.busy = false; if (had) U.over.querySelector('button')?.focus(); }
    }
    U.over.inert = shown;
    if (put(U.cards, cardsHtml())) U.busy = false;
    U.bar.inert = !live;
    U.bar.querySelectorAll('[data-nav]').forEach(b => { b.disabled = !drives(); });
    const x = U.bar.querySelector('[data-expand]'), label = expanded ? 'Shrink (Esc)' : 'Expand';
    x.disabled = !shown; x.title = label; x.setAttribute('aria-label', label); put(x, icon(expanded ? 'shrink' : 'expand'));
    const typing = drives() && shown; U.type.disabled = !typing;
    U.canvas.setAttribute('aria-label', `The screen of ${D.name || 'the phone'}`);
    paintBusy(); line();
  }
  function line() {
    if (!U || D.state !== 'live') return;
    const bits = [D.via, P && U.pic ? (P.fps ? `${P.fps} fps` : 'still') : ''].filter(Boolean).join(' · ');
    U.root.querySelectorAll('[data-line]').forEach(e => { if (e.textContent !== bits) e.textContent = bits; e.title = [ST.ms != null ? `Decoding takes ${Math.round(ST.ms)} ms` : '', sound.line()].filter(Boolean).join('\n'); });
  }

  const barButton = (attr, ic, label, cls = '') => `<button class="mbtn ${cls}" ${attr} aria-label="${label}" title="${label}">${icon(ic)}</button>`;
  function mount(el, helpers) {
    if (U) unmount();
    H = { api: () => Promise.resolve(null), toast: () => {}, svg: () => '', esc: s => String(s ?? '').replace(/[&<>"']/g, c => `&#${c.charCodeAt(0)};`), ...helpers };
    el.innerHTML = `<div class="mir">
      <header class="ph"><h1>Phone screen</h1><p class="sub" data-sub></p></header>
      <div class="mmain">
        <div class="mview"><div class="mframe"><div class="mscreen"><canvas width="2" height="2" role="img"></canvas><div class="mover" role="status"></div>
          <textarea class="mtype" aria-label="Phone screen. What you type goes to the phone. Shift Tab leaves." autocomplete="off" autocorrect="off" autocapitalize="off" spellcheck="false" disabled></textarea></div></div></div>
        <div class="mbar" role="toolbar" aria-label="Phone buttons">${barButton('data-nav="back"', 'back', 'Back')}${barButton('data-nav="home"', 'home', 'Home')}${barButton('data-nav="recents"', 'recents', 'Recent apps')}${barButton('data-nav="notifications"', 'bell', 'Notifications')}
          <span class="msep"></span>${sound.bar}${barButton('data-expand', 'expand', 'Expand')}${barButton('data-do="stop"', 'stop', 'Stop', 'mstop')}<span class="mlive" data-line></span></div>
      </div>
      <div class="mside"><div class="mcards"></div><div class="mcards msnd" role="status"></div><p class="mother">${icon('laptop')}<span id="s-now">Your phone is not viewing this laptop</span></p></div>
    </div>`;
    const q = s => el.querySelector(s), root = q('.mir');
    U = { el, root, page: el.closest('.page'), sub: q('[data-sub]'), view: q('.mview'), frame: q('.mframe'), screen: q('.mscreen'), canvas: q('canvas'), over: q('.mover'), type: q('.mtype'),
      bar: q('.mbar'), cards: q('.mcards'), ctx: null, pic: false, raf: 0, sw: 0, vw: 0, vh: 0, drawnAt: 0, byHover: false, busy: false, off: [] };
    U.ctx = U.canvas.getContext('2d', { alpha: false, desynchronized: true });
    U.page?.classList.add('mirpage');
    pointers(U.screen); keyboard(U.type); sound.mount(root);
    U.bar.addEventListener('mousedown', e => { if (e.target.tagName !== 'INPUT' && U.frame.classList.contains('typing')) e.preventDefault(); });      // the keys stay with the phone
    root.addEventListener('click', e => {
      const b = e.target.closest('button'); if (!b || b.disabled) return;
      if (b.dataset.nav) nav(b.dataset.nav); else if (b.dataset.sound) sound.click(b.dataset.sound); else if ('expand' in b.dataset) expand(!expanded);
      else if (b.dataset.do === 'pair') window.SP && window.SP.go && window.SP.go('phones');
      else if (b.dataset.do === 'start') start(); else if (b.dataset.do === 'stop') stop(); else if (b.dataset.do === 'setup') call('mirror_setup');
      else if (b.dataset.do === 'ask') { H.api('mirror_ask'); b.textContent = 'Ask again'; b.parentElement.querySelector('.masked').hidden = false; }
    });
    const on = (t, n, f, o) => { t.addEventListener(n, f, o); U.off.push(() => t.removeEventListener(n, f, o)); };
    on(window, 'blur', release); on(document, 'visibilitychange', watchPause);
    on(document, 'keydown', e => { if (e.key === 'Escape' && expanded && seen() && !document.querySelector('.palette.open,.sheet.open')) { e.preventDefault(); e.stopPropagation(); expand(false); } }, true);
    const ro = new ResizeObserver(() => fit()); ro.observe(U.view); ro.observe(root); U.off.push(() => ro.disconnect());
    if (U.page) { const mo = new MutationObserver(watchPause); mo.observe(U.page, { attributes: true, attributeFilter: ['class'] }); U.off.push(() => mo.disconnect()); }
    if (!noVideo) VideoDecoder.isConfigSupported({ codec: 'avc1.64002A' }).then(r => { if (!r.supported) { noVideo = true; render(); } }).catch(() => {});
    fit(); render();
    if (P) { P.needKey = true; watchPause(); sync(); }        // the session goes on; this new page needs a whole picture
  }
  /* Takes the page away. A running session stays, paused, for the next mount. */
  function unmount() {
    if (!U) return;
    release(); const u = U; expanded = false;
    cancelAnimationFrame(u.raf); clearTimeout(u.again); clearTimeout(u.busyTimer); u.off.forEach(f => f()); u.anim?.cancel(); u.page?.classList.remove('mirpage');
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
  return { mount, unmount, state, stats };
})();
