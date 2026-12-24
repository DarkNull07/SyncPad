'use strict';
// The code is after the #, which browsers never send to a website.
const $ = (id) => document.getElementById(id);
function show() {
  const c = location.hash.slice(1, 40).replace(/%2d/gi, '').toUpperCase().replace(/[^A-Z0-9]/g, '');
  const ok = /^[A-HJ-NP-Z2-9]{10}$/.test(c);
  $('has').hidden = !ok; $('none').hidden = ok;
  if (!ok) return;
  const code = c.slice(0, 5) + '-' + c.slice(5);
  $('code').textContent = code;
  // Only the phone app opens links. On a laptop the code is pasted into SyncPad.
  const phone = /Android/i.test(navigator.userAgent);
  $('open').hidden = !phone; $('how').hidden = phone;
  $('open').href = 'syncpad://get/' + code;
}
$('copy').addEventListener('click', async () => {
  try { await navigator.clipboard.writeText($('code').textContent); $('copy').textContent = 'Copied'; } catch { getSelection().selectAllChildren($('code')); }
});
addEventListener('hashchange', show);
show();
