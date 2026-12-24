/* Send with a code: the card on Files, and the sheets for sending and getting. Python's side is sendcode.py. */
'use strict';
const Codes = {
  list: [], open: null, sides: {},
  size(n) { const u = ['bytes', 'KB', 'MB', 'GB', 'TB']; let i = 0; while (n >= 1024 && i < 4) { n /= 1024; i++; } return `${i ? n.toFixed(n < 100 ? 1 : 0) : n} ${u[i]}`; },
  time(s) { return s < 60 ? 'less than a minute' : s < 5400 ? `${Math.round(s / 60)} min` : s < 129600 ? `${Math.round(s / 3600)} hours` : `${Math.round(s / 86400)} days`; },
  what(x) { return `${x.count === 1 ? '' : `${x.count} files · `}${this.size(x.size)}`; },
  left(done, size, rate) { return rate > 0 ? `${this.size(rate)}/s · ${this.time((size - done) / rate)} left` : ''; },
  of(id) { return this.list.find(x => x.id === id); },

  state(l) {
    this.list = l; const box = $('#cd-list'); if (!box) return;
    put(box, l.map(x => this.row(x)).join(''));
    const x = this.open && this.of(this.open);
    if (x) this.paint(x);
  },
  /* in a few words, for the row and the sheets */
  say(x) {
    if (x.dir === 'out') {
      const g = x.guests.find(q => q.began && !q.finished && q.here), done = x.guests.filter(q => q.finished);
      if (x.state === 'opening') return 'Making a code…';
      if (x.state === 'done') return `${done.map(q => q.name).join(', ')} has it`;
      if (x.state === 'over') return x.why || 'Stopped';
      if (g) return `${g.name}: ${this.size(g.done)} of ${this.size(x.size)}${g.rate ? ' · ' + this.left(g.done, x.size, g.rate) : ''}`;
      const lost = x.guests.find(q => q.began && !q.finished), here = x.guests.find(q => q.here);
      return lost ? `${lost.name} lost the connection. It goes on by itself` : here ? `${here.name} is looking at it` : done.length ? `${done.map(q => q.name).join(', ')} has it. Waiting for more` : 'Waiting for someone to use the code';
    }
    return { finding: 'Looking for the sender…', offered: `From ${x.who}`, paused: x.why, done: `From ${x.who}${x.bad ? ` · ${x.bad} could not be sent` : ''}`, failed: x.why,
      active: x.stalled ? `Waiting for ${x.who} to come back. It goes on by itself` : `${this.size(x.done)} of ${this.size(x.size)}${x.rate ? ' · ' + this.left(x.done, x.size, x.rate) : ''}` }[x.state];
  },
  part(x) { const g = x.dir === 'out' ? x.guests.find(q => q.began && !q.finished) : x.state === 'active' || x.state === 'paused' ? x : null; return g && x.size ? g.done / x.size : null; },
  slow(x) { return x.dir === 'out' ? x.guests.some(g => g.slow && g.began && !g.finished) : x.slow && x.state === 'active'; },
  bar(p) { return p == null ? '' : `<div class="bar" role="progressbar" aria-valuemin="0" aria-valuemax="100" aria-valuenow="${Math.floor(p * 100)}"><i style="width:${p * 100}%"></i></div>`; },
  row(x) {
    const live = x.dir === 'out' ? x.state === 'ready' || x.state === 'opening' : ['finding', 'offered', 'active', 'paused'].includes(x.state);
    const b = (k, t, c = '') => `<button class="btn sm ${c}" data-cd="${k}" data-id="${esc(x.id)}">${t}</button>`;
    const act = x.dir === 'out' ? (live ? b('share', 'Show code') : '') : x.state === 'offered' ? b('look', 'Look', 'primary') : x.state === 'paused' ? b('again', 'Try again', 'primary') : x.state === 'done' ? b('open', 'Show') : '';
    return `<div class="li cdrow ${live ? '' : 'past'} ${x.state === 'failed' || x.state === 'over' && x.why ? 'bad' : ''}"><span class="fi ${x.dir === 'out' ? '' : 'in'}">${svg('up')}</span><div><b>${esc(x.name || x.code)}</b><small>${esc(this.say(x))}${this.slow(x) ? ' · slow: no direct connection' : ''}</small>${this.bar(this.part(x))}</div>${act}${b('stop', live ? 'Stop' : 'Remove', 'ghost')}</div>`;
  },

  /* ---------- sending */
  async pick(folder) { this.answer(await api('codes_pick', folder), id => this.share(id)); },
  answer(r, then) { if (r && r.id) then(r.id); else if (r && r.error) toast(r.error, 'warn'); },
  show(id, html) { Sheet.open(`<div class="step">${html}</div>`, () => { this.open = null; }); this.open = id; return $('#sheetbox'); },
  async share(id) {
    const x = this.of(id) || { once: true, how: 'day', code: '', name: '' };
    const b = this.show(id, `${closeX}<h2 class="cdname" data-t="name"></h2><p class="sub" data-t="what"></p>
      <div class="cdcode"><div class="qrwrap"><img alt="QR code with the link" data-qr></div><div class="cdside"><span class="k">Code</span><div class="cdbig" data-t="code"></div>
       <button class="btn primary" data-copy="link" disabled>Copy link</button><button class="btn" data-copy="code" disabled>Copy code</button></div></div>
      <div class="cdnow" role="status"><span data-t="now"></span><div data-t="bar"></div><small data-t="slow"></small></div>
      <div class="cdopt"><span>For</span><div class="seg small" data-who role="radiogroup" aria-label="For how many"><span class="thumb"></span><button role="radio" data-v="one">Just one person</button><button role="radio" data-v="all">Anyone with the code</button></div>
       <span>Works for</span><div class="seg small three" data-how role="radiogroup" aria-label="How long it works"><span class="thumb"></span><button role="radio" data-v="hour">1 hour</button><button role="radio" data-v="day">1 day</button><button role="radio" data-v="open">Until I stop</button></div></div>
      <p class="note">Keep SyncPad open on both devices until it is done. Only share the code with people you want to have the files.</p>
      <div class="acts"><button class="btn danger" data-end>Stop sharing</button><button class="btn" data-close>Done</button></div>`);
    let who = x.once ? 'one' : 'all', how = x.how; const set = () => api('codes_set', id, who === 'one', how);
    seg(b.querySelector('[data-who]'), who, v => { who = v; set(); }); seg(b.querySelector('[data-how]'), how, v => { how = v; set(); });
    b.querySelector('[data-end]').addEventListener('click', () => { api('codes_stop', id); Sheet.close(); });
    b.querySelectorAll('[data-copy]').forEach(e => e.addEventListener('click', async () => { if (await api('codes_copy', id, e.dataset.copy === 'link')) toast(e.dataset.copy === 'link' ? 'Link copied. Send it to the other person' : 'Code copied', 'ok'); }));
    if (this.of(id)) this.paint(this.of(id));
    const q = await api('codes_qr', id), img = b.querySelector('[data-qr]'); if (q && img && this.open === id) { img.onload = () => img.classList.add('on'); img.src = q.qr; }
  },

  /* ---------- getting */
  type() {
    const b = this.show('type', `${closeX}<h2>Get files with a code</h2><p class="sub">Type the code or paste the link that the other person gave you.</p>
      <input class="codein" id="cdin" maxlength="300" placeholder="XXXXX-XXXXX" autocomplete="off" autocapitalize="characters" spellcheck="false" aria-label="Code or link">
      <div class="scan" id="cdline" role="status"></div><div class="acts"><button class="btn ghost" data-close>Cancel</button><button class="btn primary" data-go disabled>Look</button></div>`);
    const f = $('#cdin'), go = b.querySelector('[data-go]');
    f.addEventListener('input', () => {
      if (!/[/#:]/.test(f.value)) { const c = f.value.toUpperCase().replace(/[^A-Z0-9]/g, '').slice(0, 10); if (f.selectionStart === f.value.length) f.value = c.length > 5 ? c.slice(0, 5) + '-' + c.slice(5) : c; go.disabled = c.length !== 10; }
      else go.disabled = f.value.length < 10;
      f.classList.toggle('link', f.value.length > 12);
    });
    const send = async () => { if (go.disabled) return; go.disabled = true; const r = await api('codes_get', f.value);
      if (r && r.id) this.look(r.id); else { $('#cdline').className = 'scan bad'; $('#cdline').textContent = (r && r.error || 'That did not work') + '.'; go.disabled = false; } };
    f.addEventListener('keydown', e => { if (e.key === 'Enter') { e.preventDefault(); send(); } }); go.addEventListener('click', send); setTimeout(() => f.focus(), 80);
  },
  look(id) {
    const b = this.show(id, `${closeX}<h2 class="cdname" data-t="name">Looking for the sender</h2><p class="sub" data-t="what"></p><div class="cditems" data-t="items"></div>
      <div class="cdnow" role="status"><span data-t="now"></span><div data-t="bar"></div><small data-t="slow"></small></div><div class="acts" data-t="acts"></div>`);
    b.querySelector('[data-t=acts]').addEventListener('click', e => { const k = e.target.dataset.do; if (!k) return;
      if (k === 'yes') { e.target.disabled = true; api('codes_accept', id); } else if (k === 'open') { api('codes_open', id); Sheet.close(); } else if (k === 'again') this.answer2(id); else { api('codes_stop', id); Sheet.close(); if (k === 'retype') this.type(); } });
    if (this.of(id)) this.paint(this.of(id));
  },
  async answer2(id) { const r = await api('codes_again', id); if (r && r.error) toast(r.error, 'warn'); },

  paint(x) {
    const b = $('#sheetbox'), t = k => b.querySelector(`[data-t=${k}]`); if (!t('now')) return;
    if (x.name) put(t('name'), esc(x.name));
    put(t('what'), x.size || x.count ? esc(this.what(x)) + (x.dir === 'in' && x.who ? ` from <b>${esc(x.who)}</b>` : x.left != null && x.state === 'ready' ? ` · works for ${this.time(x.left)} more` : '') : '');
    put(t('bar'), this.bar(this.part(x)));
    put(t('slow'), this.slow(x) ? 'The two devices could not connect directly, so this goes through a slow free relay. The same Wi-Fi, or another network on one side, is much faster.' : '');
    if (x.dir === 'out') {
      const on = x.state === 'ready'; put(t('code'), x.code.split('-').map(esc).join('<wbr>-')); put(t('now'), (on && !x.guests.length ? '<i class="pulse"></i>' : '') + esc(this.say(x)));
      b.querySelectorAll('[data-copy]').forEach(e => { e.disabled = !on; }); b.querySelector('.cdcode').classList.toggle('spent', x.state === 'done' || x.state === 'over'); b.querySelector('[data-end]').hidden = !on && x.state !== 'opening'; b.querySelector('.cdopt').hidden = !on && x.state !== 'opening';
      return;
    }
    const some = x.items.length > 1 || x.items.some(i => i[0].includes('/'));
    put(t('items'), some && x.state === 'offered' ? x.items.map(i => `<div><span>${esc(i[0])}</span><small>${this.size(i[1])}</small></div>`).join('') + (x.count > x.items.length ? `<div><small>and ${x.count - x.items.length} more</small></div>` : '') : '');
    put(t('now'), (x.state === 'finding' ? '<span class="spin"></span>' : '') + (x.state === 'offered' ? (x.done ? `${this.size(x.done)} of it is here already. ` : '') + 'It goes to your folder for received files.' : esc(this.say(x)) + (x.state === 'failed' ? '.' : '')));
    t('now').classList.toggle('bad', x.state === 'failed');
    const a = (k, w, c = '') => `<button class="btn ${c}" data-do="${k}">${w}</button>`;
    put(t('acts'), { finding: a('stop', 'Cancel', 'ghost'), offered: a('stop', 'No thanks', 'ghost') + a('yes', x.done ? 'Go on' : 'Download', 'primary'), active: a('stop', 'Stop', 'danger') + '<button class="btn" data-close>Keep going in the background</button>',
      paused: a('stop', 'Give up', 'danger') + a('again', 'Try again', 'primary'), done: '<button class="btn" data-close>Done</button>' + a('open', 'Show in folder', 'primary'), failed: '<button class="btn ghost" data-close>Close</button>' + a('retype', 'Type another code', 'primary') }[x.state]);
  },
  wire() {
    Object.assign(I, { qr: '<rect x="3.5" y="3.5" width="6.5" height="6.5" rx="1"/><rect x="14" y="3.5" width="6.5" height="6.5" rx="1"/><rect x="3.5" y="14" width="6.5" height="6.5" rx="1"/><path d="M14 14h2.5v2.5M20.5 14v6.5H17M14 20.5v-1"/>' });
    $('#cd-files').addEventListener('click', () => this.pick(false)); $('#cd-folder').addEventListener('click', () => this.pick(true)); $('#cd-get').addEventListener('click', () => this.type());
    $('#cd-list').addEventListener('click', e => { const d = e.target.closest('[data-cd]')?.dataset; if (!d) return;
      if (d.cd === 'share') this.share(d.id); else if (d.cd === 'look') this.look(d.id); else if (d.cd === 'again') this.answer2(d.id); else api(d.cd === 'open' ? 'codes_open' : 'codes_stop', d.id); });
  },
};
