/*
 * KTM-WDC notifications for every dashboard.
 * - kwdcOpenNotif(id, eventType, relatedType): marks it read and opens the related tab.
 * - Small pop-ups for new alerts at the bottom-right (max 2, they fade after 12 s, never over the header).
 * - Pages that had no notifications (fleet, equipment, in-charge, security) get a bell with a drop-down list.
 */
(function () {
  if (window.__kwdcNotifyLoaded) return;
  window.__kwdcNotifyLoaded = true;

  const path = (location.pathname || '').toLowerCase();
  const PAGE = ['admin', 'client', 'owner', 'fleet', 'incharge', 'security', 'equipment'].find((p) => path.startsWith('/' + p)) || '';
  const IS_ADMIN = PAGE === 'admin';

  // First matching rule wins. Text matched = "EVENT_TYPE RELATED_TYPE".
  const ROUTES = {
    admin: [
      [/KYC|USER/, 'users'], [/STORAGE|WAREHOUSE_SUBMITTED|ADMIN_STORAGE/, 'pending'], [/SCHEDULE/, 'client-requests'],
      [/FEATURE/, 'feature-requests'], [/LEASE_EXPIRING/, 'expiring-leases'], [/PAYOUT/, 'payouts'],
      [/INSURANCE|CLAIM/, 'insurance'], [/PAYMENT|LEASE_BILL|REFUND|COMMISSION|INVOICE/, 'finance'],
      [/SOS|INCIDENT|REPAIR|CHECKLIST|TEMPERATURE|SHIFT|STOCK_COUNT|ARRIVAL|GATE_PASS/, 'logs'],
      [/EQUIPMENT|MACHINE/, 'machineries'], [/FREIGHT|DISPATCH|FLEET|VEHICLE/, 'fleet-radar'], [/BOOKING|LEASE|SLA/, 'bookings'],
    ],
    client: [
      [/GATE_PASS|INBOUND_ASSIST/, 'gatepass'], [/ARRIVAL|STOCK|INSURANCE|CLAIM/, 'operations'], [/SCHEDULE/, 'schedule-request'],
      [/PAYMENT|INVOICE|LEASE_BILL|REFUND/, 'invoices'], [/FREIGHT|DISPATCH/, 'pickup-dispatch'], [/EQUIPMENT/, 'equipment'],
      [/BOOKING|LEASE|REQUEST|CONTRACT|SLA|STORAGE/, 'bookings'],
    ],
    owner: [
      [/KYC/, 'kyc'], [/REPAIR|INCIDENT|SOS|CHECKLIST|TEMPERATURE|SHIFT/, 'health'], [/PAYOUT/, 'payouts'],
      [/CHANGES|HOLD|MAINTENANCE/, 'maintenance'], [/LEASE|BOOKING/, 'leases'], [/STORAGE|WAREHOUSE/, 'properties'],
    ],
    fleet: [[/COMMISSION|PAYOUT|PAYMENT|EARN/, 'earnings'], [/VEHICLE|KYC/, 'vehicles'], [/DRIVER/, 'drivers'], [/FREIGHT|DISPATCH|JOB|ORDER/, 'jobs']],
    incharge: [
      [/GATE_PASS|ARRIVAL|INBOUND_ASSIST/, 'gatepass'], [/STOCK/, 'stock'], [/SOS|INCIDENT|HAZARD/, 'hazards'],
      [/REPAIR|SHIFT|HANDOVER|CHECKLIST|TEMPERATURE/, 'logs'], [/WAREHOUSE/, 'facilities'],
    ],
    security: [[/PATROL/, 'patrols'], [/ROSTER|GUARD/, 'roster'], [/.*/, 'incidents']],
    equipment: [],
  };

  function token() {
    const t = localStorage.getItem(IS_ADMIN ? 'kwdc_admin_token' : 'kwdc_token') || sessionStorage.getItem('kwdc_token')
      || localStorage.getItem('kwdc_token') || localStorage.getItem('kwdc_admin_token');
    return t && t !== 'null' && t !== 'undefined' ? t : null;
  }
  function headers() {
    const t = token();
    return t ? { Authorization: 'Bearer ' + t, 'X-Requested-With': 'XMLHttpRequest' } : null;
  }
  function esc(v) {
    return String(v == null ? '' : v).replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
  }
  const listUrl = IS_ADMIN ? '/api/admin/notifications' : '/api/warehouses/notifications';
  const readUrl = (id) => (IS_ADMIN ? `/api/admin/notifications/${id}/read` : `/api/warehouses/notifications/${id}/read`);

  window.kwdcNotifTab = function (eventType, relatedType) {
    const text = `${eventType || ''} ${relatedType || ''}`.toUpperCase();
    const rule = (ROUTES[PAGE] || []).find(([re]) => re.test(text));
    return rule ? rule[1] : null;
  };

  /** Marks the notification read and opens the related tab (falls back to the notifications list). */
  window.kwdcOpenNotif = async function (id, eventType, relatedType) {
    const h = headers();
    if (h && id) { try { await fetch(readUrl(id), { method: 'POST', headers: h }); } catch (_) {} }
    const pop = document.getElementById(`kwdcNotifPop-${id}`);
    if (pop) pop.remove();
    closePanel();
    const tab = window.kwdcNotifTab(eventType, relatedType);
    const hasNotifTab = ['admin', 'client', 'owner'].includes(PAGE);
    const target = tab || (hasNotifTab ? 'notifications' : null);
    if (target && typeof window.switchTab === 'function') {
      try { window.switchTab(target); } catch (_) {}
      window.scrollTo({ top: 0, behavior: 'smooth' });
    } else if (!target) {
      openPanel();
    }
    refresh(false);
    if (typeof window.loadClientNotificationsCount === 'function') window.loadClientNotificationsCount();
    if (typeof window.loadOwnerNotifications === 'function') window.loadOwnerNotifications();
    if (IS_ADMIN && typeof window.loadAdminNotifications === 'function') window.loadAdminNotifications(false);
  };

  /* ---------------- pop-ups (bottom-right, max 2) ---------------- */
  function popWrap() {
    let w = document.getElementById('kwdcNotifPopups');
    if (!w) {
      w = document.createElement('div');
      w.id = 'kwdcNotifPopups';
      w.style.cssText = 'position:fixed;right:16px;bottom:16px;z-index:60;display:flex;flex-direction:column;gap:8px;width:340px;max-width:calc(100vw - 32px);pointer-events:none;';
      document.body.appendChild(w);
    }
    return w;
  }
  function showPopup(n) {
    if (document.getElementById(`kwdcNotifPop-${n.id}`)) return;
    const w = popWrap();
    const card = document.createElement('div');
    card.id = `kwdcNotifPop-${n.id}`;
    card.style.cssText = 'pointer-events:auto;cursor:pointer;background:#fff;border:2px solid #f97316;border-radius:14px;padding:10px 12px;box-shadow:0 10px 25px rgba(0,0,0,.15);font-family:inherit;';
    card.innerHTML = `
      <div style="display:flex;justify-content:space-between;gap:8px;align-items:flex-start">
        <div style="min-width:0">
          <div style="font-size:10px;font-weight:700;color:#c2410c;text-transform:uppercase;letter-spacing:.04em">${esc((n.event_type || 'Alert').replace(/_/g, ' '))}</div>
          <div style="font-size:12px;font-weight:700;color:#0f172a;margin-top:2px">${esc(n.title)}</div>
          <div style="font-size:11px;color:#475569;margin-top:2px;overflow:hidden;display:-webkit-box;-webkit-line-clamp:2;-webkit-box-orient:vertical">${esc(n.message)}</div>
          <div style="font-size:10px;color:#ea580c;font-weight:700;margin-top:4px">Tap to open &rarr;</div>
        </div>
        <button type="button" aria-label="Close" style="border:0;background:none;color:#94a3b8;font-size:16px;line-height:1;cursor:pointer;padding:2px">&times;</button>
      </div>`;
    card.addEventListener('click', () => window.kwdcOpenNotif(n.id, n.event_type, n.related_type));
    card.querySelector('button').addEventListener('click', (e) => { e.stopPropagation(); card.remove(); });
    w.prepend(card);
    while (w.children.length > 2) w.lastElementChild.remove();
    setTimeout(() => { if (card.isConnected) card.remove(); }, 12000);
  }
  window.kwdcShowNotifPopup = showPopup;

  /* ---------------- bell + drop-down (pages without notifications) ---------------- */
  const NEEDS_BELL = ['fleet', 'incharge', 'security', 'equipment'].includes(PAGE);
  let panel = null;
  function closePanel() { if (panel) panel.style.display = 'none'; }
  function openPanel() { if (panel) { panel.style.display = 'block'; refresh(false); } }
  function addBell() {
    if (!NEEDS_BELL || document.getElementById('kwdcBellBtn')) return;
    const anchor = document.getElementById('langBtn');
    if (!anchor || !anchor.parentNode) return;
    const btn = document.createElement('button');
    btn.type = 'button';
    btn.id = 'kwdcBellBtn';
    btn.title = 'Notifications';
    btn.className = 'kwdc-header-util relative inline-flex items-center justify-center w-9 h-9 rounded-lg border border-slate-200 bg-white hover:bg-slate-50 text-slate-600 shrink-0 transition';
    btn.innerHTML = '<span style="font-size:16px">&#128276;</span><span id="kwdcBellBadge" style="display:none;position:absolute;top:-6px;right:-6px;min-width:18px;height:18px;border-radius:9px;background:#ef4444;color:#fff;font-size:10px;font-weight:800;align-items:center;justify-content:center;padding:0 4px">0</span>';
    btn.addEventListener('click', (e) => { e.stopPropagation(); if (panel.style.display === 'block') closePanel(); else openPanel(); });
    anchor.parentNode.insertBefore(btn, anchor);
    panel = document.createElement('div');
    panel.id = 'kwdcBellPanel';
    panel.style.cssText = 'display:none;position:fixed;top:64px;right:16px;z-index:61;width:360px;max-width:calc(100vw - 32px);max-height:70vh;overflow:auto;background:#fff;border:1px solid #e2e8f0;border-radius:14px;box-shadow:0 20px 40px rgba(0,0,0,.18);';
    panel.addEventListener('click', (e) => e.stopPropagation());
    document.body.appendChild(panel);
    document.addEventListener('click', closePanel);
  }
  function renderPanel(list, unread) {
    const badge = document.getElementById('kwdcBellBadge');
    if (badge) { badge.textContent = unread > 99 ? '99+' : unread; badge.style.display = unread > 0 ? 'inline-flex' : 'none'; }
    if (!panel) return;
    const rows = list.slice(0, 25).map((n) => `
      <div data-id="${n.id}" data-ev="${esc(n.event_type)}" data-rel="${esc(n.related_type || '')}" style="cursor:pointer;padding:10px 14px;border-bottom:1px solid #f1f5f9;${n.is_read ? '' : 'background:#fff7ed;'}">
        <div style="font-size:12px;font-weight:700;color:#0f172a">${n.is_read ? '' : '<span style="color:#f97316">&#9679;</span> '}${esc(n.title)}</div>
        <div style="font-size:11px;color:#475569;margin-top:2px">${esc(n.message)}</div>
        <div style="font-size:10px;color:#94a3b8;margin-top:2px">${esc(n.created_at)}</div>
      </div>`).join('');
    panel.innerHTML = `
      <div style="display:flex;justify-content:space-between;align-items:center;padding:10px 14px;border-bottom:1px solid #e2e8f0">
        <strong style="font-size:13px;color:#0f172a">Notifications</strong>
        <button type="button" id="kwdcReadAll" style="border:0;background:none;color:#ea580c;font-size:11px;font-weight:700;cursor:pointer">Mark all read</button>
      </div>${rows || '<div style="padding:24px;text-align:center;color:#94a3b8;font-size:12px">No notifications yet.</div>'}`;
    panel.querySelectorAll('[data-id]').forEach((el) => el.addEventListener('click', () => window.kwdcOpenNotif(Number(el.dataset.id), el.dataset.ev, el.dataset.rel)));
    const ra = panel.querySelector('#kwdcReadAll');
    if (ra) ra.addEventListener('click', async () => {
      const h = headers();
      if (h) { try { await fetch('/api/warehouses/notifications/read-all', { method: 'POST', headers: h }); } catch (_) {} }
      refresh(false);
    });
  }

  /* ---------------- polling ---------------- */
  const SEEN_KEY = `kwdc_notif_seen_${PAGE}`;
  async function refresh(withPopups) {
    const h = headers();
    if (!h || !PAGE) return;
    try {
      const res = await fetch(listUrl, { headers: h });
      if (!res.ok) return;
      const data = await res.json();
      const list = data.notifications || [];
      renderPanel(list, Number(data.unread_count || 0));
      if (withPopups && !IS_ADMIN) {
        const seen = Number(localStorage.getItem(SEEN_KEY) || 0);
        const fresh = list.filter((n) => !n.is_read && n.id > seen).slice(0, 2).reverse();
        fresh.forEach(showPopup);
        const maxId = list.reduce((m, n) => Math.max(m, n.id), seen);
        localStorage.setItem(SEEN_KEY, String(maxId));
      }
    } catch (_) {}
  }

  function start() {
    if (IS_ADMIN) return;   // admin page polls its own list and calls kwdcShowNotifPopup
    addBell();
    refresh(true);
    setInterval(() => refresh(true), 60000);
  }
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', start);
  else start();
})();
