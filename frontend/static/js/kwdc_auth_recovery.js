/**
 * KTM-WDC Shared Auth Recovery & Portal Sign-In Utility
 * Provides inline Obsidian & Orange modals for:
 * 1. Forgot Password / Reset Password via 6-digit Email + SMS OTP (/api/auth/forgot-password & /api/auth/reset-password)
 * 2. Portal Sign-In with built-in Forgot Password link (for Client, Incharge, Security, Equipment Owner, SuperAdmin)
 * 3. Forgot 4-Digit PIN via SMS OTP (/api/fleet/driver/forgot-pin & /api/equipment/operator/forgot-pin)
 */
(function () {
  if (window.__kwdcAuthRecoveryLoaded) return;
  window.__kwdcAuthRecoveryLoaded = true;

  const I18N_RECOVERY = {
    en: {
      signin_title: "Sign In to KTM-WDC",
      signin_sub: "Access your verified portal workspace",
      email_label: "Email Address *",
      password_label: "Password *",
      forgot_pw_link: "Forgot Password?",
      btn_signin: "Sign In",
      forgot_title: "Reset Account Password",
      forgot_sub: "Receive a 6-digit OTP via Email & SMS",
      btn_send_otp: "Send 6-Digit Reset Code",
      otp_label: "6-Digit Verification OTP *",
      new_pw_label: "New Password (min 6 chars) *",
      confirm_pw_label: "Confirm New Password *",
      btn_reset_pw: "Verify OTP & Update Password",
      back_signin: "Back to Sign In",
      pin_title: "Reset 4-Digit Security PIN",
      pin_sub: "Verify registered mobile number via SMS OTP",
      phone_label: "Registered Mobile Number *",
      btn_send_pin_otp: "Send PIN Reset OTP",
      new_pin_label: "New 4–6 Digit PIN *",
      confirm_pin_label: "Confirm New PIN *",
      btn_reset_pin: "Verify OTP & Update PIN",
      close: "Close"
    },
    ne: {
      signin_title: "KTM-WDC मा साइन इन गर्नुहोस्",
      signin_sub: "आफ्नो प्रमाणित पोर्टल कार्यक्षेत्र खोल्नुहोस्",
      email_label: "इमेल ठेगाना *",
      password_label: "पासवर्ड *",
      forgot_pw_link: "पासवर्ड बिर्सनुभयो?",
      btn_signin: "साइन इन गर्नुहोस्",
      forgot_title: "खाता पासवर्ड रिसेट गर्नुहोस्",
      forgot_sub: "इमेल र SMS मार्फत ६-अङ्कको OTP प्राप्त गर्नुहोस्",
      btn_send_otp: "६-अङ्कको रिसेट कोड पठाउनुहोस्",
      otp_label: "६-अङ्कको प्रमाणिकरण OTP *",
      new_pw_label: "नयाँ पासवर्ड (कम्तिमा ६ अक्षर) *",
      confirm_pw_label: "नयाँ पासवर्ड पुष्टि गर्नुहोस् *",
      btn_reset_pw: "OTP प्रमाणित गरी पासवर्ड बदल्नुहोस्",
      back_signin: "साइन इनमा फर्कनुहोस्",
      pin_title: "४-अङ्कको सुरक्षा पिन रिसेट गर्नुहोस्",
      pin_sub: "दर्ता गरिएको मोबाइल नम्बरमा SMS OTP पठाउनुहोस्",
      phone_label: "दर्ता गरिएको मोबाइल नम्बर *",
      btn_send_pin_otp: "पिन रिसेट OTP पठाउनुहोस्",
      new_pin_label: "नयाँ ४–६ अङ्कको पिन *",
      confirm_pin_label: "नयाँ पिन पुष्टि गर्नुहोस् *",
      btn_reset_pin: "OTP प्रमाणित गरी पिन बदल्नुहोस्",
      close: "बन्द गर्नुहोस्"
    }
  };

  function getLang() {
    const l = localStorage.getItem("kwdc_lang") || localStorage.getItem("kwdc_driver_lang") || "en";
    return l === "ne" ? "ne" : "en";
  }

  function t(key) {
    const lang = getLang();
    return (I18N_RECOVERY[lang] && I18N_RECOVERY[lang][key]) || I18N_RECOVERY.en[key] || key;
  }

  function ensureDialogs() {
    if (!document.getElementById("kwdcSharedAuthDialog")) {
      const dlg = document.createElement("dialog");
      dlg.id = "kwdcSharedAuthDialog";
      dlg.className = "rounded-xl shadow-2xl p-0 w-full max-w-md border border-[#e2e8f0] bg-white text-[#0f172a] backdrop:bg-slate-900/60";
      dlg.innerHTML = `
        <div class="kwdc-modal-header kwdc-modal-header-light p-5 border-b border-[#e2e8f0] flex items-center justify-between bg-white rounded-t-xl">
          <div class="flex items-center gap-2.5">
            <svg class="w-7 h-7 shrink-0" viewBox="0 0 40 36" fill="none" aria-hidden="true">
              <path d="M2 14L20 3L38 14V33C38 33.8 37.3 34.5 36.5 34.5H31.5V16.5C31.5 15.1 30.4 14 29 14H11C9.6 14 8.5 15.1 8.5 16.5V34.5H3.5C2.7 34.5 2 33.8 2 33V14Z" fill="#EA580C"/>
              <rect x="11" y="17.5" width="18" height="3" rx="0.8" fill="#EA580C"/>
              <rect x="11" y="22.5" width="18" height="3" rx="0.8" fill="#EA580C"/>
              <rect x="11" y="27.5" width="18" height="3" rx="0.8" fill="#EA580C"/>
              <rect x="11" y="32.2" width="18" height="2.3" rx="0.6" fill="#EA580C"/>
            </svg>
            <div>
              <h3 id="kwdcSharedAuthTitle" class="font-bold text-base text-[#0f172a]"></h3>
              <p id="kwdcSharedAuthSub" class="text-xs text-[#64748b] mt-0.5"></p>
            </div>
          </div>
          <button type="button" onclick="document.getElementById('kwdcSharedAuthDialog').close()" class="p-1.5 rounded-lg text-[#64748b] hover:text-[#0f172a] hover:bg-slate-100" aria-label="Close">✕</button>
        </div>
        <div class="p-6 text-xs space-y-4 bg-white text-[#0f172a]">
          <div id="kwdcSharedAuthAlert" class="hidden rounded-lg px-3.5 py-2.5 border text-xs"></div>

          <!-- View 1: Sign In -->
          <form id="kwdcSharedSignInForm" class="space-y-4 hidden">
            <div>
              <label id="kwdcLblEmail" class="block font-semibold text-[#334155] mb-1.5"></label>
              <input id="kwdcLoginEmail" type="email" required placeholder="user@kwdc.com.np" class="w-full px-3.5 py-2.5 rounded-lg border border-[#cbd5e1] bg-white text-[#0f172a] text-xs focus:outline-none focus:border-[#f97316]" />
            </div>
            <div>
              <div class="flex items-center justify-between mb-1.5">
                <label id="kwdcLblPw" class="block font-semibold text-[#334155]"></label>
                <button type="button" id="kwdcBtnSwitchForgot" class="text-[11px] font-bold text-[#ea580c] hover:text-[#f97316] underline"></button>
              </div>
              <input id="kwdcLoginPassword" type="password" required placeholder="••••••••" class="w-full px-3.5 py-2.5 rounded-lg border border-[#cbd5e1] bg-white text-[#0f172a] text-xs focus:outline-none focus:border-[#f97316]" />
            </div>
            <button type="submit" id="kwdcBtnSignInSubmit" class="w-full py-2.5 rounded-lg bg-[#f97316] hover:bg-[#ea580c] text-white font-bold text-xs transition shadow-sm"></button>
            <button type="button" id="kwdcBtnGoogleSignIn" class="w-full py-2.5 rounded-lg border border-[#cbd5e1] bg-white hover:bg-slate-50 text-[#0f172a] font-semibold text-xs transition flex items-center justify-center gap-2 hidden">
              <svg class="h-3.5 w-3.5" viewBox="0 0 24 24" aria-hidden="true"><path fill="#4285F4" d="M23.745 12.27c0-.7-.06-1.4-.19-2.07H12v4.51h6.6c-.29 1.52-1.14 2.82-2.4 3.68v3.05h3.88c2.27-2.09 3.665-5.17 3.665-9.17Z"/><path fill="#34A853" d="M12 24c3.24 0 5.95-1.08 7.93-2.91l-3.88-3.05c-1.08.72-2.45 1.16-4.05 1.16-3.12 0-5.77-2.11-6.72-4.96H1.29v3.14C3.26 21.3 7.31 24 12 24Z"/><path fill="#FBBC05" d="M5.28 14.24c-.24-.72-.38-1.49-.38-2.24s.14-1.52.38-2.24V6.62H1.29C.47 8.24 0 10.06 0 12s.47 3.76 1.29 5.38l3.99-3.14Z"/><path fill="#EA4335" d="M12 4.75c1.77 0 3.35.61 4.6 1.8l3.42-3.42C17.95 1.19 15.24 0 12 0 7.31 0 3.26 2.7 1.29 6.62l3.99 3.14c.95-2.85 3.6-4.96 6.72-4.96Z"/></svg>
              <span>Continue with Google</span>
            </button>
          </form>

          <!-- View 2: Forgot Password Step 1 (Send OTP) -->
          <form id="kwdcForgotStep1Form" class="space-y-4 hidden">
            <div>
              <label id="kwdcLblForgotEmail" class="block font-semibold text-[#334155] mb-1.5"></label>
              <input id="kwdcForgotEmail" type="email" required placeholder="registered@email.com" class="w-full px-3.5 py-2.5 rounded-lg border border-[#cbd5e1] bg-white text-[#0f172a] text-xs focus:outline-none focus:border-[#f97316]" />
            </div>
            <button type="submit" id="kwdcBtnSendOtp" class="w-full py-2.5 rounded-lg bg-[#f97316] hover:bg-[#ea580c] text-white font-bold text-xs transition shadow-sm"></button>
            <div class="text-center pt-1">
              <button type="button" id="kwdcBtnBackToSignIn1" class="text-[11px] font-semibold text-[#0284c7] hover:underline"></button>
            </div>
          </form>

          <!-- View 3: Forgot Password Step 2 (Verify OTP & New Password) -->
          <form id="kwdcForgotStep2Form" class="space-y-3.5 hidden">
            <div>
              <label id="kwdcLblOtp" class="block font-semibold text-[#334155] mb-1"></label>
              <input id="kwdcResetOtp" type="text" required maxlength="6" pattern="[0-9]{6}" inputmode="numeric" placeholder="6-digit OTP" class="w-full px-3.5 py-2.5 rounded-lg border border-[#cbd5e1] bg-white text-[#0f172a] font-mono text-center tracking-[0.25em] text-sm focus:outline-none focus:border-[#f97316]" />
            </div>
            <div>
              <label id="kwdcLblNewPw" class="block font-semibold text-[#334155] mb-1"></label>
              <input id="kwdcResetNewPw" type="password" required minlength="6" placeholder="••••••••" class="w-full px-3.5 py-2.5 rounded-lg border border-[#cbd5e1] bg-white text-[#0f172a] text-xs focus:outline-none focus:border-[#f97316]" />
            </div>
            <div>
              <label id="kwdcLblConfirmPw" class="block font-semibold text-[#334155] mb-1"></label>
              <input id="kwdcResetConfirmPw" type="password" required minlength="6" placeholder="••••••••" class="w-full px-3.5 py-2.5 rounded-lg border border-[#cbd5e1] bg-white text-[#0f172a] text-xs focus:outline-none focus:border-[#f97316]" />
            </div>
            <button type="submit" id="kwdcBtnResetSubmit" class="w-full py-2.5 rounded-lg bg-[#059669] hover:bg-[#047857] text-white font-bold text-xs transition shadow-sm"></button>
            <div class="flex items-center justify-between pt-1">
              <button type="button" id="kwdcBtnResendOtp" class="text-[11px] font-semibold text-[#ea580c] hover:underline">Resend OTP</button>
              <button type="button" id="kwdcBtnBackToSignIn2" class="text-[11px] font-semibold text-[#0284c7] hover:underline"></button>
            </div>
          </form>
        </div>
      `;
      document.body.appendChild(dlg);
      wireAuthDialogEvents();
    }

    if (!document.getElementById("kwdcSharedPinDialog")) {
      const pdlg = document.createElement("dialog");
      pdlg.id = "kwdcSharedPinDialog";
      pdlg.className = "rounded-xl shadow-2xl p-0 w-full max-w-sm border border-[#e2e8f0] bg-white text-[#0f172a] backdrop:bg-slate-900/60";
      pdlg.innerHTML = `
        <div class="kwdc-modal-header kwdc-modal-header-light p-5 border-b border-[#e2e8f0] flex items-center justify-between bg-white rounded-t-xl">
          <div class="flex items-center gap-2.5">
            <svg class="w-7 h-7 shrink-0" viewBox="0 0 40 36" fill="none" aria-hidden="true">
              <path d="M2.5 13.5L20 3L37.5 13.5V32.5C37.5 33.6 36.6 34.5 35.5 34.5H31.5V16.8C31.5 15.25 30.25 14 28.7 14H11.3C9.75 14 8.5 15.25 8.5 16.8V34.5H4.5C3.4 34.5 2.5 33.6 2.5 32.5V13.5Z" fill="#EA580C"/>
              <rect x="11" y="17" width="18" height="3.1" rx="0.8" fill="#EA580C"/>
              <rect x="11" y="21.8" width="18" height="3.1" rx="0.8" fill="#EA580C"/>
              <rect x="11" y="26.6" width="18" height="3.1" rx="0.8" fill="#EA580C"/>
              <rect x="11" y="31.4" width="18" height="3.1" rx="0.8" fill="#EA580C"/>
            </svg>
            <div>
              <h3 id="kwdcPinTitle" class="font-bold text-base text-[#0f172a]"></h3>
              <p id="kwdcPinSub" class="text-xs text-[#64748b] mt-0.5"></p>
            </div>
          </div>
          <button type="button" onclick="document.getElementById('kwdcSharedPinDialog').close()" class="p-1.5 rounded-lg text-[#64748b] hover:text-[#0f172a] hover:bg-slate-100" aria-label="Close">✕</button>
        </div>
        <div class="p-6 text-xs space-y-4 bg-white text-[#0f172a]">
          <div id="kwdcPinAlert" class="hidden rounded-lg px-3.5 py-2.5 border text-xs"></div>

          <form id="kwdcPinStep1Form" class="space-y-4">
            <div>
              <label id="kwdcLblPinPhone" class="block font-semibold text-[#334155] mb-1.5"></label>
              <input id="kwdcPinPhone" type="tel" required placeholder="98XXXXXXXX" class="w-full px-3.5 py-2.5 rounded-lg border border-[#cbd5e1] bg-white text-[#0f172a] font-mono text-sm focus:outline-none focus:border-[#f97316]" />
            </div>
            <button type="submit" id="kwdcBtnSendPinOtp" class="w-full py-2.5 rounded-lg bg-[#f97316] hover:bg-[#ea580c] text-white font-bold text-xs transition shadow-sm"></button>
          </form>

          <form id="kwdcPinStep2Form" class="space-y-3.5 hidden">
            <div>
              <label id="kwdcLblPinOtp" class="block font-semibold text-[#334155] mb-1"></label>
              <input id="kwdcPinOtp" type="text" required maxlength="6" pattern="[0-9]{6}" inputmode="numeric" placeholder="6-digit OTP" class="w-full px-3.5 py-2.5 rounded-lg border border-[#cbd5e1] bg-white text-[#0f172a] font-mono text-center tracking-[0.25em] text-sm focus:outline-none focus:border-[#f97316]" />
            </div>
            <div>
              <label id="kwdcLblNewPin" class="block font-semibold text-[#334155] mb-1"></label>
              <input id="kwdcNewPin" type="password" required minlength="4" maxlength="6" pattern="[0-9]{4,6}" inputmode="numeric" placeholder="••••" class="w-full px-3.5 py-2.5 rounded-lg border border-[#cbd5e1] bg-white text-[#0f172a] font-mono text-center tracking-[0.35em] text-base focus:outline-none focus:border-[#f97316]" />
            </div>
            <div>
              <label id="kwdcLblConfirmPin" class="block font-semibold text-[#334155] mb-1"></label>
              <input id="kwdcConfirmPin" type="password" required minlength="4" maxlength="6" pattern="[0-9]{4,6}" inputmode="numeric" placeholder="••••" class="w-full px-3.5 py-2.5 rounded-lg border border-[#cbd5e1] bg-white text-[#0f172a] font-mono text-center tracking-[0.35em] text-base focus:outline-none focus:border-[#f97316]" />
            </div>
            <button type="submit" id="kwdcBtnPinResetSubmit" class="w-full py-2.5 rounded-lg bg-[#059669] hover:bg-[#047857] text-white font-bold text-xs transition shadow-sm"></button>
            <div class="text-center pt-1">
              <button type="button" id="kwdcBtnPinChangePhone" class="text-[11px] font-semibold text-[#0284c7] hover:underline">Change Number / Resend</button>
            </div>
          </form>
        </div>
      `;
      document.body.appendChild(pdlg);
      wirePinDialogEvents();
    }
  }

  let _authState = { returnToSignIn: false, email: "", onSuccess: null };
  let _pinState = { mode: "driver", phone: "" };

  function showAlert(id, msg, isError) {
    const el = document.getElementById(id);
    if (!el) return;
    if (!msg) {
      el.classList.add("hidden");
      el.textContent = "";
      return;
    }
    el.textContent = msg;
    el.classList.remove("hidden");
    if (isError) {
      el.className = "rounded-lg px-3.5 py-2.5 border text-xs bg-[#fef2f2] border-[#fecaca] text-[#dc2626] font-medium";
    } else {
      el.className = "rounded-lg px-3.5 py-2.5 border text-xs bg-[#ecfdf5] border-[#a7f3d0] text-[#059669] font-medium";
    }
  }

  function applyAuthLabels() {
    document.getElementById("kwdcLblEmail").textContent = t("email_label");
    document.getElementById("kwdcLblPw").textContent = t("password_label");
    document.getElementById("kwdcBtnSwitchForgot").textContent = t("forgot_pw_link");
    document.getElementById("kwdcBtnSignInSubmit").textContent = t("btn_signin");
    document.getElementById("kwdcLblForgotEmail").textContent = t("email_label");
    document.getElementById("kwdcBtnSendOtp").textContent = t("btn_send_otp");
    document.getElementById("kwdcLblOtp").textContent = t("otp_label");
    document.getElementById("kwdcLblNewPw").textContent = t("new_pw_label");
    document.getElementById("kwdcLblConfirmPw").textContent = t("confirm_pw_label");
    document.getElementById("kwdcBtnResetSubmit").textContent = t("btn_reset_pw");
    document.getElementById("kwdcBtnBackToSignIn1").textContent = t("back_signin");
    document.getElementById("kwdcBtnBackToSignIn2").textContent = t("back_signin");
  }

  function showAuthView(view) {
    applyAuthLabels();
    const fSign = document.getElementById("kwdcSharedSignInForm");
    const f1 = document.getElementById("kwdcForgotStep1Form");
    const f2 = document.getElementById("kwdcForgotStep2Form");
    const title = document.getElementById("kwdcSharedAuthTitle");
    const sub = document.getElementById("kwdcSharedAuthSub");
    fSign.classList.add("hidden");
    f1.classList.add("hidden");
    f2.classList.add("hidden");

    if (view === "signin") {
      fSign.classList.remove("hidden");
      title.textContent = _authState.customTitle || t("signin_title");
      sub.textContent = _authState.customSub || t("signin_sub");
      const gBtn = document.getElementById("kwdcBtnGoogleSignIn");
      if (gBtn) {
        gBtn.classList.toggle("hidden", !(window.KwdcFirebaseAuth && typeof window.KwdcFirebaseAuth.signInWithGoogle === "function"));
      }
    } else if (view === "forgot1") {
      f1.classList.remove("hidden");
      title.textContent = t("forgot_title");
      sub.textContent = t("forgot_sub");
      document.getElementById("kwdcBtnBackToSignIn1").classList.toggle("hidden", !_authState.returnToSignIn);
    } else {
      f2.classList.remove("hidden");
      title.textContent = t("forgot_title");
      sub.textContent = _authState.email ? `OTP sent to ${_authState.email}` : t("forgot_sub");
      document.getElementById("kwdcBtnBackToSignIn2").classList.toggle("hidden", !_authState.returnToSignIn);
    }
  }

  function wireAuthDialogEvents() {
    document.getElementById("kwdcBtnSwitchForgot").addEventListener("click", () => {
      const emailVal = document.getElementById("kwdcLoginEmail").value.trim();
      if (emailVal) document.getElementById("kwdcForgotEmail").value = emailVal;
      showAlert("kwdcSharedAuthAlert", "");
      showAuthView("forgot1");
    });

    document.getElementById("kwdcBtnBackToSignIn1").addEventListener("click", () => {
      showAlert("kwdcSharedAuthAlert", "");
      showAuthView("signin");
    });
    document.getElementById("kwdcBtnBackToSignIn2").addEventListener("click", () => {
      showAlert("kwdcSharedAuthAlert", "");
      showAuthView("signin");
    });

    document.getElementById("kwdcBtnResendOtp").addEventListener("click", () => {
      showAlert("kwdcSharedAuthAlert", "");
      showAuthView("forgot1");
    });

    document.getElementById("kwdcSharedSignInForm").addEventListener("submit", async (e) => {
      e.preventDefault();
      showAlert("kwdcSharedAuthAlert", "");
      const btn = document.getElementById("kwdcBtnSignInSubmit");
      btn.disabled = true;
      try {
        const email = document.getElementById("kwdcLoginEmail").value.trim().toLowerCase();
        const password = document.getElementById("kwdcLoginPassword").value;
        const res = await fetch("/api/auth/login", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ email, password })
        });
        const data = await res.json();
        if (!res.ok) {
          showAlert("kwdcSharedAuthAlert", data.detail || "Invalid email or password.", true);
          return;
        }
        localStorage.setItem("kwdc_token", data.access_token);
        localStorage.setItem("kwdc_user", JSON.stringify(data));
        if (data.user_role === "superadmin") {
          localStorage.setItem("kwdc_admin_token", data.access_token);
        } else {
          localStorage.removeItem("kwdc_admin_token");
        }
        document.getElementById("kwdcSharedAuthDialog").close();
        if (typeof _authState.onSuccess === "function") {
          _authState.onSuccess(data);
        } else {
          window.location.reload();
        }
      } catch (err) {
        showAlert("kwdcSharedAuthAlert", "Connection error: " + err.message, true);
      } finally {
        btn.disabled = false;
      }
    });

    const gSignInBtn = document.getElementById("kwdcBtnGoogleSignIn");
    if (gSignInBtn) {
      gSignInBtn.addEventListener("click", async () => {
        showAlert("kwdcSharedAuthAlert", "");
        if (!window.KwdcFirebaseAuth || typeof window.KwdcFirebaseAuth.signInWithGoogle !== "function") return;
        gSignInBtn.disabled = true;
        try {
          const { idToken } = await window.KwdcFirebaseAuth.signInWithGoogle();
          window.__kwdcFirebaseIdToken = idToken;
          const res = await fetch("/api/auth/firebase-session", {
            method: "POST",
            credentials: "include",
            headers: {
              "Content-Type": "application/json",
              "X-Requested-With": "XMLHttpRequest",
              "Authorization": "Bearer " + idToken
            },
            body: JSON.stringify({})
          });
          const data = await res.json();
          if (!res.ok) {
            showAlert("kwdcSharedAuthAlert", data.detail || "Google sign-in failed.", true);
            return;
          }
          localStorage.setItem("kwdc_user", JSON.stringify(data));
          document.getElementById("kwdcSharedAuthDialog").close();
          if (typeof _authState.onSuccess === "function") {
            _authState.onSuccess(data);
          } else {
            window.location.reload();
          }
        } catch (err) {
          showAlert("kwdcSharedAuthAlert", err?.message || "Google sign-in cancelled.", true);
        } finally {
          gSignInBtn.disabled = false;
        }
      });
    }

    document.getElementById("kwdcForgotStep1Form").addEventListener("submit", async (e) => {
      e.preventDefault();
      showAlert("kwdcSharedAuthAlert", "");
      const email = document.getElementById("kwdcForgotEmail").value.trim().toLowerCase();
      if (!email) return;
      const btn = document.getElementById("kwdcBtnSendOtp");
      btn.disabled = true;
      try {
        const res = await fetch("/api/auth/forgot-password", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ email })
        });
        const data = await res.json();
        if (!res.ok) {
          showAlert("kwdcSharedAuthAlert", data.detail || "Unable to dispatch reset OTP.", true);
          return;
        }
        _authState.email = email;
        document.getElementById("kwdcResetOtp").value = "";
        document.getElementById("kwdcResetNewPw").value = "";
        document.getElementById("kwdcResetConfirmPw").value = "";
        showAuthView("forgot2");
        showAlert("kwdcSharedAuthAlert", data.message || "Reset OTP dispatched.", false);
      } catch (err) {
        showAlert("kwdcSharedAuthAlert", "Connection error: " + err.message, true);
      } finally {
        btn.disabled = false;
      }
    });

    document.getElementById("kwdcForgotStep2Form").addEventListener("submit", async (e) => {
      e.preventDefault();
      showAlert("kwdcSharedAuthAlert", "");
      const otp_code = document.getElementById("kwdcResetOtp").value.trim();
      const new_password = document.getElementById("kwdcResetNewPw").value;
      const confirm_password = document.getElementById("kwdcResetConfirmPw").value;
      if (new_password !== confirm_password) {
        showAlert("kwdcSharedAuthAlert", "Passwords do not match.", true);
        return;
      }
      const btn = document.getElementById("kwdcBtnResetSubmit");
      btn.disabled = true;
      try {
        const res = await fetch("/api/auth/reset-password", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            email: _authState.email,
            otp_code,
            new_password,
            confirm_password
          })
        });
        const data = await res.json();
        if (!res.ok) {
          showAlert("kwdcSharedAuthAlert", data.detail || "Password reset failed.", true);
          return;
        }
        document.getElementById("kwdcLoginEmail").value = _authState.email;
        document.getElementById("kwdcLoginPassword").value = "";
        if (_authState.returnToSignIn) {
          showAuthView("signin");
          showAlert("kwdcSharedAuthAlert", data.message || "Password updated! Sign in now.", false);
        } else {
          showAlert("kwdcSharedAuthAlert", data.message || "Password updated! You may now sign in.", false);
          setTimeout(() => {
            const dlg = document.getElementById("kwdcSharedAuthDialog");
            if (dlg && dlg.open) dlg.close();
          }, 1500);
        }
      } catch (err) {
        showAlert("kwdcSharedAuthAlert", "Connection error: " + err.message, true);
      } finally {
        btn.disabled = false;
      }
    });
  }

  function wirePinDialogEvents() {
    document.getElementById("kwdcBtnPinChangePhone").addEventListener("click", () => {
      showAlert("kwdcPinAlert", "");
      document.getElementById("kwdcPinStep2Form").classList.add("hidden");
      document.getElementById("kwdcPinStep1Form").classList.remove("hidden");
    });

    document.getElementById("kwdcPinStep1Form").addEventListener("submit", async (e) => {
      e.preventDefault();
      showAlert("kwdcPinAlert", "");
      const phone = document.getElementById("kwdcPinPhone").value.trim();
      if (!phone) return;
      const endpoint = _pinState.mode === "equipment_operator"
        ? "/api/equipment/operator/forgot-pin"
        : "/api/fleet/driver/forgot-pin";
      const btn = document.getElementById("kwdcBtnSendPinOtp");
      btn.disabled = true;
      try {
        const res = await fetch(endpoint, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ phone_number: phone })
        });
        const data = await res.json();
        if (!res.ok) {
          showAlert("kwdcPinAlert", data.detail || "Phone number not found.", true);
          return;
        }
        _pinState.phone = data.phone_number || phone;
        document.getElementById("kwdcPinStep1Form").classList.add("hidden");
        document.getElementById("kwdcPinStep2Form").classList.remove("hidden");
        showAlert("kwdcPinAlert", data.message || "OTP sent to registered mobile number.", false);
      } catch (err) {
        showAlert("kwdcPinAlert", "Connection error: " + err.message, true);
      } finally {
        btn.disabled = false;
      }
    });

    document.getElementById("kwdcPinStep2Form").addEventListener("submit", async (e) => {
      e.preventDefault();
      showAlert("kwdcPinAlert", "");
      const otp_code = document.getElementById("kwdcPinOtp").value.trim();
      const new_pin = document.getElementById("kwdcNewPin").value.trim();
      const confirm_pin = document.getElementById("kwdcConfirmPin").value.trim();
      if (new_pin !== confirm_pin) {
        showAlert("kwdcPinAlert", "PINs do not match.", true);
        return;
      }
      const endpoint = _pinState.mode === "equipment_operator"
        ? "/api/equipment/operator/reset-pin-otp"
        : "/api/fleet/driver/reset-pin-otp";
      const btn = document.getElementById("kwdcBtnPinResetSubmit");
      btn.disabled = true;
      try {
        const res = await fetch(endpoint, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            phone_number: _pinState.phone,
            otp_code,
            new_pin,
            confirm_pin
          })
        });
        const data = await res.json();
        if (!res.ok) {
          showAlert("kwdcPinAlert", data.detail || "PIN reset failed.", true);
          return;
        }
        showAlert("kwdcPinAlert", data.message || "Security PIN updated!", false);
        setTimeout(() => {
          const dlg = document.getElementById("kwdcSharedPinDialog");
          if (dlg && dlg.open) dlg.close();
        }, 1400);
      } catch (err) {
        showAlert("kwdcPinAlert", "Connection error: " + err.message, true);
      } finally {
        btn.disabled = false;
      }
    });
  }

  window.hasKwdcLocalAuth = function () {
    return !!(
      localStorage.getItem("kwdc_token") ||
      sessionStorage.getItem("kwdc_token") ||
      localStorage.getItem("kwdc_admin_token") ||
      localStorage.getItem("kwdc_user")
    );
  };

  const KWDC_ROLE_HOME = {
    superadmin: "/admin",
    property_owner: "/owner",
    commercial_client: "/marketplace",
    fleet_partner: "/fleet",
    warehouse_incharge: "/incharge",
    equipment_owner: "/equipment",
    security_agency: "/security",
  };

  function isUsableToken(t) {
    return !!t && t !== "null" && t !== "undefined";
  }

  async function fetchKwdcMe(token) {
    const headers = { "X-Requested-With": "XMLHttpRequest" };
    if (token) headers["Authorization"] = "Bearer " + token;
    const res = await fetch("/api/auth/me", { method: "GET", credentials: "include", headers });
    if (!res.ok) return null;
    const me = await res.json();
    if (!me.user_role && me.role) me.user_role = me.role;
    if (me.user_id === undefined && me.id !== undefined) me.user_id = me.id;
    if (!me.user_name && me.full_name) me.user_name = me.full_name;
    if (!me.user_email && me.email) me.user_email = me.email;
    return me;
  }

  // Verifies the stored session against /api/auth/me.
  // Tries the most recent login token first (kwdc_token), then older ones, then the
  // HttpOnly cookie, so a stale/expired token left over from an earlier login can never
  // shadow a fresh login and bounce the user back to /login.
  window.ensureKwdcSession = async function (options = {}) {
    const redirectOnFail = options.redirectOnFail !== false;
    const requiredRole = options.requiredRole || null;

    const candidates = [];
    [
      localStorage.getItem("kwdc_token"),
      sessionStorage.getItem("kwdc_token"),
      localStorage.getItem("kwdc_admin_token"),
    ].forEach((t) => {
      if (isUsableToken(t) && !candidates.includes(t)) candidates.push(t);
    });
    candidates.push(null); // cookie-only attempt

    let me = null;
    let fallbackMe = null;
    let validToken = null;
    let fallbackToken = null;
    try {
      for (const tok of candidates) {
        const res = await fetchKwdcMe(tok);
        if (!res) continue;
        if (!requiredRole || res.user_role === requiredRole) {
          me = res;
          validToken = tok;
          break;
        }
        if (!fallbackMe) {
          fallbackMe = res;
          fallbackToken = tok;
        }
      }
    } catch (_) {
      // network error
    }

    const chosen = me || fallbackMe;
    const chosenToken = me ? validToken : fallbackToken;
    if (chosen) {
      // Normalise storage so every later API call uses the verified token.
      if (chosenToken) {
        localStorage.setItem("kwdc_token", chosenToken);
        sessionStorage.removeItem("kwdc_token");
      }
      if (chosen.user_role === "superadmin" && chosenToken) {
        localStorage.setItem("kwdc_admin_token", chosenToken);
      } else {
        localStorage.removeItem("kwdc_admin_token");
      }
      localStorage.setItem("kwdc_user", JSON.stringify(Object.assign({}, chosen, { access_token: chosenToken || undefined })));
    } else {
      localStorage.removeItem("kwdc_token");
      localStorage.removeItem("kwdc_admin_token");
      sessionStorage.removeItem("kwdc_token");
    }

    if (me) return me;
    if (fallbackMe) {
      // Signed in, but this portal is for another role: go to the user's own portal.
      if (redirectOnFail) window.location.replace(KWDC_ROLE_HOME[fallbackMe.user_role] || "/");
      return null;
    }
    if (redirectOnFail) {
      window.location.replace("/login");
    }
    return null;
  };

  window.openKwdcForgotPasswordModal = function (prefillEmail, returnToSignIn = false) {
    ensureDialogs();
    _authState = {
      returnToSignIn: !!returnToSignIn,
      email: (prefillEmail || "").trim().toLowerCase(),
      customTitle: null,
      customSub: null,
      onSuccess: null
    };
    const inp = document.getElementById("kwdcForgotEmail");
    if (inp) inp.value = _authState.email;
    showAlert("kwdcSharedAuthAlert", "");
    showAuthView("forgot1");
    document.getElementById("kwdcSharedAuthDialog").showModal();
  };

  window.openKwdcPortalSignInModal = function (options = {}) {
    ensureDialogs();
    _authState = {
      returnToSignIn: true,
      email: (options.email || "").trim().toLowerCase(),
      customTitle: options.title || null,
      customSub: options.subtitle || null,
      onSuccess: options.onSuccess || null
    };
    const inp = document.getElementById("kwdcLoginEmail");
    if (inp) inp.value = _authState.email;
    document.getElementById("kwdcLoginPassword").value = "";
    showAlert("kwdcSharedAuthAlert", "");
    showAuthView("signin");
    document.getElementById("kwdcSharedAuthDialog").showModal();
  };

  window.openKwdcForgotPinModal = function (mode = "driver", prefillPhone = "") {
    ensureDialogs();
    _pinState = { mode: mode === "equipment_operator" ? "equipment_operator" : "driver", phone: prefillPhone || "" };
    document.getElementById("kwdcPinTitle").textContent = t("pin_title");
    document.getElementById("kwdcPinSub").textContent = t("pin_sub");
    document.getElementById("kwdcLblPinPhone").textContent = t("phone_label");
    document.getElementById("kwdcBtnSendPinOtp").textContent = t("btn_send_pin_otp");
    document.getElementById("kwdcLblPinOtp").textContent = t("otp_label");
    document.getElementById("kwdcLblNewPin").textContent = t("new_pin_label");
    document.getElementById("kwdcLblConfirmPin").textContent = t("confirm_pin_label");
    document.getElementById("kwdcBtnPinResetSubmit").textContent = t("btn_reset_pin");

    document.getElementById("kwdcPinPhone").value = prefillPhone || "";
    document.getElementById("kwdcPinOtp").value = "";
    document.getElementById("kwdcNewPin").value = "";
    document.getElementById("kwdcConfirmPin").value = "";
    showAlert("kwdcPinAlert", "");
    document.getElementById("kwdcPinStep1Form").classList.remove("hidden");
    document.getElementById("kwdcPinStep2Form").classList.add("hidden");
    document.getElementById("kwdcSharedPinDialog").showModal();
  };
})();
