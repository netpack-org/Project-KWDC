/* When a person signs in with the right password but never confirmed their email, the server answers
   needs_code. This opens a small window for the 6-digit code; once it is right, the sign-in that was
   waiting goes on as normal. It works for every sign-in form on the website without changing them. */
(function () {
  const realFetch = window.fetch.bind(window);
  const send = (path, body) => realFetch(path, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) });

  function askCode(email, note) {
    return new Promise((resolve) => {
      const box = document.createElement('dialog');
      box.setAttribute('aria-labelledby', 'kwdcCodeTitle');
      box.style.cssText = 'border:0;border-radius:16px;padding:24px;width:min(92vw,380px);margin:auto;color:#0f172a;background:#fff;font-size:14px;line-height:1.5;box-shadow:0 20px 50px rgba(2,6,23,.35)';
      box.innerHTML = `<form>
        <h3 id="kwdcCodeTitle" style="font-size:18px;font-weight:700;margin:0 0 6px">Confirm your email</h3>
        <p data-note style="margin:0 0 14px;color:#475569"></p>
        <label style="display:block;font-weight:600;margin-bottom:6px" for="kwdcCodeInput">6-digit code</label>
        <input id="kwdcCodeInput" inputmode="numeric" autocomplete="one-time-code" maxlength="6" required
          style="width:100%;box-sizing:border-box;padding:12px;border:1px solid #94a3b8;border-radius:10px;font-size:20px;letter-spacing:6px;text-align:center;color:#0f172a;background:#fff">
        <p data-msg role="status" style="min-height:21px;margin:8px 0;color:#b91c1c"></p>
        <button type="submit" style="width:100%;padding:12px;border:0;border-radius:10px;background:#0f172a;color:#fff;font-weight:700">Confirm and sign in</button>
        <div style="display:flex;justify-content:space-between;margin-top:12px">
          <button type="button" data-again style="border:0;background:none;color:#0369a1;font-weight:600;padding:6px 0">Send the code again</button>
          <button type="button" data-close style="border:0;background:none;color:#475569;font-weight:600;padding:6px 0">Cancel</button>
        </div></form>`;
      const el = (x) => box.querySelector(x);
      const say = (text, ok) => { el('[data-msg]').textContent = text; el('[data-msg]').style.color = ok ? '#047857' : '#b91c1c'; };
      const end = (value) => { box.close(); box.remove(); resolve(value); };
      el('[data-note]').textContent = note;
      box.addEventListener('cancel', (e) => { e.preventDefault(); end(null); });
      el('[data-close]').onclick = () => end(null);
      el('[data-again]').onclick = async () => {
        try {
          const r = await send('/api/auth/resend-otp', { email });
          const d = await r.json();
          say(r.ok ? 'A new code was sent. Check your spam folder too.' : (d.detail || 'Could not send the code.'), r.ok);
        } catch (e) { say('No internet connection. Please try again.'); }
      };
      el('form').addEventListener('submit', async (e) => {
        e.preventDefault();
        const button = el('[type=submit]');
        button.disabled = true;
        try {
          const r = await send('/api/auth/verify-otp', { email, otp_code: el('input').value.trim() });
          if (r.ok) return end(r);
          const d = await r.json();
          say(typeof d.detail === 'string' ? d.detail : 'Type the 6-digit code from your email.');
        } catch (x) { say('No internet connection. Please try again.'); }
        button.disabled = false;
        return undefined;
      });
      document.body.appendChild(box);
      box.showModal();
      el('input').focus();
    });
  }

  window.fetch = async function (input, init) {
    const res = await realFetch(input, init);
    const url = typeof input === 'string' ? input : (input && input.url) || '';
    if (res.status !== 403 || !/\/api\/auth\/login$/.test(url.split('?')[0])) return res;
    const d = await res.clone().json().catch(() => ({}));
    if (!d.needs_code) return res;
    return (await askCode(d.email, d.detail)) || res;      // the answer to a right code is the same as a sign-in
  };
}());
