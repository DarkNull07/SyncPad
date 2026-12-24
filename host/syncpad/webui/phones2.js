/* SyncPad window · the "Phone to phone" section: files and copied text from one paired phone to another.
   PhonesPage.mount(el, {api, svg, esc, go}), unmount(), state(d). state may come at any time (phones.py, state()). */
'use strict';
window.PhonesPage = (() => {
  let D = { on: true, phones: [], items: [], always: [] };
  let H = null, U = null;                 // helpers, and the page while it is shown
  let from = '', to = '';                 // the pair that was chosen
  let F = null;                           // the open folder of the sending phone: {id, path, parent, name, items, err, busy}
  let picked = new Set(), asked = 0, sending = false;

  const SWAP = '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M4 12h15m0 0-6-6m6 6-6 6"/></svg>';
  const MOST = 50;                        // files in one send
  const kind = n => { const e = String(n).split('.').pop().toLowerCase(); return /^(jpe?g|png|gif|webp|heic|bmp)$/.test(e) ? 'img' : /^(mp4|mkv|mov|webm|avi|3gp)$/.test(e) ? 'video'
    : /^(mp3|wav|flac|m4a|ogg|opus|aac)$/.test(e) ? 'audio' : /^(zip|rar|7z|tar|gz)$/.test(e) ? 'zip' : 'file'; };
  const sz = s => s < 0 ? '' : s >= 1e9 ? (s / 1e9).toFixed(1) + ' GB' : s >= 1e6 ? (s / 1e6).toFixed(1) + ' MB' : s >= 1e3 ? Math.round(s / 1e3) + ' kB' : s + ' B';
  const $ = s => U.el.querySelector(s);
  const phone = id => D.phones.find(p => p.id === id);
  const put = (el, html) => { if (el && el._html !== html) { el.innerHTML = el._html = html; } };

  function choose() {
    const ids = D.phones.map(p => p.id), order = [...D.phones].sort((a, b) => b.live - a.live).map(p => p.id);
    if (!ids.includes(from) || from === to) from = order.find(i => i !== to) || order[0] || '';
    if (!ids.includes(to) || from === to) to = order.find(i => i !== from) || '';
  }
  const link = p => p.live ? `Connected${p.via === 'USB' ? ' by cable' : p.via ? ` over ${p.via === 'Internet' ? 'the internet' : p.via}` : ''}` : 'Not connected';

  /* ================================================================ the two phones */
  function side(which, p) {
    const e = H.esc, others = D.phones.filter(x => x.id !== (which === 'from' ? to : from));
    if (!p) return `<div class="p2add"><div class="p2pic">${H.svg('plus')}</div><div><b>${D.phones.length ? 'Add a second phone' : which === 'from' ? 'Your phone' : 'Another phone'}</b><small>${D.phones.length ? 'Open SyncPad on it and scan the code' : 'Not paired yet'}</small></div></div>`;
    const many = D.phones.length > 2;
    return `<div class="p2pic">${H.svg('phone')}</div><div class="p2who"><span class="k">${which === 'from' ? 'From' : 'To'}</span>
      <b class="${many ? 'pickable' : ''}"><span>${e(p.name)}</span>${many ? `<svg viewBox="0 0 24 24" aria-hidden="true"><path d="m7 10 5 5 5-5"/></svg><select data-pick="${which}" aria-label="${which === 'from' ? 'Send from' : 'Send to'}">${others.map(o => `<option value="${e(o.id)}"${o.id === p.id ? ' selected' : ''}>${e(o.name)}</option>`).join('')}</select>` : ''}</b>
      <small><i class="dot ${p.live ? '' : 'off'}"></i>${link(p)}</small></div>`;
  }

  /* ================================================================ the sending phone's files */
  async function browse(path) {
    const id = from, n = ++asked;
    F = { ...(F && F.id === id ? F : { id, items: [], name: 'Phone storage', path: '' }), busy: true, err: '' };
    if (F.path !== path) picked.clear();
    render();
    const r = await H.api('p2p_browse', id, path);
    if (n !== asked || !U) return;
    picked.clear();
    F = r && !r.err ? { id, ...r } : { ...F, busy: false, err: (r && r.err) || 'The phone did not answer. Try again', want: path };
    render();
    const list = $('.p2list'); if (list) list.scrollTop = 0;
  }
  /* What stands in the way of sending from here, as [title, text, button, action], or null. */
  function blocked(a, b) {
    const e = H.esc;
    if (!D.on) return ['Sending between phones is off', 'Turn it on to send through this laptop.', 'Turn on', 'on'];
    if (!a) return ['Pair your two phones', 'Scan the code on the Phones page with SyncPad on each of them.', 'Pair a phone', 'pair'];
    if (!b) return ['One more phone', `${e(a.name)} is here. Scan the code on the Phones page with the other one.`, 'Add a phone', 'pair'];
    if (b.old) return [`Update SyncPad on ${e(b.name)}`, 'The version on that phone cannot take anything from another phone yet.', '', ''];
    if (!a.live) return [`Open SyncPad on ${e(a.name)}`, 'It connects by itself, and its files show up here.', '', ''];
    return null;
  }
  function files(a, b) {
    const e = H.esc, stop = blocked(a, b);
    if (stop) return `<div class="p2msg">${!D.on || !b ? `<div class="p2duo"><i class="${a ? 'here' : ''}">${H.svg('phone')}</i>${SWAP}<i class="${b ? 'here' : ''}">${H.svg('phone')}</i></div>` : `<div class="p2ic">${H.svg('phone')}</div>`}<h2>${stop[0]}</h2><p>${stop[1]}</p>${stop[2] ? `<button class="btn primary" data-do="${stop[3]}">${stop[2]}</button>` : ''}</div>`;
    if (F && F.err) return `<div class="p2msg"><div class="p2ic">${H.svg('folder')}</div><h2>${e(F.err)}</h2><p>You can also send from the phone itself: on ${e(a.name)}, open More and tap Send to another phone.</p><button class="btn" data-do="again">Try again</button></div>`;
    if (!F || F.busy && !F.items.length) return '<div class="p2msg"><span class="spin"></span></div>';
    if (!F.items.length) return '<div class="p2msg"><p>This folder is empty</p></div>';
    return F.items.map((it, i) => `<button class="prow ${it.d ? 'dir' : ''} ${picked.has(i) ? 'sel' : ''}" role="option" aria-selected="${picked.has(i)}" data-i="${i}"><span class="pic">${H.svg(it.d ? 'folder' : picked.has(i) ? 'check' : kind(it.n))}</span><b>${e(it.n)}</b><small>${it.d ? '' : sz(it.s)}</small></button>`).join('');
  }

  /* ================================================================ what is on its way */
  const WHY = {
    laptop: 'Cancelled here', off: 'Stopped: sending between phones was turned off', expired: 'Nobody answered for a day', unpaired: 'One of the phones is not paired any more',
    full: 'This laptop is running out of free space', changed: 'The file changed while it was sent', read: 'The phone could not read the file', refused: 'The phone did not let this laptop read the file',
  };
  function words(i) {
    const there = (phone(i.toId) || {}).live, back = (phone(i.fromId) || {}).live;
    switch (i.state) {
      case 'asking': return there ? `Waiting for an answer on ${i.to}` : `Waits until SyncPad is opened on ${i.to}`;
      case 'moving': return !there ? `Goes on when SyncPad is opened on ${i.to}` : !i.full && !back && i.given >= i.got ? `Goes on when SyncPad is opened on ${i.from}` : 'Sending';
      case 'done': return 'Arrived';
      case 'part': return `${i.arrived} of ${i.count} arrived`;
      case 'declined': return `Declined on ${i.to}`;
    }
    return i.why === 'sender' ? `Cancelled on ${i.from}` : i.why === 'receiver' ? `Cancelled on ${i.to}` : i.why === 'space' ? `${i.to} has no free space left` : i.why === 'save' ? `${i.to} could not save it`
      : i.why === 'old' ? `${i.to} needs the newest SyncPad` : i.why === 'dropped' ? `Lost the connection to ${i.from}` : WHY[i.why] || 'It did not work';
  }
  function row(i) {
    const e = H.esc, going = i.state === 'asking' || i.state === 'moving', bad = !going && i.state !== 'done';
    const name = i.kind === 'clip' ? 'Copied text' : i.count > 1 ? `${i.name} and ${i.count - 1} more` : i.name;
    return `<span class="fi ${bad ? 'bad' : i.state === 'done' ? '' : 'muted'}">${H.svg(i.kind === 'clip' ? 'clip' : bad ? 'warn' : i.state === 'done' ? 'check' : kind(i.name))}</span>
      <div><b title="${e(name)}">${e(name)}</b><small class="p2way"><span>${e(i.from)}</span>${SWAP}<span>${e(i.to)}</span></small><small class="p2st">${e(words(i))}<span data-pct></span></small>${going && i.kind !== 'clip' && !(i.state === 'asking' && i.full) ? '<span class="bar"><i></i></span>' : ''}</div>
      ${going ? `<button class="ibtn" data-cancel="${e(i.id)}" aria-label="Cancel" title="Cancel">${H.svg('x')}</button>` : bad ? `<button class="btn sm ghost" data-retry="${e(i.id)}">Send again</button>` : ''}`;
  }
  function transfers() {
    const box = $('.p2items'), old = new Map([...box.children].filter(c => c.dataset.id).map(c => [c.dataset.id, c]));
    if (!D.items.length) { put(box, '<div class="empty">What you send shows up here</div>'); $('[data-do=clear]').hidden = true; return; }
    if (box._html) { box.innerHTML = ''; box._html = ''; }
    D.items.forEach((i, n) => {
      let li = old.get(i.id);
      if (!li) { li = document.createElement('div'); li.className = `li ${U.ready ? 'enter' : ''}`; li.dataset.id = i.id; }
      old.delete(i.id);
      put(li, row(i));
      if (box.children[n] !== li) box.insertBefore(li, box.children[n] || null);
      // The bar: what came in from the sending phone while it waits, what went out once it was accepted.
      const at = i.state === 'moving' ? i.given : i.got, part = i.size > 0 ? Math.min(1, at / i.size) : 0;
      const bar = li.querySelector('.bar i'), pct = li.querySelector('[data-pct]');
      if (bar) { bar.style.width = `${part * 100}%`; bar.classList.toggle('live', i.state === 'moving' && i.size < 0); if (i.size < 0) bar.style.width = '100%'; }
      pct.textContent = i.kind === 'clip' || (i.state === 'asking' || i.state === 'moving') && words(i).includes(' is opened ') ? '' : i.state === 'moving' && i.size > 0 ? ` · ${Math.floor(part * 100)}% of ${sz(i.size)}` : i.size >= 0 ? ` · ${sz(i.size)}` : '';
    });
    old.forEach(li => li.remove());
    $('[data-do=clear]').hidden = D.items.every(i => i.state === 'asking' || i.state === 'moving');
  }

  /* ================================================================ drawing */
  function render() {
    if (!U) return;
    choose();
    const a = phone(from), b = phone(to), free = !blocked(a, b);
    const root = $('.p2'); root.classList.toggle('off', !D.on);
    root.classList.toggle('bare', !D.on || !b); root.classList.toggle('alone', (!D.on || !b) && !D.items.length);       // nothing to send yet: one card is enough
    if (!(document.activeElement && document.activeElement.matches('.p2 select'))) { put($('[data-side=from]'), side('from', a)); put($('[data-side=to]'), side('to', b)); }
    $('[data-side=from]').classList.toggle('none', !a); $('[data-side=to]').classList.toggle('none', !b);
    $('.p2swap').disabled = !a || !b;
    $('.p2 .sw input').checked = D.on;
    if (free && (!F || F.id !== from)) return browse('');
    if (!free) { F = null; picked.clear(); }
    put($('.p2list'), files(a, b));
    const open = free && F && !F.err;
    $('.p2files').classList.toggle('plain', !open);
    $('.fhead b').textContent = open ? (F.path ? F.name : `Files on ${a.name}`) : '';
    $('[data-do=up]').disabled = !open || !F.path;
    const n = picked.size, go = $('[data-do=send]');
    go.disabled = !open || !n || n > MOST || sending;
    go.textContent = n > MOST ? `Up to ${MOST} at once` : n ? `Send ${n} file${n > 1 ? 's' : ''}` : 'Choose files to send';
    $('[data-do=clip]').disabled = !free;
    put($('.p2hint'), !free ? '' : D.always.some(x => x.to === to && x.from === from) ? `${H.esc(b.name)} takes it without asking.` : b.live ? `${H.esc(b.name)} asks before anything is saved there.` : `${H.esc(b.name)} is asked as soon as SyncPad is opened on it, within a day.`);
    put($('.p2always'), D.always.map(x => `<div class="p2al"><span>${H.esc(x.toName)} always accepts from ${H.esc(x.fromName)}</span><button class="btn sm ghost" data-ask="${H.esc(x.to)} ${H.esc(x.from)}">Ask again</button></div>`).join(''));
    transfers();
    U.ready = true;
  }

  async function act(what) {
    if (what === 'swap') { [from, to] = [to, from]; F = null; picked.clear(); const s = $('.p2swap'); s.classList.remove('turn'); void s.offsetWidth; s.classList.add('turn'); render(); }
    if (what === 'on') { D = { ...D, on: true }; render(); H.api('p2p_set', true); }
    if (what === 'pair') H.go('phones');
    if (what === 'again') browse(F && F.want || '');
    if (what === 'up') browse(F.parent || '');
    if (what === 'reload') browse(F ? F.path : '');
    if (what === 'clip') H.api('p2p_clip', from, to);
    if (what === 'clear') H.api('p2p_clear');
    if (what === 'send') {
      const list = [...picked].map(i => F.items[i]).filter(Boolean).map(f => ({ path: f.p, name: f.n, size: f.s }));
      sending = true; render();
      const ok = await H.api('p2p_send', from, to, list);
      sending = false; if (ok) picked.clear();
      render();
    }
  }
  function click(ev) {
    const b = ev.target.closest('button'); if (!b || b.disabled) return;
    const d = b.dataset;
    if (d.do) act(d.do);
    else if (d.cancel) H.api('p2p_cancel', d.cancel);
    else if (d.retry) H.api('p2p_retry', d.retry);
    else if (d.ask) H.api('p2p_ask_again', ...d.ask.split(' '));
    else if (d.i) {
      const n = +d.i, it = F.items[n];
      if (it.d) return void browse(it.p);
      picked.has(n) ? picked.delete(n) : picked.add(n);
      const top = $('.p2list').scrollTop; render(); $('.p2list').scrollTop = top; $(`.prow[data-i="${n}"]`).focus({ preventScroll: true });
    }
  }
  function change(ev) {
    const t = ev.target;
    if (t.dataset.pick) { if (t.dataset.pick === 'from') from = t.value; else to = t.value; F = F && F.id === from ? F : null; picked.clear(); t.blur(); render(); }
    else if (t.type === 'checkbox') { D = { ...D, on: t.checked }; render(); H.api('p2p_set', t.checked); }
  }

  const BODY = () => `<div class="p2">
    <header class="ph"><h1>Phone to phone</h1><p class="sub">Files and copied text from one phone to the other, through this laptop</p></header>
    <p class="p2direct">${H.svg('phone')}<span>Your phones can do this without the laptop too. On one of them: <b>More</b>, <b>Phones</b>, <b>Show my code</b>. Scan it with the other.</span></p>
    <section class="p2pair"><div class="p2side" data-side="from"></div><button class="p2swap" data-do="swap" aria-label="Swap the two phones" title="Swap">${SWAP}</button><div class="p2side" data-side="to"></div></section>
    <div class="p2cols">
      <section class="card p2files"><div class="fhead"><button class="ibtn" data-do="up" aria-label="Up one folder"><svg viewBox="0 0 24 24"><path d="m15 18-6-6 6-6"/></svg></button><b></b><button class="ibtn" data-do="reload" aria-label="Reload">${H.svg('refresh')}</button></div>
        <div class="plist p2list" role="listbox" aria-multiselectable="true" aria-label="Files on the sending phone"></div>
        <p class="m p2hint"></p>
        <div class="row p2acts"><button class="btn primary" data-do="send">Choose files to send</button><button class="btn" data-do="clip">${H.svg('clip')}Send clipboard</button></div></section>
      <section class="card p2right"><div class="fhead"><b>On its way and recent</b><button class="btn sm ghost" data-do="clear" hidden>Clear</button></div>
        <div class="list tight p2items"></div><div class="p2always"></div>
        <label class="sw p2switch"><div><b>Phones may send to each other</b><small>The phone that gets something is asked first</small></div><input type="checkbox"><span class="track"><span class="knob"></span></span></label></section>
    </div></div>`;

  return {
    mount(el, helpers) {
      H = helpers; U = { el, ready: false }; F = null; picked.clear();
      el.innerHTML = BODY(); el.onclick = click; el.onchange = change;
      render();
    },
    unmount() { if (U) { U.el.onclick = U.el.onchange = null; U = null; asked++; } },
    state(d) { if (!d) return; D = d; render(); },
  };
})();
