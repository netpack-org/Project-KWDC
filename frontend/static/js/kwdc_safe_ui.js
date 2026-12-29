// Loaded first on every page: cleaning of typed text, and an eye button on every password / PIN field.
(function () {
  'use strict';
  const MAP = { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' };
  /** Text that somebody typed, safe to place in a page. */
  window.escapeHtml = (v) => String(v ?? '').replace(/[&<>"']/g, (c) => MAP[c]);
  /** The same for text inside a button's own code: onclick="open('${jsArg(name)}')" */
  window.jsArg = (v) => window._kwdcEsc(String(v ?? '').replace(/\\/g, '\\\\').replace(/'/g, "\\'").replace(/[\r\n\u2028\u2029]+/g, ' '));
  window._kwdcEsc = window.escapeHtml;

  const EYE = '<path d="M2 12s3.6-7 10-7 10 7 10 7-3.6 7-10 7-10-7-10-7Z"/><circle cx="12" cy="12" r="3"/>';
  const icon = (off) => `<svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${EYE}${off ? '<path d="M4 4l16 16"/>' : ''}</svg>`;

  function addEye(input) {
    if (input.dataset.eye || document.querySelector(`[data-toggle="${CSS.escape(input.id || '-')}"]`)) return;
    input.dataset.eye = '1';
    const wrap = document.createElement('span');
    wrap.style.cssText = 'position:relative;display:block;width:100%';
    input.parentNode.insertBefore(wrap, input);
    wrap.appendChild(input);
    input.style.paddingRight = '42px';
    const b = document.createElement('button');
    b.type = 'button';
    b.style.cssText = 'position:absolute;top:0;bottom:0;right:0;width:42px;display:flex;align-items:center;justify-content:center;background:none;border:0;color:#64748b;cursor:pointer';
    const draw = () => {
      const hidden = input.type === 'password';
      b.innerHTML = icon(!hidden);
      b.setAttribute('aria-label', hidden ? 'Show password' : 'Hide password');
      b.title = hidden ? 'Show' : 'Hide';
    };
    b.addEventListener('click', (e) => {
      e.preventDefault();
      input.type = input.type === 'password' ? 'text' : 'password';
      draw();
      input.focus();
    });
    draw();
    wrap.appendChild(b);
  }
  const scan = (root) => root.querySelectorAll && root.querySelectorAll('input[type="password"]').forEach(addEye);
  function start() {
    scan(document);
    new MutationObserver((list) => list.forEach((m) => m.addedNodes.forEach((n) => {
      if (n.nodeType !== 1) return;
      if (n.matches('input[type="password"]')) addEye(n); else scan(n);
    }))).observe(document.body, { childList: true, subtree: true });
  }
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', start); else start();
})();
