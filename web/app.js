(() => {
  "use strict";
  const $ = (s, r = document) => r.querySelector(s), $$ = (s, r = document) => [...r.querySelectorAll(s)];
  const root = document.documentElement;
  const calm = matchMedia("(prefers-reduced-motion: reduce)").matches, small = matchMedia("(max-width: 880px)"), fine = matchMedia("(hover: hover) and (pointer: fine)").matches;
  const clamp = (v, a = 0, b = 1) => Math.min(b, Math.max(a, v)), mix = (a, b, t) => a + (b - a) * t, smooth = (t) => t * t * (3 - 2 * t);
  const lime = () => root.dataset.theme === "dark" ? "185,222,76" : "200,242,80";
  const icon = (n) => `<svg><use href="#i-${n}"/></svg>`;

  // ---- one frame loop; every part runs only while it is on screen and has something to do
  const parts = [];
  let raf = 0, before = 0;
  const frame = (now) => {
    raf = 0;
    if (document.hidden) { before = 0; return; }
    const dt = before ? Math.min(.04, (now - before) / 1000) : 1 / 60;
    let busy = false;
    for (const p of parts) if (p.seen && p.draw(now, dt)) busy = true;
    before = busy ? now : 0;
    if (busy) wake();
  };
  const wake = () => { if (!raf) raf = requestAnimationFrame(frame); };
  const part = (el, draw) => {
    const p = { seen: !el, draw };
    parts.push(p);
    if (el) new IntersectionObserver(([e]) => { p.seen = e.isIntersecting; if (p.seen) wake(); }, { rootMargin: "60px" }).observe(el);
    return p;
  };
  addEventListener("resize", wake, { passive: true }); addEventListener("scroll", wake, { passive: true });
  document.addEventListener("visibilitychange", wake);
  // A spring by damping ratio and response, as in the app: it can be caught and sent elsewhere at any moment.
  const spring = (x, damping = 1, response = .35) => ({
    x, to: x, v: 0, damping, response,
    go(to, damping = 1, response = .35) { this.to = to; this.damping = damping; this.response = response; wake(); },
    set(x) { this.x = this.to = x; this.v = 0; },
    step(dt) {
      if (calm) { this.x = this.to; this.v = 0; return false; }
      const k = (2 * Math.PI / this.response) ** 2, c = 4 * Math.PI * this.damping / this.response;
      for (let i = 0, h = dt / 4; i < 4; i++) { this.v += (k * (this.to - this.x) - c * this.v) * h; this.x += this.v * h; }
      if (Math.abs(this.to - this.x) < .0008 * (1 + Math.abs(this.to)) && Math.abs(this.v) < .02 * (1 + Math.abs(this.to))) { this.x = this.to; this.v = 0; return false; }
      return true;
    },
  });
  const project = (v, d = .996) => v / 1000 * d / (1 - d);
  const track = () => { const h = []; return { add(e) { h.push([e.timeStamp, e.clientX, e.clientY]); if (h.length > 6) h.shift(); }, clear() { h.length = 0; },
    speed(now) { const a = h[0], b = h.at(-1); if (!a || now - b[0] > 90) return [0, 0]; const t = Math.max(24, b[0] - a[0]) / 1000, v = (i) => clamp((b[i] - a[i]) / t, -4500, 4500); return [v(1), v(2)]; } }; };
  const canvas = (c) => {
    const d = Math.min(devicePixelRatio || 1, 2), w = c.clientWidth, h = c.clientHeight;
    if (c.width !== Math.round(w * d) || c.height !== Math.round(h * d)) { c.width = Math.round(w * d); c.height = Math.round(h * d); }
    const g = c.getContext("2d"); g.setTransform(d, 0, 0, d, 0, 0); g.clearRect(0, 0, w, h);
    return [g, w, h];
  };
  // ---- the page is the pad: its dots wake up near the pointer, as they do in the app, and waves cross them
  const waves = [], near = { x: -999, y: -999, k: spring(0) };
  const ripple = (x, y, big = 1) => { if (calm) return; waves.push({ x, y, t: performance.now(), big }); wake(); };
  const PRESS = "a, button, summary, input, dialog, .hero-phone, .phdv, .shot, .vph, .cross";
  if (fine && !calm) {
    addEventListener("pointermove", (e) => { near.x = e.clientX; near.y = e.clientY; near.k.go(e.target.closest?.(PRESS) ? 0 : 1, 1, .3); }, { passive: true });
    root.addEventListener("pointerleave", () => near.k.go(0));
    addEventListener("pointerdown", (e) => { if (!e.button && !e.target.closest(PRESS)) ripple(e.clientX, e.clientY, .45); }, { passive: true });
  }
  if (!fine) addEventListener("click", (e) => { if (!e.target.closest(PRESS)) ripple(e.clientX, e.clientY, .45); });
  part(null, (now, dt) => { while (waves.length && now - waves[0].t > 1500) waves.shift(); return near.k.step(dt) || waves.length > 0; });
  $$(".field").forEach((c) => {
    const own = c.matches(".page"), all = !!c.closest(".keys");
    let used = true, look = "";
    part(own ? null : c.parentElement, (now) => {
      const spot = near.k.x > .01, is = `${root.dataset.theme}${c.clientWidth},${c.clientHeight}`;
      if (!spot && !waves.length && !used && is === look) return false;
      const [g, w, h] = canvas(c), q = c.getBoundingClientRect(), S = 26, L = own && root.dataset.theme === "light" ? "138,176,22" : lime();
      used = spot || waves.length > 0; look = is;
      const dot = (x, y, n) => { g.fillStyle = `rgba(${L},${.2 + .75 * n})`; g.beginPath(); g.arc(x, y, 1.2 + 1.9 * n, 0, 7); g.fill(); };
      const around = (x, y, r, f) => {
        for (let b = Math.max(0, Math.floor((y - r) / S)) * S + S / 2; b < Math.min(h, y + r); b += S)
          for (let a = Math.max(0, Math.floor((x - r) / S)) * S + S / 2; a < Math.min(w, x + r); a += S) { const n = f(a, b); if (n > .03) dot(a, b, n); }
      };
      if (all) { g.fillStyle = "rgba(150,150,135,.17)"; for (let y = S / 2; y < h; y += S) for (let x = S / 2; x < w; x += S) { g.beginPath(); g.arc(x, y, 1.2, 0, 7); g.fill(); } }
      const nx = near.x - q.left, ny = near.y - q.top;
      if (spot) around(nx, ny, 125, (a, b) => (1 - Math.hypot(a - nx, b - ny) / 125) * near.k.x);
      for (const v of waves) {
        const t = clamp((now - v.t) / 1500), r = 1500 * v.big * (1 - (1 - t) ** 2.2), band = 90 * (.5 + v.big), x = v.x - q.left, y = v.y - q.top;
        around(x, y, r + band, (a, b) => Math.max(0, 1 - Math.abs(Math.hypot(a - x, b - y) - r) / band) * (1 - t) ** 1.4);
      }
      return false;                    // the part above keeps the frames coming
    });
  });

  // ---- a mouse wheel glides. Touchpads, touch and keys are smooth already, so they are left alone.
  if (!calm) {
    const gl = { on: false, to: 0, pos: 0, last: 0 }, jump = (y) => scrollTo({ top: y, behavior: "instant" });
    const roll = (now) => {
      if (!gl.on) return;
      if (Math.abs(scrollY - gl.pos) > 3) { gl.on = false; return; }        // something else scrolled
      gl.pos += (gl.to - gl.pos) * (1 - Math.exp(-clamp(now - gl.last, 0, 50) / 95)); gl.last = now;
      if (Math.abs(gl.to - gl.pos) < .6) { jump(gl.to); gl.on = false; return; }
      jump(gl.pos); requestAnimationFrame(roll);
    };
    const inner = (t) => { for (let e = t; e && e !== document.body; e = e.parentElement) if (e.scrollHeight > e.clientHeight + 1 && /auto|scroll/.test(getComputedStyle(e).overflowY)) return true; return false; };
    addEventListener("wheel", (e) => {
      if (e.defaultPrevented || e.ctrlKey || e.shiftKey || e.metaKey || !e.deltaY || $("dialog[open]")) return;
      if (!(e.deltaMode === 1 || (Math.abs(e.wheelDeltaY) >= 120 && e.wheelDeltaY % 120 === 0))) { gl.on = false; return; }
      if (inner(e.target)) return;
      e.preventDefault();
      if (!gl.on) { gl.on = true; gl.to = gl.pos = scrollY; gl.last = performance.now(); requestAnimationFrame(roll); }
      gl.to = clamp(gl.to + (e.deltaMode === 1 ? e.deltaY * 34 : e.deltaY), 0, root.scrollHeight - innerHeight);
    }, { passive: false });
    for (const t of ["keydown", "pointerdown", "touchstart"]) addEventListener(t, () => { gl.on = false; }, { passive: true });
  }

  // ---- the page's own pointer: the arrow is exact, the ring follows and wraps what it can press
  if (fine && !calm) {
    const o = document.createElement("div"); o.className = "aura"; o.setAttribute("aria-hidden", "true");
    document.body.append(o); document.body.insertAdjacentHTML("beforeend", '<svg class="ptr" viewBox="0 0 24 30" aria-hidden="true"><path d="M2 2v21.5l5.4-5 3.7 8.6 4-1.7-3.7-8.4h7.6z"/></svg>');
    const p = $(".ptr"), m = { x: 0, y: 0 }, v = { x: 0, y: 0, w: 38, h: 38, r: 19 };
    const HUG = ".btn, .top a, .top button, .seg button, .grid button, .tools button, .c-go, .c-pin, .ask button, .modes button, summary, .sum, footer a, .fine a, dd a, details a", SNUG = ".btn, .top a, .top button, .seg button, .grid button, .tools button";
    let hug = null, on = false, down = false, pull = false;
    const look = () => {
      const t = document.elementFromPoint(m.x, m.y);
      root.classList.toggle("away", !t || !!t.closest(".hero-phone, .cross, input"));
      const h = t?.closest(HUG); hug = h?.matches(".modes button") ? $("b", h) : h || null;
      pull = !hug && !!t?.closest(".rail, .phdv, .shot:not(:disabled)");
      o.classList.toggle("hug", !!hug); o.classList.toggle("pull", pull);
      o.classList.toggle("lit", root.dataset.theme === "dark" || !!t?.closest(".stage, .top, footer, .win-t, .mine") && !t.closest(".lime, .card, .tools"));
    };
    const move = (e) => {
      const mouse = e.pointerType === "mouse" && !$("dialog[open]");       // the search opens above everything, so there the usual pointer serves
      root.classList.toggle("own", mouse); if (!mouse) return;
      m.x = e.clientX; m.y = e.clientY;
      if (!on) { on = true; v.x = m.x - 19; v.y = m.y - 19; }
      look(); p.style.transform = `translate(${m.x - 1.7}px,${m.y - 1.7}px) scale(${down ? .86 : 1})`; wake();
    };
    addEventListener("pointermove", move, { passive: true });
    addEventListener("pointerdown", (e) => { down = true; move(e); }, { passive: true });
    for (const t of ["pointerup", "pointercancel"]) addEventListener(t, (e) => { down = false; move(e); }, { passive: true });
    root.addEventListener("pointerleave", () => root.classList.add("away"));
    addEventListener("scroll", () => { if (on) look(); }, { passive: true });
    part(null, (_, dt) => {
      if (!on || !root.classList.contains("own")) return false;
      let s = pull ? (down ? 52 : 68) : down ? 30 : 38, g = { x: m.x - s / 2, y: m.y - s / 2, w: s, h: s, r: s / 2 };
      if (hug?.isConnected) {
        const b = hug.getBoundingClientRect(), a = hug.matches(SNUG) ? (hug.closest(".top, .seg") ? 2 : 5) : 7;
        const lx = clamp((m.x - b.left) / b.width) - .5, ly = clamp((m.y - b.top) / b.height) - .5;      // it leans a little towards the pointer: held, not snapped
        g = { x: b.left - a + lx * 6, y: b.top - a + ly * 5, w: b.width + 2 * a, h: b.height + 2 * a };
        g.r = Math.min(g.h / 2, (parseFloat(getComputedStyle(hug).borderTopLeftRadius) || 10) + a);
      }
      const k = 1 - Math.exp(-dt * 1000 / (hug ? 58 : 66));
      let far = 0;
      for (const n in g) { v[n] += (g[n] - v[n]) * k; far = Math.max(far, Math.abs(g[n] - v[n])); }
      o.style.transform = `translate(${v.x}px,${v.y}px)`; o.style.width = `${v.w}px`; o.style.height = `${v.h}px`; o.style.borderRadius = `${v.r}px`;
      return far > .15;
    });
  }

  let toastEnd = 0;
  const toast = (t) => { $(".toast")?.remove(); const d = document.createElement("div"); d.className = "toast"; d.setAttribute("role", "status"); d.textContent = t; ($("dialog[open]") || document.body).append(d); clearTimeout(toastEnd); toastEnd = setTimeout(() => d.remove(), 2300); };

  // ---- the lime pill that springs between tabs
  const pill = (box, scope = box) => {
    const el = $(":scope > .ind", box), s = { x: spring(0), y: spring(0), w: spring(0), h: spring(0) };
    let on = null, shown = false;
    const to = (item, jump) => {
      if (!item) { shown = false; el.style.setProperty("--o", 0); return; }
      const goal = { x: item.offsetLeft, y: item.offsetTop, w: item.offsetWidth, h: item.offsetHeight };
      for (const k in s) jump || !shown ? s[k].set(goal[k]) : s[k].go(goal[k], 1, .34);
      shown = true; el.style.setProperty("--o", 1); wake();
    };
    part(scope, (_, dt) => {
      let busy = false;
      for (const k in s) { busy = s[k].step(dt) || busy; el.style.setProperty(`--${k}`, `${s[k].x.toFixed(2)}px`); }
      return busy;
    });
    addEventListener("resize", () => to(on, true));
    document.fonts?.ready.then(() => to(on, true));
    return (item) => { if (item === on) return; on?.classList.remove("on"); on?.removeAttribute("aria-current"); on = item; item?.classList.add("on"); to(item); };
  };

  // ---- light and dark: it spreads from where it was pressed
  const theme = (x, y) => {
    const next = root.dataset.theme === "dark" ? "light" : "dark";
    const apply = () => { root.dataset.theme = next; root.dataset.own = "1"; wake(); };
    try { localStorage.setItem("syncpad-theme", next); } catch {}
    if (calm || !document.startViewTransition) return apply();
    const t = document.startViewTransition(apply), r = Math.hypot(Math.max(x, innerWidth - x), Math.max(y, innerHeight - y));
    t.ready.then(() => root.animate({ clipPath: [`circle(0 at ${x}px ${y}px)`, `circle(${r}px at ${x}px ${y}px)`] }, { duration: 620, easing: "cubic-bezier(.4, 0, .1, 1)", pseudoElement: "::view-transition-new(root)" })).catch(() => {});
  };
  const middle = (b) => { const r = b.getBoundingClientRect(); return [r.left + r.width / 2, r.top + r.height / 2]; };
  $("[data-theme-toggle]").addEventListener("click", (e) => theme(...middle(e.currentTarget)));

  // ---- which section the bar is in
  {
    const nav = pill($(".nav"), null), tab = pill($(".tabbar"), null);
    const links = $$(".nav a"), tabs = $$(".tabbar a"), by = (l, id) => l.find((a) => a.hash === `#${id}`);
    const spot = { hero: [null, "top"], connect: ["connect", "connect"], does: ["does", "does"], mirror: ["mirror", "does"], link: ["link", "link"], phones: ["phones", "does"], clips: [null, "does"], deck: [null, "does"], safe: ["safe", "download"], download: [null, "download"], faq: [null, "download"] };
    const seen = new Map($$("main > section").map((s) => [s, spot[s.id || s.className]]));
    const io = new IntersectionObserver((es) => es.forEach((e) => { if (!e.isIntersecting) return; const [a, b] = seen.get(e.target) || []; nav(by(links, a)); tab(by(tabs, b)); }), { rootMargin: "-46% 0px -53.9% 0px" });
    seen.forEach((_, s) => io.observe(s));
    document.addEventListener("click", (e) => {
      const l = e.target.closest?.('a[href^="#"]'), to = l && $(l.hash);
      if (!to || e.metaKey || e.ctrlKey) return;
      if (to.matches("details")) to.open = true;
      if (l.hash === "#top") { e.preventDefault(); scrollTo({ top: 0 }); history.replaceState(null, "", location.pathname); return; }
      to.setAttribute("tabindex", "-1"); to.focus({ preventScroll: true });
    });
  }

  // ---- the opening: drag on the phone, and the pointer moves on the laptop. Its sun is this page's.
  {
    const stage = $(".play"), lcd = $(".lcd"), cur = $(".laptop .cursor"), pad = $(".touch"), finger = $(".finger"), phone = $(".hero-phone"), w = $(".w"), hits = $$("[data-hit]", w);
    const tabs = pill($(".w-n"), stage);
    const st = { cx: .5, cy: .62, fx: .4, fy: .6, mine: false, down: false, last: 0 };
    let hot = null, was = "";
    const page = (p) => { w.dataset.page = p; tabs(hits.find((h) => h.dataset.hit === p)); };
    page("home");
    const under = () => {
      const r = lcd.getBoundingClientRect(), x = r.left + lcd.clientLeft + st.cx * lcd.clientWidth, y = r.top + lcd.clientTop + st.cy * lcd.clientHeight, far = r.width * .012;
      const h = hits.find((b) => { const q = b.getBoundingClientRect(); return x > q.left - far && x < q.right + far && y > q.top - far && y < q.bottom + far; }) || null;
      if (h !== hot) { hot?.classList.remove("hot"); h?.classList.add("hot"); hot = h; }
      return [x, y];
    };
    const place = () => {
      cur.style.transform = `translate(${st.cx * lcd.clientWidth}px,${st.cy * lcd.clientHeight}px)`;
      finger.style.transform = `translate(${st.fx * pad.clientWidth}px,${st.fy * pad.clientHeight}px)`;
      under();
    };
    const tap = (own) => {
      finger.classList.remove("tap"); void finger.offsetWidth; finger.classList.add("tap");
      cur.classList.add("dn"); setTimeout(() => cur.classList.remove("dn"), 130);
      const [x, y] = under();
      if (hot?.dataset.hit === "sun") { if (own) theme(x, y); } else if (hot) page(hot.dataset.hit);
    };
    const on = (e) => { const r = pad.getBoundingClientRect(); return [clamp((e.clientX - r.left) / r.width), clamp((e.clientY - r.top) / r.height), r]; };
    let prev = null, from = null;
    const start = (e) => { st.mine = true; st.last = performance.now(); [st.fx, st.fy] = on(e); prev = [e.clientX, e.clientY]; wake(); };
    phone.addEventListener("pointerenter", (e) => { if (e.pointerType === "mouse") start(e); });
    phone.addEventListener("pointerdown", (e) => { try { phone.setPointerCapture(e.pointerId); } catch {} start(e); st.down = true; from = [e.clientX, e.clientY, performance.now()]; e.preventDefault(); });
    phone.addEventListener("pointermove", (e) => {
      if (!prev || (e.pointerType !== "mouse" && !st.down)) return;
      const [x, y, r] = on(e), dx = e.clientX - prev[0], dy = e.clientY - prev[1];
      const gain = .85 + Math.min(1.5, Math.hypot(dx, dy) / 14);           // slow is precise, fast crosses the screen
      st.cx = clamp(st.cx + dx / r.width * .5 * gain, .005, .98); st.cy = clamp(st.cy + dy / r.width * .8 * gain, .005, .96);
      st.fx = x; st.fy = y; prev = [e.clientX, e.clientY]; st.last = performance.now();
      phone.classList.add("used"); wake();
    });
    const end = (e) => {
      if (st.down && from && e.type === "pointerup" && performance.now() - from[2] < 320 && Math.hypot(e.clientX - from[0], e.clientY - from[1]) < 10) tap(true);
      st.down = false; st.last = performance.now(); if (e.pointerType !== "mouse") prev = null;
    };
    phone.addEventListener("pointerup", end); phone.addEventListener("pointercancel", end);
    // Pressing the laptop itself works too: the pointer goes there.
    lcd.addEventListener("pointerup", (e) => {
      const r = lcd.getBoundingClientRect();
      st.cx = clamp((e.clientX - r.left - lcd.clientLeft) / lcd.clientWidth); st.cy = clamp((e.clientY - r.top - lcd.clientTop) / lcd.clientHeight);
      st.mine = true; st.last = performance.now(); place(); tap(true); wake();
    });

    // Until someone takes over it looks around by itself. It never changes the theme: that is the visitor's to do.
    let leg = null, n = 0, rest = 0;
    const TOUR = ["laps", "files", "screen", "home"];
    part(stage, (now) => {
      if (st.mine && !st.down && now - st.last > 6000) { st.mine = false; leg = null; n = n < 8 ? n : 4; rest = now + 300; }
      if (!st.mine && !calm) {
        if (!rest) rest = now + 1500;
        if (!leg && now > rest && n < 8) {
          const q = hits.find((h) => h.dataset.hit === TOUR[n % TOUR.length]).getBoundingClientRect(), r = lcd.getBoundingClientRect();
          leg = { t: now, a: [st.cx, st.cy], b: [(q.left + q.width * .55 - r.left) / r.width, (q.top + q.height * .5 - r.top) / r.height], did: false };
        }
        if (leg) {
          const t = (now - leg.t) / 1100, k = smooth(clamp(t)), out = smooth(clamp((t - 1.5) / 1));
          if (t > 1.15 && !leg.did) { leg.did = true; tap(false); }
          st.cx = mix(mix(leg.a[0], leg.b[0], k), .56, out); st.cy = mix(mix(leg.a[1], leg.b[1], k), .6, out);
          if (t > 2.5) { leg = null; n++; rest = now + 1300; }
        }
        st.fx = clamp(.5 + (st.cx - .5) * 1.2, .12, .88); st.fy = clamp(.42 + (st.cy - .4) * .7, .12, .86);
      }
      const is = `${st.cx},${st.cy},${st.fx},${st.fy}`;
      if (is !== was) { was = is; place(); }
      return !calm && (st.mine || n < 8 || !!leg);          // two rounds, then it rests until someone comes
    });
    place(); addEventListener("resize", place);
  }

  // ---- near and far: drag the phone away and the way it is connected changes
  {
    const box = $(".reach"), c = $(".wire"), lap = $(".reach .lapdv"), ph = $(".phdv"), tag = $(".tag"), words = $$(".word span", box), btns = $$(".modes button"), NAMES = ["USB", "Bluetooth", "Wi-Fi", "Internet"];
    const x = spring(0), y = spring(0), vel = track();
    let held = null, at = -1, W = 0, H = 0;
    const stop = (i) => mix(small.matches ? .55 : .4, small.matches ? .9 : .925, i / 3);
    const set = (i) => { if (i === at) return; at = i; btns.forEach((b, n) => { b.classList.toggle("on", n === i); b.setAttribute("aria-pressed", String(n === i)); }); tag.textContent = NAMES[i]; };
    const nearest = (v) => [0, 1, 2, 3].reduce((a, i) => Math.abs(stop(i) - v) < Math.abs(stop(a) - v) ? i : a, 0);
    const go = (i, bounce, vx = 0) => { x.v = vx || x.v; x.go(stop(i), bounce ? .78 : 1, .45); y.go(0, .8, .45); };
    x.set(stop(0)); set(0);
    btns.forEach((b, i) => b.addEventListener("click", () => go(i)));
    ph.addEventListener("pointerdown", (e) => { ph.setPointerCapture(e.pointerId); held = [e.clientX - x.x * W, e.clientY - y.x * H]; vel.clear(); vel.add(e); x.v = y.v = 0; ph.classList.add("held"); e.preventDefault(); wake(); });
    ph.addEventListener("pointermove", (e) => {
      if (!held) return;
      vel.add(e);
      const lo = stop(0), hi = stop(3), v = (e.clientX - held[0]) / W, soft = (o) => o * .35;       // past the ends it gives, but less and less
      x.set(v < lo ? lo + soft(v - lo) : v > hi ? hi + soft(v - hi) : v); y.set(clamp((e.clientY - held[1]) / H, -.7, .7) * .45); wake();
    });
    const end = (e) => { if (!held) return; held = null; ph.classList.remove("held"); const [vx, vy] = vel.speed(e.timeStamp); y.v = vy / H; go(nearest(x.x + project(vx, .994) / W), Math.abs(vx) > 350, vx / W); };
    ph.addEventListener("pointerup", end); ph.addEventListener("pointercancel", end);
    part(box, (now, dt) => {
      const [g, w, h] = canvas(c), t = now / 1000, L = lime();
      W = w; H = h;
      if (!held) { x.step(dt); y.step(dt); }
      set(nearest(x.x));
      const pw = ph.offsetWidth, phh = ph.offsetHeight, px = x.x * w, py = h * .5 + y.x * h;
      ph.style.transform = `translate(${px - pw / 2}px,${py - phh / 2}px) rotate(${clamp(x.v * 3, -9, 9)}deg)`;
      const lx = lap.offsetLeft + lap.offsetWidth, a = lx + 10, b = px - pw / 2 - 8, len = Math.max(1, b - a), my = h * .5;
      // The rings: how far each way reaches.
      const cx = lap.offsetLeft + lap.offsetWidth / 2;
      for (let i = 0; i < 3; i++) { const r = mix(stop(i), stop(i + 1), .5) * w - cx; g.beginPath(); g.arc(cx, my, r, 0, 7); g.strokeStyle = i < at ? `rgba(${L},.3)` : "rgba(160,160,145,.2)"; g.lineWidth = 1.5; g.setLineDash([3, 8]); g.stroke(); }
      g.setLineDash([]);
      let p = 0; for (let i = 0; i < 3; i++) p += clamp((x.x - stop(i)) / (stop(i + 1) - stop(i)));
      words.forEach((s, i) => { const d = p - i; s.style.setProperty("--o", clamp(1 - Math.abs(d) * 1.5).toFixed(3)); s.style.setProperty("--x", `${(-d * w * .42).toFixed(1)}px`); });
      const K = [0, 1, 2, 3].map((i) => clamp(1 - Math.abs(p - i) * 1.25)), amp = Math.min(h * .2, 70, len * .34);
      const line = (u) => mix(my, py, u) + Math.sin(u * Math.PI) * (amp * .8 * K[0] - amp * .35 * Math.abs(Math.sin(u * Math.PI * 4)) * K[1] + Math.sin(u * 17 - t * 5) * amp * .5 * K[2] - amp * 1.7 * K[3]);
      const path = () => { g.beginPath(); for (let i = 0; i <= 120; i++) g.lineTo(a + len * i / 120, line(i / 120)); };
      g.lineCap = g.lineJoin = "round";
      if (K[0] > .01) { path(); g.lineWidth = 7; g.strokeStyle = `rgba(100,103,92,${K[0]})`; g.stroke(); }
      if (K[1] > .01) for (let i = 0; i < 30; i++) { const u = (i + .5) / 30; g.beginPath(); g.arc(a + len * u, line(u), 2, 0, 7); g.fillStyle = `rgba(170,172,160,${.6 * K[1]})`; g.fill(); }
      if (K[2] > .01) { path(); g.lineWidth = 2.5; g.strokeStyle = `rgba(${L},${.8 * K[2]})`; g.stroke(); }
      if (K[3] > .01) { path(); g.setLineDash([1, 10]); g.lineWidth = 4; g.strokeStyle = `rgba(${L},${.8 * K[3]})`; g.stroke(); g.setLineDash([]); }
      for (let i = 0; i < 6; i++) { const u = (i / 6 + (calm ? 0 : t * .4)) % 1, f = Math.sin(u * Math.PI); g.beginPath(); g.arc(a + len * u, line(u), 2 + 3 * f, 0, 7); g.fillStyle = `rgba(${L},${.2 + .8 * f})`; g.fill(); }
      tag.style.transform = `translate(${a + len / 2 - tag.offsetWidth / 2}px,${line(.5) - tag.offsetHeight / 2 + clamp((220 - len) / 90) * 40}px)`;
      return !calm;
    });
    if (calm) btns.forEach((b) => b.addEventListener("click", wake));
  }

  // ---- what the phone does: a rail to push along
  {
    const rail = $(".rail"), cards = $$("article", rail), tabs = $$(".tabs button"), mark = pill($(".tabs"), $(".does")), vel = track();
    const left = (c) => c.offsetLeft - rail.offsetLeft - parseFloat(getComputedStyle(rail).scrollPaddingLeft || 0);
    const max = () => rail.scrollWidth - rail.clientWidth;
    let aim = 0, x0 = 0, s0 = 0, held = false, moved = false;
    const now = () => { const s = rail.scrollLeft, m = max(); if (s >= m - 4 && Date.now() > aim) return cards.length - 1; return cards.reduce((a, c, i) => Math.abs(Math.min(left(c), m) - s) < Math.abs(Math.min(left(cards[a]), m) - s) ? i : a, 0); };
    const show = (i) => { mark(tabs[i]); const b = tabs[i], p = b.parentElement; p.scrollTo({ left: b.offsetLeft - p.clientWidth / 2 + b.offsetWidth / 2, behavior: calm ? "auto" : "smooth" }); };
    let shown = -1;
    const sync = () => { if (Date.now() < aim) return; const i = now(); if (i !== shown) show(shown = i); };
    show(shown = 0);
    rail.addEventListener("scroll", sync, { passive: true }); rail.addEventListener("scrollend", () => { aim = 0; });
    tabs.forEach((b, i) => b.addEventListener("click", () => { aim = Date.now() + 900; show(shown = i); rail.scrollTo({ left: left(cards[i]), behavior: calm ? "auto" : "smooth" }); }));
    rail.addEventListener("pointerdown", (e) => { if (e.pointerType !== "mouse" || e.button) return; held = true; moved = false; x0 = e.clientX; s0 = rail.scrollLeft; vel.clear(); vel.add(e); });
    addEventListener("pointermove", (e) => { if (!held) return; vel.add(e); if (!moved && Math.abs(e.clientX - x0) < 6) return; moved = true; rail.classList.add("held"); rail.scrollLeft = s0 - (e.clientX - x0); });
    addEventListener("pointerup", (e) => {
      if (!held) return; held = false; if (!moved) return;
      const goal = rail.scrollLeft - project(vel.speed(e.timeStamp)[0], .995), m = max(), to = cards.map(left).map((v) => Math.min(v, m)).reduce((a, v) => Math.abs(v - goal) < Math.abs(a - goal) ? v : a);
      rail.scrollTo({ left: to, behavior: calm ? "auto" : "smooth" }); setTimeout(() => rail.classList.remove("held"), 520);
    });
  }

  // ---- the phones on the rail turn as they pass, and towards the pointer; each has a little scene of its own
  if (!calm) {
    const rail = $(".rail"), cards = $$("article", rail), FX = { pad: ["fing", "<i></i><i></i>"], deck: ["caps", "<b>Win</b><b>Shift</b><b>S</b>"], files: ["pics", "<i></i><i></i>"], share: ["sent", "trail-run-final.mp4<u><i></i></u>"] };
    cards.forEach((c) => { const f = FX[c.dataset.n]; if (!f) return; const d = document.createElement("div"); d.className = `fx ${f[0]}`; d.setAttribute("aria-hidden", "true"); d.innerHTML = f[1]; $(".stage", c).append(d); });
    const io = new IntersectionObserver((es) => es.forEach((e) => e.target.classList.toggle("go", e.isIntersecting)), { threshold: .35 }); cards.forEach((c) => io.observe(c));
    let over = null, lx = 0, ly = 0, was = "";
    const turn = () => {
      const r = rail.getBoundingClientRect(), is = `${rail.scrollLeft | 0},${r.top | 0},${over ? cards.indexOf(over) : ""},${lx.toFixed(2)},${ly.toFixed(2)}`;
      if (is === was) return false; was = is;
      const up = clamp((r.top + r.height * .4 - innerHeight * .5) / innerHeight, -.7, .7);
      cards.forEach((c) => {
        const q = c.getBoundingClientRect(), side = clamp((q.left + q.width / 2 - innerWidth / 2) / innerWidth, -.8, .8), s = $(".phone", c).style, land = c.matches(".land") ? .5 : 1;
        s.setProperty("--ry", `${(c === over ? lx * 26 : side * -26) * land}deg`); s.setProperty("--rx", `${(c === over ? ly * -20 : up * 24) * land}deg`); s.setProperty("--rz", c === over ? "24px" : "0px");
      });
      return false;
    };
    part(rail, turn); rail.addEventListener("scroll", wake, { passive: true });
    if (fine) { rail.addEventListener("pointermove", (e) => { over = e.target.closest("article"); if (over) { const q = $(".stage", over).getBoundingClientRect(); lx = clamp((e.clientX - q.left) / q.width) - .5; ly = clamp((e.clientY - q.top) / q.height) - .5; } wake(); }, { passive: true }); rail.addEventListener("pointerleave", () => { over = null; wake(); }); }
  }

  // ---- one phone, seen twice: what happens on one happens on the other
  {
    const box = $(".vph"), one = $(".pui", box), two = one.cloneNode(true), both = [one, two], real = $(".real"), snap = $(".snap"), win = $(".win-b");
    real.append(two);
    const NOTE = "Buy film for the camera.\n";
    let text = NOTE, full = "";
    const write = (s) => both.forEach((p) => { $(".p-n", p).textContent = s; });
    write(text);
    const open = (app, b) => {
      const n = b ? $$("[data-app]", one).indexOf(b) : 0;
      both.forEach((p) => { if (b) { const el = $(`[data-a=${app}]`, p); el.style.setProperty("--ox", n % 2 ? "74%" : "26%"); el.style.setProperty("--oy", n > 1 ? "84%" : "62%"); void el.offsetWidth; } if (app) p.dataset.app = app; else delete p.dataset.app; });
      full = app || "";
    };
    const dot = (e) => { const r = one.getBoundingClientRect(); both.forEach((p) => { const d = document.createElement("i"); d.className = "tapped"; d.style.left = `${(e.clientX - r.left) / r.width * 100}%`; d.style.top = `${(e.clientY - r.top) / r.height * 100}%`; p.append(d); setTimeout(() => d.remove(), 520); }); };
    const press = (b) => { const i = $$("[data-app]", one).indexOf(b); both.forEach((p) => $$("button[data-app]", p)[i].classList.add("dn")); };
    const lift = () => both.forEach((p) => $$(".dn", p).forEach((b) => b.classList.remove("dn")));
    one.addEventListener("pointerdown", (e) => { if (e.button) return; dot(e); const b = e.target.closest("[data-app]"); if (b && b !== one) press(b); });
    addEventListener("pointerup", lift); addEventListener("pointercancel", lift);
    one.addEventListener("click", (e) => { const b = e.target.closest("button[data-app]"); if (b) open(b.dataset.app, b); });
    box.addEventListener("contextmenu", (e) => { e.preventDefault(); dot(e); open(null); });
    box.addEventListener("keydown", (e) => {
      if (e.ctrlKey || e.metaKey || e.altKey) return;
      if (e.key === "Escape" && full) { e.preventDefault(); open(null); box.focus(); return; }
      if (e.key !== "Backspace" && e.key.length > 1 && e.key !== "Enter") return;
      if (full !== "notes") { if (e.key.length > 1 || e.key === " ") return; open("notes", $("button[data-app=notes]", one)); }
      e.preventDefault();
      text = e.key === "Backspace" ? text.slice(0, -1) : (text + (e.key === "Enter" ? "\n" : e.key)).slice(-150); write(text);
    });
    $(".tools").addEventListener("click", (e) => {
      const t = e.target.closest("button")?.dataset.t;
      if (t === "back" || t === "home") open(null);
      if (t === "pic") { const c = one.cloneNode(true); $("div", snap).replaceChildren(c); snap.classList.remove("on"); void snap.offsetWidth; snap.classList.add("on"); clearTimeout(snap.end); snap.end = setTimeout(() => snap.classList.remove("on"), 2600); }
    });
    if (fine && !calm) win.addEventListener("pointermove", (e) => { const r = win.getBoundingClientRect(); real.style.rotate = `${mix(8, 1, (e.clientX - r.left) / r.width)}deg`; }, { passive: true });
  }

  // ---- over the edge: the pointer walks from one laptop to the other
  {
    const box = $(".cross"), cur = $(".cursor", box), a = $(".a", box), b = $(".b", box), u = spring(.3, 1, .12), v = spring(.4, 1, .12);
    let mine = 0;
    const move = (e) => { const r = box.getBoundingClientRect(); u.go(clamp((e.clientX - r.left) / r.width), 1, .1); v.go(clamp((e.clientY - r.top) / r.height), 1, .1); mine = performance.now(); };
    box.addEventListener("pointermove", move); box.addEventListener("pointerdown", move);
    part(box, (now, dt) => {
      if (now - mine > 1600 && !calm) { const t = now / 1000; u.go(.5 + .36 * Math.sin(t * .8), 1, .5); v.go(.42 + .1 * Math.sin(t * 1.7), 1, .5); }
      u.step(dt); v.step(dt);
      const over = u.x > .5, l = over ? b : a, k = over ? (u.x - .5) * 2 : u.x * 2, y0 = l.offsetTop - l.offsetHeight / 2;
      box.classList.toggle("over", over); box.classList.toggle("near", Math.abs(u.x - .5) < .07);
      cur.style.transform = `translate(${l.offsetLeft + (.02 + .92 * k) * l.offsetWidth}px,${y0 + (.04 + .82 * v.x) * l.offsetHeight}px)`;
      return !calm;
    });
    if (!calm) { const io = new IntersectionObserver((es) => es.forEach((e) => e.target.classList.toggle("go", e.isIntersecting))); $$(".pic").forEach((p) => io.observe(p)); }
  }

  // ---- throw a picture from one phone to the other
  {
    const box = $(".toss"), shot = $(".shot"), A = $(".ta .slot"), B = $(".tb .slot"), yes = $(".ask .yes"), no = $(".ask .no"), say = $(".ask-t"), Q = say.textContent, vel = track();
    const x = spring(0), y = spring(0), s = spring(1), r = spring(-4);
    let held = null, state = "home", size = 0, slide = 0, moved = false;
    const spot = (el) => { const b = box.getBoundingClientRect(), q = el.getBoundingClientRect(); return [q.left - b.left + q.width / 2, q.top - b.top + q.height / 2, el.offsetWidth]; };
    const lay = () => { const [hx, hy, w] = spot(A); size = w; shot.style.width = `${w}px`; shot.style.height = `${w / 1.1}px`; if (state === "home" && !held) { x.set(hx); y.set(hy); } wake(); };
    const asks = (on) => { box.classList.toggle("asks", on); yes.disabled = no.disabled = !on; };
    const home = () => { state = "home"; const [hx, hy] = spot(A); x.go(hx, .78, .5); y.go(hy, .9, .45); s.go(1, 1, .3); r.go(-4, .7, .4); };
    const send = () => { state = "there"; const had = document.activeElement === shot; const [tx, ty, w] = spot(B); x.go(tx, .86, .45); y.go(ty, 1, .4); s.go(w / size * .82, .8, .4); r.go(4, .7, .4); shot.disabled = true; say.textContent = Q; setTimeout(() => { if (state === "there") { asks(true); if (had) yes.focus({ preventScroll: true }); } }, calm ? 0 : 420); };
    shot.addEventListener("pointerdown", (e) => { if (state !== "home" || e.button) return; shot.setPointerCapture(e.pointerId); held = [e.clientX - x.x, e.clientY - y.x, e.clientX, e.clientY]; moved = false; vel.clear(); vel.add(e); s.go(1.07, .8, .25); wake(); });
    shot.addEventListener("pointermove", (e) => { if (!held) return; vel.add(e); if (Math.hypot(e.clientX - held[2], e.clientY - held[3]) > 6) moved = true; x.set(e.clientX - held[0]); y.set(e.clientY - held[1]); wake(); });
    const end = (e) => {
      if (!held) return; held = null; if (!moved) return home();
      const [vx, vy] = vel.speed(e.timeStamp); x.v = vx; y.v = vy;
      x.x + project(vx, .996) > box.clientWidth * .5 ? send() : home();
    };
    shot.addEventListener("pointerup", end); shot.addEventListener("pointercancel", end);
    shot.addEventListener("click", (e) => { if (state === "home" && !(e.detail && moved)) send(); });      // the end of a drag is also a click; a key press never is
    no.addEventListener("click", () => { asks(false); shot.disabled = false; home(); shot.focus({ preventScroll: true }); });
    yes.addEventListener("click", () => {
      state = "saving"; yes.disabled = no.disabled = true; box.classList.add("got", "done"); say.textContent = "Saving"; shot.style.opacity = 0;
      const t0 = performance.now(), run = () => {
        const p = calm ? 1 : clamp((performance.now() - t0) / 900); B.style.setProperty("--p", smooth(p)); if (p < 1) return requestAnimationFrame(run);
        say.textContent = "Saved on Kitchen phone";
        setTimeout(() => {
          asks(false); slide ^= 1; state = "home"; shot.classList.toggle("v1", !!slide); const [hx, hy] = spot(A); x.set(hx); y.set(hy); r.set(-4); s.set(.6); s.go(1, .7, .45); shot.style.opacity = 1; shot.disabled = false; wake();
          setTimeout(() => { box.classList.remove("got", "done"); box.classList.toggle("v1", !!slide); B.style.setProperty("--p", 0); }, 500);
        }, 1900);
      };
      run();
    });
    part(box, (_, dt) => {
      const h = !!held; let busy = s.step(dt); busy = r.step(dt) || busy; if (!h) { busy = x.step(dt) || busy; busy = y.step(dt) || busy; }
      shot.style.transform = `translate(${x.x - size / 2}px,${y.x - size / 2.2}px) rotate(${r.x + clamp((h ? 0 : x.v) / 260, -14, 14)}deg) scale(${s.x})`;
      return busy || h;
    });
    lay(); addEventListener("resize", lay); addEventListener("load", lay); new ResizeObserver(lay).observe(box);
  }

  // ---- the clipboard list really copies
  {
    const list = $(".c-list"), none = $(".c-none"), find = $(".c-find input");
    find.addEventListener("input", () => { const q = find.value.trim().toLowerCase(); let n = 0; $$("li", list).forEach((l) => { l.hidden = !!q && !l.textContent.toLowerCase().includes(q); n += !l.hidden; }); none.hidden = n > 0; });
    list.addEventListener("click", async (e) => {
      const pin = e.target.closest(".c-pin"), go = e.target.closest(".c-go"), li = e.target.closest("li");
      if (pin) {
        const at = new Map($$("li", list).map((l) => [l, l.offsetTop])), on = pin.getAttribute("aria-pressed") !== "true";
        pin.setAttribute("aria-pressed", String(on)); li.classList.toggle("pin", on);
        const pins = $$("li.pin", list).filter((l) => l !== li); pins.length ? pins.at(-1).after(li) : list.prepend(li); pin.focus({ preventScroll: true });
        if (!calm) at.forEach((y, l) => { const d = y - l.offsetTop; if (d) l.animate({ transform: [`translateY(${d}px)`, "none"] }, { duration: 420, easing: "cubic-bezier(.23,1,.32,1)" }); });
      } else if (go) {
        try { await navigator.clipboard.writeText($("b", go).textContent); toast("Copied. Paste it anywhere."); go.classList.add("hit"); setTimeout(() => go.classList.remove("hit"), 900); } catch { toast("This browser does not allow copying here"); }
      }
    });
  }

  // ---- search: every feature, answer and version on the page
  const palette = (() => {
    const d = $(".pal"), input = $("input", d), ul = $("ul", d);
    let all = null, hits = [], at = 0;
    const title = (s) => s.replace(/\s+/g, " ").trim();
    const build = () => {
      const out = [], add = (t, k, el, more = "", act) => out.push({ t: title(t), k, el, act, s: title(`${t} ${more}`).toLowerCase() });
      add("Light or dark", "Action", null, "theme dark mode light mode sun moon", () => theme(innerWidth / 2, innerHeight * .2));
      add("Download for Windows", "Action", null, "get install exe laptop pc", () => { location.href = "/download/windows"; });
      add("Download for Android", "Action", null, "get install apk phone", () => { location.href = "/download/android"; });
      $$("main > section h2").forEach((h) => add(h.textContent, "Section", h.closest("section"), h.closest("section").id));
      $$(".rail article").forEach((a) => add($("h3", a).textContent, "Feature", a, a.textContent + " " + a.dataset.n));
      $$(".ways h3").forEach((h) => add(h.textContent, "Feature", h.closest("article"), h.closest("article").textContent));
      $$(".safe dt").forEach((x) => add(x.textContent, "Security", x.parentElement, x.nextElementSibling.textContent));
      $$("main details:not(.older)").forEach((x) => { const v = $(":scope > summary h3", x), s = $(":scope > summary", x); add(v ? `Version ${title(v.textContent)}` : s.textContent, v ? "Version" : x.closest(".faq") ? "Answer" : "Detail", x, x.matches(".log") ? "changelog releases" : x.textContent); });
      return out;
    };
    const draw = () => {
      const q = input.value.toLowerCase().split(/\s+/).filter(Boolean);
      hits = !q.length ? all.filter((r) => r.k === "Action" || r.k === "Section") : all.map((r) => { const t = r.t.toLowerCase(); let n = 0; for (const w of q) { if (!r.s.includes(w)) return null; n += t.startsWith(w) ? 5 : t.includes(` ${w}`) ? 4 : t.includes(w) ? 2 : new RegExp(`\\b${w.replace(/[^\w]/g, ".")}`).test(r.s) ? 1 : .2; } return [n - (r.k === "Version" ? .5 : 0), r]; }).filter(Boolean).sort((a, b) => b[0] - a[0]).slice(0, 24).map((r) => r[1]);
      at = 0; ul.replaceChildren(...hits.map((r, i) => { const l = document.createElement("li"), b = document.createElement("b"), k = document.createElement("small"); l.id = `r${i}`; l.setAttribute("role", "option"); b.textContent = r.t; k.textContent = r.k; l.append(b, k); return l; }));
      if (!hits.length) { const l = document.createElement("li"); l.className = "none"; l.textContent = "Nothing found. Try a shorter word."; ul.append(l); }
      ul.scrollTop = 0; mark();
    };
    const mark = () => { $$("li:not(.none)", ul).forEach((l, i) => l.setAttribute("aria-selected", String(i === at))); hits.length ? input.setAttribute("aria-activedescendant", `r${at}`) : input.removeAttribute("aria-activedescendant"); $(`#r${at}`, ul)?.scrollIntoView({ block: "nearest" }); };
    const run = (r) => {
      if (!r) return; d.close();
      if (r.act) return r.act();
      for (let p = r.el; p; p = p.parentElement) if (p.matches("details")) p.open = true;
      const rail = r.el.closest(".rail"); if (rail) $$(".tabs button")[$$("article", rail).indexOf(r.el)].click();
      const to = rail ? rail.closest("section") : r.el;
      requestAnimationFrame(() => { to.scrollIntoView({ behavior: calm ? "auto" : "smooth", block: r.k === "Section" || rail ? "start" : "center" }); if (r.k !== "Section") { const f = r.el; f.classList.remove("found"); void f.offsetWidth; f.classList.add("found"); setTimeout(() => f.classList.remove("found"), 1700); } });
      const f = $("summary", r.el) || r.el; if (!f.matches("summary")) f.setAttribute("tabindex", "-1"); f.focus({ preventScroll: true });
    };
    input.addEventListener("input", draw);
    input.addEventListener("keydown", (e) => { const n = { ArrowDown: 1, ArrowUp: -1 }[e.key]; if (n && hits.length) { e.preventDefault(); at = (at + n + hits.length) % hits.length; mark(); } if (e.key === "Enter") { e.preventDefault(); run(hits[at]); } });
    ul.addEventListener("pointermove", (e) => { const i = $$("li", ul).indexOf(e.target.closest("li")); if (i >= 0 && i !== at && hits.length) { at = i; mark(); } });
    ul.addEventListener("click", (e) => { const i = $$("li", ul).indexOf(e.target.closest("li")); run(hits[i]); });
    d.addEventListener("click", (e) => { if (e.target === d) d.close(); });
    const open = () => { if (d.open) return d.close(); all ||= build(); input.value = ""; d.showModal(); draw(); input.focus(); };
    $("[data-find]").addEventListener("click", open);
    addEventListener("keydown", (e) => { if ((e.ctrlKey || e.metaKey) && !e.altKey && !e.shiftKey && e.key.toLowerCase() === "k") { e.preventDefault(); open(); } });
    return open;
  })();

  // ---- a deck whose keys run this page, over the pad's dots
  {
    let typing = 0;
    const DO = {
      theme: (b) => theme(...middle(b)),
      ripple: (b) => ripple(...middle(b)),
      find: () => palette(),
      type() {
        const h = $(".typed"), s = $("span", h), full = "Typed by a deck key.", id = ++typing, back = () => { h.classList.remove("go"); s.textContent = "A deck you can press right now."; };
        h.style.minHeight ||= `${h.offsetHeight}px`; h.classList.add("go"); s.textContent = ""; let n = 0;
        const step = () => { if (id !== typing) return; s.textContent = calm ? full : full.slice(0, ++n); if (s.textContent.length < full.length) setTimeout(step, 34 + Math.random() * 46); else setTimeout(() => { if (id === typing) back(); }, 3000); };
        setTimeout(step, 160);
      },
      async copy() { try { await navigator.clipboard.writeText(location.origin); toast("Link copied"); } catch { toast(location.host); } },
      open: () => $("#download").scrollIntoView({ behavior: calm ? "auto" : "smooth" }),
    };
    $$(".grid button").forEach((b) => {
      b.addEventListener("click", () => { if (!calm && b.dataset.k !== "ripple" && b.dataset.k !== "theme") ripple(...middle(b), .35); DO[b.dataset.k](b); });
      if (!fine || calm) return;
      b.addEventListener("pointermove", (e) => { const r = b.getBoundingClientRect(); b.style.transform = `rotateY(${((e.clientX - r.left) / r.width - .5) * 14}deg) rotateX(${(.5 - (e.clientY - r.top) / r.height) * 14}deg)${e.buttons ? " scale(.94)" : ""}`; });
      b.addEventListener("pointerleave", () => { b.style.transform = ""; });
    });
  }

  // ---- downloads
  {
    const ua = navigator.userAgent, os = /Android/i.test(ua) ? "android" : /Windows/i.test(ua) ? "windows" : null;
    if (os) {
      $(".pair").classList.add("known"); $(`[data-os=${os}]`).classList.add("mine");
      $$(".acts .btn").forEach((b) => b.classList.toggle("main", b.dataset.dl === os));
      if (os === "android") { $(".acts").prepend($("[data-dl=android]")); $(".pair").prepend($("[data-os=android]")); }
    }
    $$(".sum").forEach((b) => b.addEventListener("click", async () => {
      const em = $("em", b);
      try { await navigator.clipboard.writeText(b.dataset.sum); em.textContent = "Copied"; } catch { $("code", b).textContent = b.dataset.sum; em.textContent = ""; }
      setTimeout(() => { if (em.textContent) em.textContent = "Copy"; }, 1800);
    }));
  }

  // ---- the download code grows out of the pad's dots, and ends as a plain code that can be scanned
  if (!calm && fine) {
    const svg = $(".qr svg"), hold = document.createElement("span"), c = document.createElement("canvas"), N = svg.viewBox.baseVal.width, on = new Set([...$("path", svg).getAttribute("d").matchAll(/M(\d+) (\d+)/g)].map((m) => `${+m[1] + 2},${+m[2] + 2}`));
    svg.before(hold); hold.append(svg, c); c.setAttribute("aria-hidden", "true"); c.hidden = true;
    let t0 = 0;
    part(null, (now) => {
      if (c.hidden) return false;
      t0 ||= now; const [g, w] = canvas(c), s = w / N, t = (now - t0) / 1500;
      if (t >= 1.3) { c.hidden = true; return false; }
      g.fillStyle = "#fff"; g.fillRect(0, 0, w, w);
      for (let y = 0; y < N; y++) for (let x = 0; x < N; x++) {
        const d = Math.hypot(x - N / 2, y - N / 2) / N, k = smooth(clamp((t - d) / .5)), lit = Math.max(0, 1 - Math.abs(t - d - .12) * 6), z = mix(s * .28, on.has(`${x},${y}`) ? s : 0, k) + lit * s * .4;
        if (z < .3) continue;
        g.fillStyle = lit > .15 ? `rgb(${mix(14, 138, lit)},${mix(15, 176, lit)},${mix(12, 22, lit)})` : k > .5 ? "#0E0F0C" : "#c9c6ba"; g.beginPath(); g.roundRect((x + .5) * s - z / 2, (y + .5) * s - z / 2, z, z, (1 - k) * z / 2); g.fill();
      }
      return true;
    });
    new IntersectionObserver(([e]) => { if (e.isIntersecting) { t0 = 0; c.hidden = false; wake(); } }, { threshold: .7 }).observe(hold);
  }

  // ---- stars and downloads, straight from GitHub. If it does not answer, nothing is shown.
  {
    const KEY = "syncpad-stats", API = "https://api.github.com/repos/DarkNull07/SyncPad";
    const short = (n) => n < 1000 ? String(n) : (n / 1000).toFixed(n < 10000 ? 1 : 0).replace(/\.0$/, "") + "k";
    const show = ({ stars, exe, apk }) => {
      const s = $(".stars-n"), t = $(".total"), all = exe + apk;
      if (stars > 0) { s.textContent = short(stars); s.setAttribute("aria-label", `${stars} star${stars === 1 ? "" : "s"}`); s.hidden = false; }
      if (all > 0) { t.textContent = `${all.toLocaleString("en")} download${all === 1 ? "" : "s"} so far. `; t.hidden = false; }
    };
    const load = async () => {
      try { const c = JSON.parse(sessionStorage.getItem(KEY)); if (c && Date.now() - c.at < 600000) return show(c); } catch {}
      try {
        const get = async (p) => { const r = await fetch(API + p, { headers: { Accept: "application/vnd.github+json" } }); if (!r.ok) throw 0; return r.json(); };
        const [repo, rel] = await Promise.all([get(""), get("/releases?per_page=100")]);
        const sum = (re) => rel.flatMap((x) => x.assets || []).filter((x) => re.test(x.name)).reduce((n, x) => n + x.download_count, 0);
        const d = { at: Date.now(), stars: repo.stargazers_count | 0, exe: sum(/\.(exe|zip)$/), apk: sum(/(?<!-Control)\.apk$/) };
        show(d);
        try { sessionStorage.setItem(KEY, JSON.stringify(d)); } catch {}
      } catch {}
    };
    if (document.readyState === "complete") load(); else addEventListener("load", load);
  }
})();
