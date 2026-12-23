/* SyncPad window · the phone's sound on the "Phone screen" page. mirror.js hands over the packets and the places on the page.
   PhoneSound.player() decodes and plays; PhoneSound.ui() is the speaker button, the volume and the card.
   Played with AudioBufferSourceNodes placed one after the other, not with an AudioWorklet: from file:// the page may load no
   worklet module, and since every packet passes through this thread anyway a worklet would not bridge a longer hiccup. */
'use strict';
window.PhoneSound = (() => {
  const RATE = 48000, ms = v => Math.round(v * RATE / 1000), HEAD = 11, START = 1, END = 2;
  const FADE = ms(4);               // every end and every beginning is a ramp, so nothing ever clicks
  const NEAR = FADE + 256;          // closer than this to its turn is too late
  const SAFE = ms(30), SAFE_MOST = ms(140);      // what should be left over when the next packet comes
  const WAKING = 800;               // ms the speaker gets to start before the page asks for a click
  const CODECS = { 1: 'opus', 2: 'mp4a.40.2' };  // AAC comes with ADTS headers and explains itself

  /* What waits is SAFE plus however unevenly packets come. The smallest reserve of the last three seconds is steered to SAFE:
     a little too much or too little is played 0.4 % faster or slower, which nobody hears and which also takes up the drift between
     the phone's clock and this one; much too much is cut out with a crossfade. Running dry makes SAFE larger for a while. */
  function player(changed = () => {}) {
    let ctx = null, level = null, edge = null, dec = null, kind = 0, resting = false, errs = [], since = 0, deaf = false;
    let next = 0, safe = SAFE, spare = [], bend = 0, cutting = false, cut = null, line = [], inside = [], last = 0, placed = 0, lateAt = 0, heardAt = -1e9, volume = 1;
    const n = { packets: 0, lost: 0, late: 0, cut: 0, frames: 0, bad: 0 };

    const state = () => !ctx ? 'off' : errs.length > 3 ? 'broken' : resting ? 'rest' : ctx.state === 'running' ? 'on' : deaf ? 'deaf' : performance.now() - since < WAKING ? 'waking' : 'blocked';
    const waking = () => { since = performance.now(); setTimeout(changed, WAKING + 20); };
    function forget() {
      for (const s of line) try { s.node.stop(); } catch (e) {}
      line = []; next = 0; spare = []; bend = 0; cutting = false; cut = null;
    }
    /* Best from a click: a browser lets nothing sound before the first one. Safe to call again. */
    function start() {
      const held = state() === 'blocked'; resting = deaf = false;
      if (!ctx) {
        errs = []; last = 0; safe = SAFE;
        ctx = new AudioContext({ sampleRate: RATE, latencyHint: 'interactive' });
        level = ctx.createGain(); edge = ctx.createGain(); edge.connect(level).connect(ctx.destination);
        level.gain.value = volume;
        ctx.onstatechange = () => { if (ctx && ctx.state !== 'running') { forget(); waking(); } changed(); };
        ctx.onerror = () => { deaf = true; changed(); };       // Windows has nothing to play on
      }
      if (ctx.state !== 'running') { if (!held) waking(); ctx.resume().catch(() => {}); }
      changed();
    }
    function rest() { if (!ctx || resting) return; resting = true; forget(); last = 0; ctx.suspend().catch(() => {}); changed(); }
    function stop() {
      const c = ctx, d = dec; forget(); ctx = dec = null; kind = 0;
      if (d && d.state !== 'closed') d.close();
      if (c) { c.onstatechange = c.onerror = null; c.close().catch(() => {}); }
      changed();
    }
    function set(v, mute) { volume = mute ? 0 : v * v; if (ctx) level.gain.setTargetAtTime(volume, ctx.currentTime, .015); }

    function decoder(k) {
      if (dec && dec.state === 'configured' && kind === k) return true;
      if (dec && dec.state !== 'closed') dec.close();
      dec = null; inside = []; if (!CODECS[k] || errs.length > 3) return false;
      const d = new AudioDecoder({ output: a => { if (dec === d) decoded(a); a.close(); }, error: () => { if (dec === d) wrong(); } });
      dec = d; kind = k;
      try { d.configure({ codec: CODECS[k], sampleRate: RATE, numberOfChannels: 2 }); } catch (e) { wrong(); return false; }
      return true;
    }
    function wrong() { const t = performance.now(); n.bad++; dec = null; errs = errs.filter(x => t - x < 10000); errs.push(t); if (errs.length > 3) changed(); }

    function push(buf) {
      if (buf.byteLength < HEAD || !ctx || resting) return;
      const v = new DataView(buf), flags = v.getUint8(1), number = v.getUint32(2), k = v.getUint8(6);
      if (last && number <= last) last = 0;                    // the phone started over
      if (last) n.lost += number - last - 1;
      last = number; n.packets++;
      if (flags & END || buf.byteLength === HEAD || ctx.state !== 'running' || !decoder(k)) return;
      if (dec.decodeQueueSize > 25) { n.lost++; return; }
      // One comes out for each that goes in, in order. Its timestamp says nothing: the decoder counts on by itself across a gap.
      inside.push([number, !!(flags & START)]); if (inside.length > dec.decodeQueueSize + 25) inside.shift();
      try { dec.decode(new EncodedAudioChunk({ type: 'key', timestamp: number * 20000, duration: 20000, data: new Uint8Array(buf, HEAD) })); } catch (e) { wrong(); }
    }
    function decoded(a) {
      const [number, first] = inside.shift() || [0, false];
      if (!ctx || resting || ctx.state !== 'running' || a.sampleRate !== RATE) return;
      const take = i => { const f = new Float32Array(a.numberOfFrames); a.copyTo(f, { planeIndex: Math.min(i, a.numberOfChannels - 1), format: 'f32-planar' }); return f; };
      const gone = placed && number > placed && !first ? number - placed - 1 : 0; placed = number;
      place([take(0), take(1)], first || !number, gone);
    }

    function place(pcm, first, gone) {
      const now = Math.ceil(ctx.currentTime * RATE), size = pcm[0].length; let fresh = first || !next, left = next - now, hole = false;
      while (line.length && line[0].end < now) line.shift();
      // Left out on the way: its place stays empty, unless more than enough waits anyway.
      if (!fresh && gone && left < safe) { next += Math.min(gone, 10) * size; left = next - now; hole = true; }
      if (!fresh && left < NEAR) {
        n.late++; lateAt = now; if (!gone) safe = Math.min(SAFE_MOST, Math.round(safe * 1.5)); fresh = true;
      } else if (!fresh && left > safe + ms(160)) {
        // A backlog came at once: what waits is old, so go on from here.
        const i = line.findIndex(s => s.at - NEAR > now + safe);
        if (i >= 0) {
          for (const s of line.splice(i)) { s.node.stop(); n.cut++; if (i < 1 || s.at < next) next = s.at; }
          edge.gain.cancelScheduledValues((next - FADE) / RATE); close(next); fresh = true; left = next - now;
        }
      }
      if (fresh) {
        next = Math.max(next, now + (left >= NEAR && !first ? 0 : safe + ms(10)));
        open(next);
        spare = []; bend = 0; cutting = false; cut = null;
      } else {
        spare.push(left); if (spare.length > 150) spare.shift();
        if (spare.length >= 25) {
          const extra = Math.min(...spare) - safe;
          cutting = !hole && extra > (cutting ? ms(20) : ms(60));
          if (cutting) { if (!cut) cut = pcm.map(c => c.slice(0, FADE)); spare = spare.map(v => v - size); n.cut++; return; }
          bend = extra > ms(bend < 0 ? 2 : 10) ? -4 : extra < -ms(bend > 0 ? 2 : 8) ? 4 : 0;
        }
        if (hole) open(next); else edge.gain.cancelScheduledValues((next - FADE) / RATE);
      }
      if (cut) { pcm.forEach((c, j) => { for (let i = 0; i < FADE; i++) c[i] = c[i] * i / FADE + cut[j][i] * (1 - i / FADE); }); cut = null; }
      if (bend) { pcm = pcm.map(c => stretch(c, size + bend)); spare = spare.map(v => v + bend); }
      if (safe > SAFE && now - lateAt > 20 * RATE) { safe = Math.max(SAFE, Math.round(safe * .85)); lateAt = now; }
      const b = ctx.createBuffer(2, pcm[0].length, RATE), node = ctx.createBufferSource();
      b.copyToChannel(pcm[0], 0); b.copyToChannel(pcm[1], 1); node.buffer = b; node.connect(edge); node.start(next / RATE);
      line.push({ node, at: next, end: next + b.length });
      next += b.length; close(next); n.frames += b.length; heardAt = performance.now();
    }
    function open(at) { edge.gain.setValueAtTime(0, at / RATE); edge.gain.linearRampToValueAtTime(1, (at + FADE) / RATE); }
    /* ends in silence at that frame, unless more comes in time */
    function close(at) { edge.gain.setValueAtTime(1, (at - FADE) / RATE); edge.gain.linearRampToValueAtTime(0, at / RATE); }
    /* the same sound in a few samples more or less; the first stays the first, so it fits what comes before and after */
    function stretch(c, len) {
      const o = new Float32Array(len), k = c.length / len, end = c.length - 1;
      for (let i = 0; i < len; i++) {
        const p = i * k, j = Math.floor(p), f = p - j, y1 = c[j], y0 = j ? c[j - 1] : y1, y2 = c[Math.min(j + 1, end)], y3 = c[Math.min(j + 2, end)];
        o[i] = y1 + .5 * f * (y2 - y0 + f * (2 * y0 - 5 * y1 + 4 * y2 - y3 + f * (3 * (y1 - y2) + y3 - y0)));
      }
      return o;
    }
    const stats = () => ({ packets: n.packets, lost: n.lost, late: n.late, cut: n.cut, bad: n.bad, frames: n.frames,
      ms: ctx && next ? Math.max(0, Math.round((next / RATE - ctx.currentTime) * 1000)) : 0, safe: Math.round(safe * 1000 / RATE), out: ctx ? Math.round(((ctx.baseLatency || 0) + (ctx.outputLatency || 0)) * 1000) : 0 });
    return { start, stop, rest, set, push, stats, state, playing: () => performance.now() - heardAt < 700, tap: () => ({ ctx, node: edge }) };
  }

  /* ================================================================ the button, the volume and the card */
  const WAVES = '<path d="M15.5 9a4 4 0 0 1 0 6M18.5 6.5a8 8 0 0 1 0 11"/>', NONE = '<path d="M16 9.5l5 5M21 9.5l-5 5"/>';
  const icon = on => `<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M11.5 5L7 9H3.5v6H7l4.5 4z"/>${on ? WAVES : NONE}</svg>`;
  const WHY = 'Android calls this the microphone. SyncPad uses it only for the sound apps play, never the microphone.';
  const SAY = {
    app: ['Update SyncPad on the phone', 'There: More, Settings, Check now.'],
    old: ['Not with this phone', 'Sound needs Android 10 or newer.'],
    none: ['No sound on this laptop', 'Update Microsoft Edge WebView2, then open SyncPad again.'],
    ask: ['Look at the phone', `Open SyncPad there and tap <b>Allow</b>. ${WHY}`],
    denied: ['Not allowed on the phone', 'There: More, Share screen, turn on <b>Play this phone’s sound on my laptop</b>.', 'Ask again'],
    partial: ['Share the whole screen', 'Only one app is shared, so sound stays on the phone. Press Stop, start again and choose <b>Entire screen</b>.'],
    error: ['The sound stopped', 'The phone could not go on sending it.', 'Try again'],
    broken: ['The sound stopped', 'This laptop could not play it.', 'Try again'],
    deaf: ['No sound from this laptop', 'Windows found no speaker or headphones that work.', 'Try again'],
    blocked: ['Click anywhere to hear it', 'Sound starts with your first click.'],
    wait: ['Starting', ''],
  };
  const SILENT = 'Calls and some music and video apps do not allow this and stay silent. Hear it twice? Turn the phone’s volume down.';

  /* save(choice) remembers it on the laptop, send(message) goes to the phone, toast(text) */
  function ui({ save, send, toast }) {
    const P = player(() => paint());
    const can = typeof AudioDecoder !== 'undefined' && typeof AudioContext !== 'undefined';
    let set = null, phone = 'off', live = false, joined = false, shown = true, note = '', el = null, wasPlaying = false;

    const on = () => !!set && set.on;
    const keep = c => { Object.assign(set, c); save(c); };
    const level = () => P.set(set.volume / 100, set.mute);
    const up = () => on() && joined && phone !== 'app' && phone !== 'old';       // what the button shows, and a click turns round
    const go = () => { P.start(); if (!shown || !live) P.rest(); };
    function ask() { if (!joined) return; phone = 'wait'; send({ t: 'sound', v: true }); level(); go(); }
    function turn(want) {
      if (!set) return;
      note = want ? phone === 'app' || phone === 'old' ? phone : can ? '' : 'none' : '';
      if (note) { paint(); toast(SAY[note][0]); return; }
      keep({ on: want });
      if (want) ask(); else { if (joined) send({ t: 'sound', v: false }); P.stop(); }
      paint();
    }
    /* what there is to say: a key of SAY, 'on', or nothing */
    function status() {
      if (!live || !joined) return '';
      if (note) return note;
      if (!on() || phone === 'app' || phone === 'old') return '';
      if (!can) return 'none';
      if (phone !== 'on') return SAY[phone] ? phone : 'wait';
      const s = P.state(); return s === 'blocked' || s === 'broken' || s === 'deaf' ? s : 'on';
    }
    function card() {
      const s = status(); if (!s) return '';
      const [title, text, button] = s === 'on' ? [set.mute ? 'Muted' : wasPlaying ? 'Playing here' : 'On, nothing is playing', SILENT] : SAY[s];
      return `<div class="card"><div class="k">Sound</div><div class="v sm">${title}</div>${text ? `<div class="m">${text}</div>` : ''}${button ? `<button class="btn sm primary" data-sound="again">${button}</button>` : ''}</div>`;
    }
    function paint() {
      if (!el) return;
      const c = card(), lit = up(), b = el.button, label = lit ? 'Turn the phone’s sound off here' : 'Hear the phone’s sound here';
      if (el.card._html !== c) { el.card._html = c; el.card.innerHTML = c; }
      el.card.classList.toggle('first', !!c && status() !== 'on');          // something to do: above the rest
      b.classList.toggle('on', lit); b.setAttribute('aria-pressed', lit); b.title = label; b.setAttribute('aria-label', label);
      const i = icon(lit); if (b._html !== i) { b._html = i; b.innerHTML = i; }
      el.vol.classList.toggle('open', lit); el.vol.inert = !lit;
      if (set) { el.range.value = set.volume; el.range.style.setProperty('--v', set.volume + '%'); el.vol.classList.toggle('muted', set.mute);
        el.mute.textContent = set.mute ? 'Unmute' : 'Mute'; el.mute.setAttribute('aria-pressed', set.mute); }
    }
    const wake = () => { if (on() && live && shown && (P.state() === 'blocked' || P.state() === 'waking')) P.start(); };
    addEventListener('pointerdown', wake, true); addEventListener('pointerup', wake, true);       // a finger counts only once it is lifted
    addEventListener('keydown', wake, true);

    const bar = '<button class="mbtn msound" data-sound="turn"></button><div class="mvol"><input type="range" min="0" max="100" step="1" aria-label="Volume of the phone’s sound"><button class="mmute" data-sound="mute"></button></div>';
    function mount(root) {
      const q = s => root.querySelector(s); el = { button: q('.msound'), vol: q('.mvol'), range: q('.mvol input'), mute: q('.mmute'), card: q('.msnd') };
      el.range.addEventListener('input', () => { if (!set) return; set.volume = +el.range.value; set.mute = false; level(); paint(); });
      el.range.addEventListener('change', () => { if (set) save({ volume: set.volume, mute: set.mute }); });
      el.range.addEventListener('pointerup', () => setTimeout(() => el && el.range.blur(), 0));       // the keys go back to the phone
      paint();
    }
    function click(what) {
      if (what === 'mute') { keep({ mute: !set.mute }); level(); paint(); }
      else if (what === 'again') { P.stop(); turn(true); } else turn(!up());
    }
    return {
      bar, mount, unmount() { el = null; }, click,
      state(d) {
        if (d.sound_set && !set) set = { ...d.sound_set };
        const was = live; live = d.state === 'live' && !d.locked;
        if (d.state !== 'live') { note = ''; phone = 'off'; }
        else if (d.sound && !(phone === 'wait' && d.sound === 'off')) phone = d.sound;
        if ((note === 'app' || note === 'old') && phone !== note) note = '';      // another phone took over
        // A no is remembered, so that the phone is not asked anew each time.
        if (phone === 'denied' && on()) { note = 'denied'; keep({ on: false }); P.stop(); }
        else if (note === 'denied' && phone === 'on') { note = ''; keep({ on: true }); level(); go(); }
        if (was !== live && !live && P.state() !== 'off') P.rest(); else if (was !== live && live && on() && joined) go();
        paint();
      },
      joined() { joined = true; if (on() && can && phone !== 'app' && phone !== 'old') ask(); paint(); },
      left() { joined = false; P.stop(); paint(); },
      seen(v) { if (shown === v) return; shown = v; if (P.state() !== 'off') go(); },
      packet(buf) { P.push(buf); },
      second() { const p = P.playing(); if (p !== wasPlaying) { wasPlaying = p; paint(); } },
      line() { if (P.state() === 'off') return ''; const s = P.stats(); return `Sound: ${s.packets} packets, ${s.ms} ms waiting (${s.out} ms more in Windows), ${s.lost} lost, ${s.late} late, ${s.cut} cut out`; },
    };
  }
  return { player, ui };
})();
