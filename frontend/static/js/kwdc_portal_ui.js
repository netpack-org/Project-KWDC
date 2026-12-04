/**
 * KTM-WDC Shared Portal UI Utility
 * 1. Global Cmd/Ctrl+K Search Command Bar across tabs, KPI cards, and loaded table/grid records
 * 2. Top-Right User Profile Avatar Dropdown (Profile info, Reset Password, Sign Out)
 */
(function () {
  if (window.__kwdcPortalUiLoaded) return;
  window.__kwdcPortalUiLoaded = true;

  function escHtml(v) {
    return String(v ?? '')
      .replace(/&/g, '&amp;')
      .replace(/</g, '&lt;')
      .replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;');
  }

  function getStoredUser() {
    try {
      return JSON.parse(localStorage.getItem('kwdc_user') || 'null');
    } catch (_) {
      return null;
    }
  }

  function formatRoleLabel(role) {
    const map = {
      superadmin: 'SuperAdmin',
      property_owner: 'Property Owner',
      commercial_client: 'Client',
      fleet_partner: 'Fleet Partner',
      warehouse_incharge: 'Incharge',
      equipment_owner: 'Equipment Owner',
      security_agency: 'Security Partner',
    };
    return map[String(role || '').toLowerCase()] || 'Portal User';
  }

  function computeInitials(name, fallback) {
    const clean = String(name || '').trim();
    if (!clean) return fallback || 'KW';
    const parts = clean.split(/\s+/).filter(Boolean);
    if (parts.length >= 2) {
      return (parts[0][0] + parts[parts.length - 1][0]).toUpperCase();
    }
    return clean.slice(0, 2).toUpperCase();
  }

  function syncProfileBadge() {
    const user = getStoredUser();
    const nameEl = document.getElementById('kwdcTopUserName');
    const roleEl = document.getElementById('kwdcTopUserRole');
    const avatarEl = document.getElementById('kwdcTopUserAvatar');
    const dropNameEl = document.getElementById('kwdcDropUserName');
    const dropEmailEl = document.getElementById('kwdcDropUserEmail');
    const resetBtnEl = document.getElementById('kwdcDropResetPwLabel');

    if (user && (user.user_name || user.full_name || user.user_email || user.email)) {
      const fullName = user.user_name || user.full_name || user.user_email || user.email;
      const email = user.user_email || user.email || '';
      const role = formatRoleLabel(user.user_role || user.role);
      const fallbackInit = avatarEl ? avatarEl.getAttribute('data-default-initials') || 'KW' : 'KW';
      if (nameEl) nameEl.textContent = fullName;
      if (roleEl) roleEl.textContent = role;
      if (avatarEl) avatarEl.textContent = computeInitials(fullName, fallbackInit);
      if (dropNameEl) dropNameEl.textContent = fullName;
      if (dropEmailEl) dropEmailEl.textContent = email || role;
      if (resetBtnEl) resetBtnEl.textContent = 'Reset Password';
    } else if (resetBtnEl) {
      resetBtnEl.textContent = 'Sign In / Reset PW';
    }
  }

  window.toggleKwdcProfileMenu = function (forceState) {
    const menu = document.getElementById('kwdcProfileDropdown');
    const btn = document.getElementById('kwdcProfileBtn');
    if (!menu) return;
    const isHidden = menu.classList.contains('hidden');
    const open = typeof forceState === 'boolean' ? forceState : isHidden;
    menu.classList.toggle('hidden', !open);
    if (btn) btn.setAttribute('aria-expanded', open ? 'true' : 'false');
    if (open) syncProfileBadge();
  };

  window.triggerKwdcProfilePasswordAction = function () {
    window.toggleKwdcProfileMenu(false);
    const user = getStoredUser();
    const hasAuth = typeof window.hasKwdcLocalAuth === 'function' ? window.hasKwdcLocalAuth() : Boolean(user);
    if (!hasAuth) {
      if (typeof window.openOwnerAuthModal === 'function') {
        window.openOwnerAuthModal();
        return;
      }
      if (typeof window.openFleetAuthModal === 'function') {
        window.openFleetAuthModal('signin');
        return;
      }
      if (typeof window.openKwdcPortalSignInModal === 'function') {
        window.openKwdcPortalSignInModal({ title: 'Sign In to KTM-WDC' });
      }
      return;
    }
    const email = (user && (user.user_email || user.email)) || '';
    if (typeof window.openKwdcForgotPasswordModal === 'function') {
      window.openKwdcForgotPasswordModal(email, false);
    }
  };

  // Global Cmd+K Search Indexer across active tabs and rendered DOM records
  function collectSearchResults(query) {
    const q = String(query || '').trim().toLowerCase();
    const results = [];
    const seen = new Set();

    // 1. Navigation tabs
    document.querySelectorAll('aside nav button[id^="nav-"], header button[id^="btnEq"]').forEach((btn) => {
      const text = (btn.innerText || btn.textContent || '').replace(/\s+/g, ' ').trim();
      if (!text) return;
      if (!q || text.toLowerCase().includes(q)) {
        const key = 'nav:' + btn.id;
        if (seen.has(key)) return;
        seen.add(key);
        const tabId = btn.id.replace(/^nav-/, '');
        results.push({
          kind: 'Section',
          title: text.replace(/\d+$/, '').trim() || text,
          meta: 'Jump to view',
          action: () => {
            if (btn.id === 'btnEqOwnerView' && typeof window.switchEqPortalView === 'function') {
              window.switchEqPortalView('owner');
            } else if (btn.id === 'btnEqOperatorView' && typeof window.switchEqPortalView === 'function') {
              window.switchEqPortalView('operator');
            } else if (typeof window.switchTab === 'function') {
              window.switchTab(tabId);
            } else {
              btn.click();
            }
          },
        });
      }
    });

    if (q.length >= 2) {
      // 2. Table rows inside main
      document.querySelectorAll('main table tbody tr').forEach((row) => {
        const text = (row.innerText || row.textContent || '').replace(/\s+/g, ' ').trim();
        if (!text || text.toLowerCase().startsWith('loading') || text.toLowerCase().startsWith('no ')) return;
        if (!text.toLowerCase().includes(q)) return;
        const viewSection = row.closest('section[id^="view-"]');
        const tabId = viewSection ? viewSection.id.replace(/^view-/, '') : null;
        const firstCell = row.querySelector('td');
        const label = ((firstCell && firstCell.innerText) || text).replace(/\s+/g, ' ').trim().slice(0, 68);
        const key = 'row:' + label + ':' + (tabId || 'main');
        if (seen.has(key)) return;
        seen.add(key);
        results.push({
          kind: tabId ? tabId.replace(/-/g, ' ') : 'Record',
          title: label,
          meta: text.slice(0, 80),
          action: () => {
            if (tabId && typeof window.switchTab === 'function') {
              window.switchTab(tabId);
            }
            setTimeout(() => {
              row.scrollIntoView({ behavior: 'smooth', block: 'center' });
              row.classList.add('kwdc-search-highlight');
              setTimeout(() => row.classList.remove('kwdc-search-highlight'), 2200);
            }, 60);
          },
        });
      });

      // 3. Cards inside main grids
      document
        .querySelectorAll(
          'main [id$="Grid"] > div, main [data-searchable], #pendingQueueBody tr'
        )
        .forEach((card) => {
          const text = (card.innerText || card.textContent || '').replace(/\s+/g, ' ').trim();
          if (!text || text.toLowerCase().includes('loading')) return;
          if (!text.toLowerCase().includes(q)) return;
          const viewSection = card.closest('section[id^="view-"]');
          const tabId = viewSection ? viewSection.id.replace(/^view-/, '') : null;
          const heading = card.querySelector('h3, h4, strong, td');
          const label = ((heading && heading.innerText) || text).replace(/\s+/g, ' ').trim().slice(0, 68);
          const key = 'card:' + label;
          if (seen.has(key)) return;
          seen.add(key);
          results.push({
            kind: tabId ? tabId.replace(/-/g, ' ') : 'Item',
            title: label,
            meta: text.slice(0, 80),
            action: () => {
              if (tabId && typeof window.switchTab === 'function') {
                window.switchTab(tabId);
              }
              setTimeout(() => {
                card.scrollIntoView({ behavior: 'smooth', block: 'center' });
                card.classList.add('kwdc-search-highlight');
                setTimeout(() => card.classList.remove('kwdc-search-highlight'), 2200);
              }, 60);
            },
          });
        });
    }

    return results.slice(0, 9);
  }

  let _activeSearchResults = [];

  function renderSearchDropdown(query) {
    const box = document.getElementById('kwdcGlobalSearchResults');
    if (!box) return;
    _activeSearchResults = collectSearchResults(query);
    if (!query.trim() && _activeSearchResults.length === 0) {
      box.classList.add('hidden');
      return;
    }

    if (_activeSearchResults.length === 0) {
      box.innerHTML = `<div class="px-3.5 py-3 text-xs text-slate-500">No matching tabs or loaded records for "<span class="font-semibold text-slate-800">${escHtml(query)}</span>".</div>`;
      box.classList.remove('hidden');
      return;
    }

    box.innerHTML =
      `<div class="px-3 py-1.5 border-b border-slate-100 text-[10px] font-mono uppercase tracking-wider text-slate-400 flex items-center justify-between"><span>Quick Jump</span><span>Enter to open</span></div>` +
      _activeSearchResults
        .map(
          (item, idx) => `
          <button type="button" data-kwdc-search-idx="${idx}" class="w-full text-left px-3.5 py-2 hover:bg-orange-50/70 flex items-center justify-between gap-3 border-b border-slate-50 last:border-b-0 transition">
            <div class="min-w-0">
              <p class="text-xs font-semibold text-slate-900 truncate">${escHtml(item.title)}</p>
              <p class="text-[11px] text-slate-500 truncate">${escHtml(item.meta)}</p>
            </div>
            <span class="shrink-0 text-[10px] font-mono uppercase px-2 py-0.5 rounded bg-slate-100 text-slate-600">${escHtml(item.kind)}</span>
          </button>`
        )
        .join('');
    box.classList.remove('hidden');

    box.querySelectorAll('button[data-kwdc-search-idx]').forEach((el) => {
      el.addEventListener('click', () => {
        const i = Number(el.getAttribute('data-kwdc-search-idx'));
        const item = _activeSearchResults[i];
        box.classList.add('hidden');
        if (item && typeof item.action === 'function') item.action();
      });
    });
  }

  function wireGlobalSearch() {
    const input = document.getElementById('kwdcGlobalSearchInput');
    const box = document.getElementById('kwdcGlobalSearchResults');
    if (!input || !box) return;

    input.addEventListener('focus', () => renderSearchDropdown(input.value));
    input.addEventListener('input', () => renderSearchDropdown(input.value));
    input.addEventListener('keydown', (e) => {
      if (e.key === 'Escape') {
        box.classList.add('hidden');
        input.blur();
      } else if (e.key === 'Enter' && _activeSearchResults.length > 0) {
        e.preventDefault();
        box.classList.add('hidden');
        _activeSearchResults[0].action();
      }
    });

    document.addEventListener('keydown', (e) => {
      if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === 'k') {
        const activeTag = (document.activeElement && document.activeElement.tagName) || '';
        if (activeTag === 'TEXTAREA') return;
        e.preventDefault();
        input.focus();
        input.select();
        renderSearchDropdown(input.value);
      }
    });
  }

  document.addEventListener('click', (e) => {
    const profileWrap = document.getElementById('kwdcProfileMenuWrap');
    if (profileWrap && !profileWrap.contains(e.target)) {
      window.toggleKwdcProfileMenu(false);
    }
    const searchWrap = document.getElementById('kwdcGlobalSearchWrap');
    const searchBox = document.getElementById('kwdcGlobalSearchResults');
    if (searchWrap && searchBox && !searchWrap.contains(e.target)) {
      searchBox.classList.add('hidden');
    }
  });

  document.addEventListener('DOMContentLoaded', () => {
    syncProfileBadge();
    setTimeout(syncProfileBadge, 500);
    setTimeout(syncProfileBadge, 1800);
    wireGlobalSearch();
    if (window.lucide) {
      try {
        window.lucide.createIcons();
      } catch (_) {}
    }
  });

  window.syncKwdcPortalProfile = syncProfileBadge;
})();
