import React, { useCallback, useEffect, useRef, useState } from 'react';
import { ActivityIndicator, Alert, BackHandler, Image, Modal, Pressable, RefreshControl, StyleSheet, View } from 'react-native';
import { Text, TextInput } from './text';
import { absoluteUrl, lastAnswer, watchReads } from '../api/client';
import { useApp, useShowing } from '../context';
import { Skeleton } from './skeleton';
import { EMOJI_ICON, Icon } from './icons';
import { KeyScroll, KeyboardRoom, useKeyboardOpen } from './keyboard';
import NE, { NE_PATTERNS, NE_STATUS } from '../i18n_phrases_ne';

// Language for the fixed words on screens. App.js calls setKitLang() on every render.
let LANG = 'en';
export function setKitLang(l) { LANG = l === 'ne' ? 'ne' : 'en'; }
/** Nepali for a whole fixed English phrase when the app is in Nepali; anything else is returned as it is. */
export function tr(x) {
  if (LANG !== 'ne') return x;
  if (typeof x === 'string') return NE[x] || NE[x.trim()] || trPattern(x);
  if (Array.isArray(x)) return x.map((y) => (typeof y === 'string' ? (NE[y] || y) : y));
  return x;
}

function trPattern(x) {
  for (const [re, ne] of NE_PATTERNS) if (re.test(x)) return x.replace(re, ne);
  return x;
}

// Pop-up messages: titles, messages and button words use the same Nepali list.
const nativeAlert = Alert.alert;
Alert.alert = (title, message, buttons, options) => nativeAlert(
  tr(title), tr(message),
  Array.isArray(buttons) ? buttons.map((b) => (b && typeof b.text === 'string' ? { ...b, text: tr(b.text) } : b)) : buttons,
  options,
);

// Brand colours (same in light and dark): navy header, amber accent.
const BRAND = { navy: '#0f172a', navy2: '#1e293b', amber: '#f59e0b' };

const LIGHT = {
  ...BRAND,
  amberDark: '#b45309',
  bg: '#fbfcfe',
  soft: '#edf2f9',
  icon: '#3b4a63',
  card: '#ffffff',
  border: '#e3e9f1',
  text: '#0f172a',
  muted: '#5b6780',
  green: '#047857',
  greenBg: '#ecfdf5',
  red: '#b91c1c',
  redBg: '#fef2f2',
  blue: '#0369a1',
  blueBg: '#f0f9ff',
  amberBg: '#fffbeb',
  primary: '#0f172a',
  primaryFg: '#ffffff',
  lightBtn: '#ffffff',
  inputBg: '#ffffff',
  inputBorder: '#d6deea',
  placeholder: '#94a3b8',
  overlay: 'rgba(15,23,42,0.6)',
};

const DARK = {
  ...BRAND,
  amberDark: '#fbbf24',
  bg: '#0f172a',
  soft: '#1b2740',
  icon: '#cbd5e1',
  card: '#1e293b',
  border: '#334155',
  text: '#f1f5f9',
  muted: '#94a3b8',
  green: '#34d399',
  greenBg: '#064e3b',
  red: '#f87171',
  redBg: '#450a0a',
  blue: '#38bdf8',
  blueBg: '#0c4a6e',
  amberBg: '#422006',
  primary: '#f59e0b',
  primaryFg: '#0f172a',
  lightBtn: '#1e293b',
  inputBg: '#0b1222',
  inputBorder: '#475569',
  placeholder: '#64748b',
  overlay: 'rgba(0,0,0,0.7)',
};

/** Current colours. Screens read C.x while rendering, so it follows the phone's light/dark mode. */
export const C = { ...LIGHT };
let schemeVersion = 0;
let darkNow = false;

/** Switches the palette (called by App.js before each render). */
export function applyScheme(dark) {
  if (dark === darkNow) return;
  darkNow = dark;
  Object.assign(C, dark ? DARK : LIGHT);
  schemeVersion += 1;
}

export function isDark() { return darkNow; }

/** Styles that are rebuilt when the colour scheme changes: const s = themed(() => StyleSheet.create({...})) */
export function themed(factory) {
  let cache = null;
  let ver = -1;
  return new Proxy({}, {
    get(_t, key) {
      if (ver !== schemeVersion || !cache) { cache = factory(); ver = schemeVersion; }
      return cache[key];
    },
  });
}

export function money(n) {
  const v = Number(n || 0);
  return `Rs. ${v.toLocaleString('en-IN', { maximumFractionDigits: 2 })}`;
}

export function shortDate(s) {
  if (!s) return '-';
  return String(s).replace('T', ' ').slice(0, 16);
}

/** Loads data with pull-to-refresh support. */
export function useLoad(fn, deps = []) {
  const [data, setData] = useState(null);
  const [error, setError] = useState(null);
  const [loading, setLoading] = useState(true);
  const alive = useRef(true);
  const inFlight = useRef(null);
  const hasData = useRef(false);
  // Speed: the spinner shows only on the first load. Later reloads keep the screen as it is and swap the
  // data in quietly; two reloads at once share one request.
  // Speed: a page opened before shows its last answer at once. A page lying under another one does not load;
  // it refreshes when it comes back into view.
  const showing = useShowing();
  const shown = useRef(showing);
  shown.current = showing;
  const reload = useCallback(() => {
    if (!shown.current) return Promise.resolve();
    if (inFlight.current) return inFlight.current;
    if (!hasData.current) setLoading(true);
    const job = (async () => {
      try {
        const { job: answer, keys } = watchReads(fn);
        const last = !hasData.current && keys.length === 1 ? lastAnswer(keys[0]) : undefined;
        if (last !== undefined && alive.current) { setData(last); setLoading(false); hasData.current = true; }
        const d = await answer;
        if (alive.current) { setData(d); setError(null); hasData.current = true; }
      } catch (e) {
        if (alive.current) setError(e.message || String(e));
      } finally {
        inFlight.current = null;
        if (alive.current) setLoading(false);
      }
    })();
    inFlight.current = job;
    return job;
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, deps);
  useEffect(() => {
    alive.current = true;
    reload();
    return () => { alive.current = false; };
  }, [reload]);
  const first = useRef(true);
  useEffect(() => {
    if (first.current) { first.current = false; return; }
    if (showing) reload();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [showing]);
  return { data, error, loading, reload, setData };
}

/** Reads a page again by itself, so numbers and progress stay current. Quiet: no spinner, and nothing while another page lies on top. */
export function useLive(reload, seconds = 20) {
  const now = useRef(reload);
  now.current = reload;
  useEffect(() => {
    const id = setInterval(() => now.current(), seconds * 1000);
    return () => clearInterval(id);
  }, [seconds]);
}

/** Runs an action with a spinner flag and shows the server's message or error. */
export function useAction() {
  const [busy, setBusy] = useState(false);
  const running = useRef(false);
  const run = useCallback(async (fn, { success, silent } = {}) => {
    if (running.current) return null; // one action at a time: a double tap does not send twice
    running.current = true;
    setBusy(true);
    try {
      const res = await fn();
      if (!silent) {
        const msg = success || (res && res.message);
        if (msg) Alert.alert('Done', String(msg));
      }
      return res;
    } catch (e) {
      Alert.alert('Could not complete', e.message || String(e));
      return null;
    } finally {
      running.current = false;
      setBusy(false);
    }
  }, []);
  return { busy, run };
}

export function Screen({ children, onRefresh, refreshing = false, scroll = true, style }) {
  // The pull-down spinner shows while the pull's own reload runs (not on every quiet reload).
  const [pulling, setPulling] = useState(false);
  const pull = useCallback(async () => {
    setPulling(true);
    try { await onRefresh(); } catch (e) { /* the screen shows its own error */ } finally { setPulling(false); }
  }, [onRefresh]);
  if (!scroll) return <View style={[s.screen, style]}>{children}</View>;
  return (
    <KeyScroll
      style={s.screenScroll}
      contentContainerStyle={[s.screen, style]}
      refreshControl={onRefresh ? <RefreshControl refreshing={pulling} onRefresh={pull} /> : undefined}
    >
      {children}
    </KeyScroll>
  );
}

/** Blocks a second tap that comes within `ms` of the first (stops double-opening screens). */
export function useTapLock(ms = 700) {
  const last = useRef(0);
  return useCallback((fn) => (...args) => {
    const now = Date.now();
    if (now - last.current < ms) return undefined;
    last.current = now;
    return fn && fn(...args);
  }, [ms]);
}

export function Card({ children, style, onPress }) {
  const lock = useTapLock();
  if (onPress) {
    return (
      <Pressable onPress={lock(onPress)} style={({ pressed }) => [s.card, style, pressed && { opacity: 0.9, transform: [{ scale: 0.99 }] }]}>
        {children}
      </Pressable>
    );
  }
  return <View style={[s.card, style]}>{children}</View>;
}

export function H1({ children, style }) { return <Text style={[s.h1, style]}>{tr(children)}</Text>; }
export function H2({ children, style }) { return <Text style={[s.h2, style]}>{tr(children)}</Text>; }
export function P({ children, style, numberOfLines }) { return <Text style={[s.p, style]} numberOfLines={numberOfLines}>{tr(children)}</Text>; }
export function Muted({ children, style, numberOfLines }) { return <Text style={[s.muted, style]} numberOfLines={numberOfLines}>{tr(children)}</Text>; }

export function Row({ label, value, strong }) {
  return (
    <View style={s.row}>
      <Text style={s.rowLabel}>{tr(label)}</Text>
      <Text style={[s.rowValue, strong && { fontWeight: '800' }]}>{value === undefined || value === null || value === '' ? '-' : tr(String(value))}</Text>
    </View>
  );
}

/** "📞 Client" -> ['phone', 'Client']: buttons draw a line icon instead of the picture letter. */
function splitIcon(x) {
  if (typeof x !== 'string') return [null, x];
  const key = Object.keys(EMOJI_ICON).find((e) => x.startsWith(e));
  return key ? [EMOJI_ICON[key], x.slice(key.length).replace(/^\uFE0F/, '').trim()] : [null, x];
}

/** repeat: for + and -, where quick taps must all count. */
export function Button({ title, onPress, kind = 'primary', loading, disabled, style, small, repeat }) {
  const palette = {
    primary: { bg: C.primary, fg: C.primaryFg },
    amber: { bg: C.amber, fg: C.navy },
    green: { bg: darkNow ? '#059669' : C.green, fg: '#fff' },
    danger: { bg: '#dc2626', fg: '#fff' },
    light: { bg: C.lightBtn, fg: C.text, line: C.inputBorder },
    ghost: { bg: 'transparent', fg: C.blue },
  }[kind] || { bg: C.primary, fg: C.primaryFg };
  // Tap lock: one tap = one action. A second tap within 0.7 s is ignored, and while the action the button
  // started is still running (it returned a promise) the button shows a spinner and ignores taps.
  const [busy, setBusy] = useState(false);
  const last = useRef(0);
  const mounted = useRef(true);
  useEffect(() => () => { mounted.current = false; }, []);
  const off = disabled || loading || busy;
  const [icon, words] = splitIcon(tr(title));
  const press = () => {
    const now = Date.now();
    if (off || !onPress || (!repeat && now - last.current < 700)) return;
    last.current = now;
    const r = onPress();
    if (r && typeof r.then === 'function') {
      setBusy(true);
      r.catch(() => {}).finally(() => { if (mounted.current) setBusy(false); });
    }
  };
  return (
    <Pressable
      onPress={press}
      hitSlop={6}
      android_ripple={{ color: 'rgba(255,255,255,0.25)' }}
      style={({ pressed }) => [
        s.btn, small && s.btnSmall,
        palette.line && { borderWidth: 1, borderColor: palette.line },
        { backgroundColor: palette.bg, opacity: off ? 0.55 : pressed ? 0.8 : 1, transform: [{ scale: pressed && !off ? 0.97 : 1 }] }, style,
      ]}
    >
      {loading || busy ? <ActivityIndicator color={palette.fg} /> : (
        <View style={{ flexDirection: 'row', alignItems: 'center', gap: 8 }}>
          {icon ? <Icon name={icon} size={small ? 18 : 21} color={palette.fg} /> : null}
          <Text style={[s.btnText, small && { fontSize: 14 }, { color: palette.fg }]}>{words}</Text>
        </View>
      )}
    </Pressable>
  );
}

export function Field({ label, hint, style, ...props }) {
  const [show, setShow] = useState(false);
  const secret = !!props.secureTextEntry;       // every password and PIN gets the "show" eye
  return (
    <View style={[{ marginBottom: 12 }, style]}>
      {label ? <Text style={s.label}>{tr(label)}</Text> : null}
      <View>
        <TextInput placeholderTextColor={C.placeholder} style={[s.input, props.multiline && { minHeight: 80, textAlignVertical: 'top' }, secret && { paddingRight: 52 }]}
          {...props} secureTextEntry={secret && !show} placeholder={tr(props.placeholder)} />
        {secret ? (
          <Pressable onPress={() => setShow(!show)} accessibilityRole="button" accessibilityLabel={show ? 'Hide' : 'Show'}
            style={{ position: 'absolute', right: 0, top: 0, bottom: 0, width: 50, alignItems: 'center', justifyContent: 'center' }}>
            <Icon name={show ? 'eyeOff' : 'eye'} size={22} color={C.muted} />
          </Pressable>
        ) : null}
      </View>
      {hint ? <Text style={s.hint}>{tr(hint)}</Text> : null}
    </View>
  );
}

/** Pick one option. With a label: chips in a form. Without: a switch bar (used to change what a page shows). */
export function Choice({ label, options, value, onChange }) {
  const opts = options.map((o) => (typeof o === 'string' ? { value: o, label: o } : o));
  return (
    <View style={{ marginBottom: 12 }}>
      {label ? <Text style={s.label}>{tr(label)}</Text> : null}
      <View style={label ? s.chips : s.bar}>
        {opts.map((o) => (
          <Pressable key={String(o.value)} onPress={() => onChange(o.value)} style={[s.chip, !label && s.barItem, value === o.value && s.chipOn]}>
            <Text style={[s.chipText, value === o.value && s.chipTextOn]}>{tr(o.label)}</Text>
          </Pressable>
        ))}
      </View>
    </View>
  );
}

/** Pick several options from chips. value: array */
export function MultiChoice({ label, options, value = [], onChange }) {
  const opts = options.map((o) => (typeof o === 'string' ? { value: o, label: o } : o));
  const toggle = (v) => onChange(value.includes(v) ? value.filter((x) => x !== v) : [...value, v]);
  return (
    <View style={{ marginBottom: 12 }}>
      {label ? <Text style={s.label}>{tr(label)}</Text> : null}
      <View style={s.chips}>
        {opts.map((o) => {
          const on = value.includes(o.value);
          return (
            <Pressable key={String(o.value)} onPress={() => toggle(o.value)} style={[s.chip, on && s.chipOn]}>
              <Text style={[s.chipText, on && s.chipTextOn]}>{on ? '✓ ' : ''}{tr(o.label)}</Text>
            </Pressable>
          );
        })}
      </View>
    </View>
  );
}

const BADGE = {
  green: ['VERIFIED', 'PAID', 'ACTIVE', 'APPROVED', 'COMPLETED', 'DELIVERED', 'CONFIRMED', 'DISBURSED', 'CASH_COLLECTED', 'ISSUED', 'IN_FORCE', 'PASS_ISSUED', 'YOUR_LEASE', 'LEASED_BY_YOU', 'BILLED_SEPARATELY', 'FIXED', 'CLOSED', 'EMPTY', 'ON_SITE', 'OK', 'INSURED', 'IN_STORAGE', 'LOADED', 'READY', 'SHARED'],
  red: ['GIVE MONEY BACK', 'REJECTED', 'CANCELLED', 'OVERDUE', 'EXPIRED', 'FAILED', 'FORFEITED', 'FULL', 'URGENT', 'SHORT', 'DAMAGED', 'SHORT_AND_DAMAGED', 'EXCESS', 'AWAY', 'TOO_WARM', 'TOO_COLD', 'NOT_INSURED', 'LAPSED', 'MISSING'],
  blue: ['SUBMITTED', 'UNDER_REVIEW', 'IN_PROGRESS', 'IN_TRANSIT', 'ASSIGNED', 'ACCEPTED', 'PAYMENT_SUBMITTED', 'EN_ROUTE', 'PICKED_UP', 'ACKNOWLEDGED', 'PARTLY_FULL', 'IN_USE', 'INSIDE', 'COMING_IN', 'GOING_OUT', 'ON_TRUCK', 'ON_HOLD', 'EXPECTED', 'OPEN'],
};
export function Badge({ text }) {
  const t = String(text || '-').toUpperCase();
  let bg = C.amberBg; let fg = C.amberDark;
  if (BADGE.green.includes(t)) { bg = C.greenBg; fg = C.green; }
  else if (BADGE.red.includes(t)) { bg = C.redBg; fg = C.red; }
  else if (BADGE.blue.includes(t)) { bg = C.blueBg; fg = C.blue; }
  return <Text style={[s.badge, { backgroundColor: bg, color: fg }]}>{(LANG === 'ne' && (NE_STATUS[t] || NE_STATUS[t.replace(/_/g, ' ')])) || t.replace(/_/g, ' ')}</Text>;
}

export function Banner({ kind = 'info', children }) {
  const map = { info: [C.blueBg, C.blue], warn: [C.amberBg, C.amberDark], ok: [C.greenBg, C.green], error: [C.redBg, C.red] };
  const [bg, fg] = map[kind] || map.info;
  return <View style={[s.banner, { backgroundColor: bg }]}><Text style={{ color: fg, fontSize: 14, lineHeight: 20 }}>{tr(children)}</Text></View>;
}

/** Shown while a page loads for the first time: grey moving shapes, no spinner. */
export function Loading({ kind }) {
  return <Skeleton kind={kind} />;
}

export function Empty({ text = 'Nothing here yet.' }) {
  return <View style={{ padding: 24, alignItems: 'center' }}><Muted>{text}</Muted></View>;
}

/** Standard top-of-list states for useLoad results. */
export function LoadState({ q, empty, emptyText, kind }) {
  if (q.loading && !q.data) return <Loading kind={kind} />;
  if (q.error) return <Banner kind="error">{q.error}</Banner>;
  if (empty) return <Empty text={emptyText} />;
  return null;
}

export function Avatar({ url, name, size = 56 }) {
  const initials = String(name || '?').split(' ').filter(Boolean).slice(0, 2).map((w) => w[0]).join('').toUpperCase();
  const src = absoluteUrl(url);
  if (src) return <Image source={{ uri: src }} style={{ width: size, height: size, borderRadius: size / 2, backgroundColor: C.border }} />;
  return (
    <View style={{ width: size, height: size, borderRadius: size / 2, backgroundColor: C.amber, alignItems: 'center', justifyContent: 'center' }}>
      <Text style={{ color: C.navy, fontWeight: '900', fontSize: size / 2.6 }}>{initials || '?'}</Text>
    </View>
  );
}

export function Thumb({ url, style }) {
  const src = absoluteUrl(url);
  if (!src) return null;
  return <Image source={{ uri: src }} style={[{ width: '100%', height: 160, borderRadius: 16, backgroundColor: C.border }, style]} resizeMode="cover" />;
}

/**
 * A small pop-up form. fields: [{key,label,placeholder,keyboardType,secure,multiline,default}]
 * onSubmit(values) may throw; the error is shown and the form stays open.
 */
export function FormModal({ visible, title, note, fields = [], submitLabel = 'Submit', onSubmit, onClose, extra }) {
  const [vals, setVals] = useState({});
  const [busy, setBusy] = useState(false);
  useEffect(() => {
    if (visible) {
      const init = {};
      fields.forEach((f) => { init[f.key] = f.default !== undefined ? String(f.default) : ''; });
      setVals(init);
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [visible]);
  async function submit() {
    setBusy(true);
    try {
      await onSubmit(vals);
    } catch (e) {
      Alert.alert('Could not complete', e.message || String(e));
    } finally {
      setBusy(false);
    }
  }
  return (
    <Modal visible={visible} transparent animationType="slide" onRequestClose={onClose}>
      <KeyboardRoom style={s.modalWrap}>
        <View style={s.modalCard}>
          <KeyScroll>
            <H2>{title}</H2>
            {note ? <Muted style={{ marginBottom: 12 }}>{note}</Muted> : null}
            {extra || null}
            {fields.map((f) => (
              <Field
                key={f.key}
                label={f.label}
                placeholder={f.placeholder}
                keyboardType={f.keyboardType}
                secureTextEntry={f.secure}
                multiline={f.multiline}
                autoCapitalize={f.autoCapitalize || 'none'}
                value={vals[f.key] || ''}
                onChangeText={(t) => setVals((v) => ({ ...v, [f.key]: t }))}
              />
            ))}
            <View style={{ flexDirection: 'row', gap: 10, marginTop: 4 }}>
              <Button title="Cancel" kind="light" onPress={onClose} style={{ flex: 1 }} />
              <Button title={submitLabel} onPress={submit} loading={busy} style={{ flex: 1 }} />
            </View>
          </KeyScroll>
        </View>
      </KeyboardRoom>
    </Modal>
  );
}

const TAB_ICON = {
  home: 'home', today: 'home', storage: 'search', space: 'warehouse', stock: 'layers', freight: 'truck', machinery: 'machine', more: 'menu',
  listings: 'warehouse', leases: 'doc', payouts: 'wallet', jobs: 'doc', job: 'doc', machines: 'machine', operators: 'users', fleet: 'truck',
  earnings: 'wallet', earn: 'wallet', trip: 'truck', gate: 'gate', history: 'clock', help: 'help', log: 'chart', shift: 'clock', sites: 'pin', me: 'menu',
};

/** Bottom tab layout. tabs: [{key,label,render:()=>node,hidden}]. A hidden tab opens with openTab(key) and has a back arrow. */
export function Tabs({ tabs }) {
  const [active, setActive] = useState(tabs[0] ? tabs[0].key : null);
  const app = useApp();
  const req = app && app.tabRequest;
  useEffect(() => {
    if (req && tabs.some((t) => t.key === req.key)) setActive(req.key);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [req]);
  const cur = tabs.find((t) => t.key === active) || tabs[0];
  const curKey = cur ? cur.key : null;
  const setHomeTab = app && app.setHomeTab;
  useEffect(() => { if (setHomeTab) setHomeTab(curKey); }, [curKey, setHomeTab]);
  const hidden = !!(cur && cur.hidden);
  const typing = useKeyboardOpen(); // the bottom tabs step aside for the keyboard
  useEffect(() => {
    if (!hidden) return undefined;
    const sub = BackHandler.addEventListener('hardwareBackPress', () => { setActive(tabs[0].key); return true; });
    return () => sub.remove();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [hidden]);
  return (
    <View style={{ flex: 1 }}>
      {hidden ? <PageTop title={cur.label} onBack={() => setActive(tabs[0].key)} /> : null}
      <View style={{ flex: 1 }}>{cur ? cur.render() : null}</View>
      {typing ? null : <View style={s.tabBar}>
        {tabs.filter((t) => !t.hidden).map((t) => {
          const on = t.key === cur.key;
          return (
            <Pressable key={t.key} onPress={() => setActive(t.key)} style={s.tab} accessibilityRole="tab" accessibilityState={{ selected: on }}>
              <View style={[s.tabPill, on && { backgroundColor: C.primary }]}><Icon name={TAB_ICON[t.key] || 'doc'} size={23} color={on ? C.primaryFg : C.icon} /></View>
              <Text style={[s.tabText, on && { color: C.text, fontWeight: '600' }]} numberOfLines={1}>
                {tr(t.label)}
              </Text>
            </Pressable>
          );
        })}
      </View>}
    </View>
  );
}

/** Top of an inner page: back arrow and the page name. */
export function PageTop({ title, onBack }) {
  return (
    <View style={s.pageTop}>
      <Pressable onPress={onBack} hitSlop={12} accessibilityRole="button" accessibilityLabel="Back" style={s.pageBack}>
        <Icon name="left" size={22} width={2.2} />
      </Pressable>
      <Text style={s.pageTitle} numberOfLines={1}>{tr(title)}</Text>
    </View>
  );
}

export function Section({ title, right, children }) {
  return (
    <View style={{ marginBottom: 14 }}>
      <View style={{ flexDirection: 'row', alignItems: 'center', justifyContent: 'space-between', marginBottom: 8 }}>
        <Text style={s.section}>{tr(title)}</Text>
        {right || null}
      </View>
      {children}
    </View>
  );
}

export function confirm(title, message) {
  return new Promise((resolve) => {
    Alert.alert(title, message, [
      { text: 'No', style: 'cancel', onPress: () => resolve(false) },
      { text: 'Yes', onPress: () => resolve(true) },
    ], { cancelable: true, onDismiss: () => resolve(false) });
  });
}

const s = themed(() => StyleSheet.create({
  screenScroll: { flex: 1, backgroundColor: C.bg },
  screen: { padding: 18, paddingTop: 10, paddingBottom: 40, backgroundColor: C.bg, flexGrow: 1 },
  card: { backgroundColor: C.card, borderRadius: 22, padding: 18, marginBottom: 14, borderWidth: 1, borderColor: C.border },
  h1: { fontSize: 24, fontWeight: '600', color: C.text, marginBottom: 6 },
  h2: { fontSize: 18, fontWeight: '600', color: C.text, marginBottom: 6 },
  p: { fontSize: 15, color: C.text, lineHeight: 21 },
  muted: { fontSize: 14, color: C.muted, lineHeight: 20 },
  section: { fontSize: 18, fontWeight: '600', color: C.text },
  row: { flexDirection: 'row', justifyContent: 'space-between', paddingVertical: 5, gap: 12 },
  rowLabel: { color: C.muted, fontSize: 14, flexShrink: 0, maxWidth: '62%' },
  rowValue: { color: C.text, fontSize: 14.5, fontWeight: '500', flex: 1, textAlign: 'right' },
  btn: { borderRadius: 999, minHeight: 52, paddingVertical: 12, paddingHorizontal: 18, alignItems: 'center', justifyContent: 'center', marginTop: 6 },
  btnSmall: { minHeight: 42, paddingVertical: 8, paddingHorizontal: 14 },
  btnText: { fontWeight: '500', fontSize: 16, textAlign: 'center', flexShrink: 1 },
  label: { fontSize: 14, fontWeight: '500', color: C.text, marginBottom: 7 },
  hint: { fontSize: 12, color: C.muted, marginTop: 4 },
  input: { backgroundColor: C.inputBg, borderWidth: 1, borderColor: C.inputBorder, borderRadius: 14, minHeight: 52, paddingHorizontal: 16, paddingVertical: 12, fontSize: 16, color: C.text },
  chips: { flexDirection: 'row', flexWrap: 'wrap', gap: 8 },
  chip: { borderWidth: 1, borderColor: C.inputBorder, borderRadius: 999, paddingHorizontal: 15, paddingVertical: 9, backgroundColor: C.inputBg },
  chipOn: { backgroundColor: C.primary, borderColor: C.primary },
  chipText: { color: C.text, fontSize: 14 },
  bar: { flexDirection: 'row', flexWrap: 'wrap', gap: 2, backgroundColor: C.soft, borderRadius: 26, padding: 5 },
  barItem: { borderWidth: 0, backgroundColor: 'transparent', flexGrow: 1, alignItems: 'center', paddingVertical: 10 },
  chipTextOn: { color: C.primaryFg },
  badge: { alignSelf: 'flex-start', fontSize: 11.5, fontWeight: '500', paddingHorizontal: 11, paddingVertical: 5, borderRadius: 13, overflow: 'hidden' },
  banner: { borderRadius: 18, padding: 15, marginBottom: 14 },
  modalWrap: { flex: 1, backgroundColor: C.overlay, justifyContent: 'flex-end' },
  modalCard: { backgroundColor: C.card, borderTopLeftRadius: 30, borderTopRightRadius: 30, padding: 22, maxHeight: '88%' },
  tabBar: { flexDirection: 'row', backgroundColor: C.card, borderTopWidth: 1, borderTopColor: C.border, paddingTop: 8, paddingBottom: 6, paddingHorizontal: 4 },
  tab: { flex: 1, alignItems: 'center' },
  tabPill: { width: 60, height: 36, borderRadius: 18, alignItems: 'center', justifyContent: 'center' },
  tabText: { fontSize: 12.5, color: C.muted, marginTop: 3 },
  pageTop: { flexDirection: 'row', alignItems: 'center', gap: 12, paddingHorizontal: 18, paddingTop: 12, paddingBottom: 12, backgroundColor: C.bg },
  pageBack: { width: 42, height: 42, borderRadius: 21, borderWidth: 1, borderColor: C.border, backgroundColor: C.card, alignItems: 'center', justifyContent: 'center' },
  pageTitle: { flex: 1, fontSize: 21, fontWeight: '600', color: C.text },
}));
