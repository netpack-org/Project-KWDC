// "Game-changer" UI pieces shared by both apps: progress rings, slide-to-confirm,
// step trackers and the big action cards used on the Today screens.
import React, { useRef, useState } from 'react';
import { ActivityIndicator, Animated, PanResponder, Pressable, StyleSheet, Vibration, View } from 'react-native';
import { Text } from './text';
import Svg, { Circle } from 'react-native-svg';
import { C, themed, tr } from './kit';
import { Icon } from './icons';
import { ArrowCircle } from './brand';

/** One short buzz to confirm an action happened (works without extra permissions). */
export function buzz(ms = 35) {
  try { Vibration.vibrate(ms); } catch (e) { /* phones without a vibrator */ }
}

/** A round progress ring. pct 0..100. Put the number / words inside as children. */
export function Ring({ size = 120, stroke = 12, pct = 0, color, track, children, style }) {
  const r = (size - stroke) / 2;
  const circ = 2 * Math.PI * r;
  const p = Math.max(0, Math.min(100, Number(pct) || 0));
  return (
    <View style={[{ width: size, height: size, alignItems: 'center', justifyContent: 'center' }, style]}>
      <Svg width={size} height={size} style={StyleSheet.absoluteFill}>
        <Circle cx={size / 2} cy={size / 2} r={r} stroke={track || C.border} strokeWidth={stroke} fill="none" />
        {p > 0 ? (
          <Circle
            cx={size / 2} cy={size / 2} r={r} stroke={color || C.amber} strokeWidth={stroke} fill="none"
            strokeDasharray={`${(circ * p) / 100} ${circ}`} strokeLinecap="round"
            transform={`rotate(-90 ${size / 2} ${size / 2})`}
          />
        ) : null}
      </Svg>
      {children}
    </View>
  );
}

/**
 * Slide the knob all the way to the right to confirm. A tap alone does nothing,
 * so important actions (let truck in, delivered) cannot happen by accident.
 * onConfirm may be async; while it runs a spinner shows.
 */
export function SlideToConfirm({ label, onConfirm, disabled, color, dark = true, style }) {
  const [width, setWidth] = useState(0);
  const [busy, setBusy] = useState(false);
  const x = useRef(new Animated.Value(0)).current;
  const KNOB = 56;
  const max = Math.max(0, width - KNOB - 8);
  const maxRef = useRef(0);
  maxRef.current = max;
  const lock = useRef(false);
  lock.current = disabled || busy;

  const reset = () => Animated.spring(x, { toValue: 0, useNativeDriver: false, bounciness: 6 }).start();

  async function fire() {
    buzz(45);
    setBusy(true);
    try { await onConfirm(); } finally { setBusy(false); reset(); }
  }
  const fireRef = useRef(fire);
  fireRef.current = fire;

  const pan = useRef(PanResponder.create({
    onStartShouldSetPanResponder: () => !lock.current,
    onMoveShouldSetPanResponder: () => !lock.current,
    onPanResponderTerminationRequest: () => false,
    onPanResponderMove: (_e, g) => x.setValue(Math.max(0, Math.min(maxRef.current, g.dx))),
    onPanResponderRelease: (_e, g) => {
      if (maxRef.current > 0 && g.dx >= maxRef.current * 0.92) {
        Animated.timing(x, { toValue: maxRef.current, duration: 80, useNativeDriver: false }).start();
        fireRef.current();
      } else reset();
    },
    onPanResponderTerminate: () => reset(),
  })).current;

  const fill = x.interpolate({ inputRange: [0, Math.max(1, max)], outputRange: [KNOB + 4, Math.max(KNOB + 5, width)], extrapolate: 'clamp' });
  const accent = color || C.amber;
  return (
    <View
      onLayout={(e) => setWidth(e.nativeEvent.layout.width)}
      style={[fx.slideTrack, { backgroundColor: dark ? '#1e293b' : C.card, borderColor: dark ? '#334155' : C.border, opacity: disabled ? 0.5 : 1 }, style]}
      accessible
      accessibilityRole="button"
      accessibilityLabel={label}
      accessibilityHint="Slide right to confirm"
      accessibilityActions={[{ name: 'activate' }]}
      onAccessibilityAction={() => { if (!lock.current) fire(); }}
    >
      <Animated.View style={[fx.slideFill, { width: fill, backgroundColor: dark ? '#78350f' : C.amberBg }]} />
      <Text style={[fx.slideText, { color: dark ? '#fde68a' : C.amberDark }]} numberOfLines={1}>{busy ? '' : `${tr(label)}  →`}</Text>
      <Animated.View {...pan.panHandlers} style={[fx.knob, { backgroundColor: accent, transform: [{ translateX: x }] }]}>
        {busy ? <ActivityIndicator color={C.navy} /> : <Text style={fx.knobArrow}>»</Text>}
      </Animated.View>
    </View>
  );
}

/** Horizontal step bar: total segments, the first `current` ones lit. */
export function StepBar({ total = 5, current = 0, on, off }) {
  return (
    <View style={{ flexDirection: 'row', gap: 4 }}>
      {Array.from({ length: total }).map((_, i) => (
        <View key={i} style={{ flex: 1, height: 6, borderRadius: 3, backgroundColor: i < current ? (on || C.amber) : (off || '#334155') }} />
      ))}
    </View>
  );
}

/** Vertical timeline. steps: [{label, detail, time}], current = 1-based step now happening (> length = all done). */
export function StepTrack({ steps = [], current = 1 }) {
  return (
    <View>
      {steps.map((st, i) => {
        const n = i + 1;
        const done = n < current;
        const now = n === current;
        const last = n === steps.length;
        return (
          <View key={`${st.label}-${i}`} style={{ flexDirection: 'row', gap: 12 }}>
            <View style={{ alignItems: 'center', width: 24 }}>
              <View style={[fx.dot, done && { backgroundColor: C.green, borderColor: C.green }, now && { backgroundColor: C.amber, borderColor: C.amberDark }]}>
                {done ? <Text style={fx.dotTick}>✓</Text> : null}
              </View>
              {!last ? <View style={{ width: 2, flex: 1, minHeight: 18, backgroundColor: done ? C.green : C.border }} /> : null}
            </View>
            <View style={{ flex: 1, paddingBottom: 14 }}>
              <View style={{ flexDirection: 'row', justifyContent: 'space-between', gap: 8 }}>
                <Text style={[fx.stepTitle, now && { fontWeight: '900' }, n > current && { color: C.muted }]}>{st.label}</Text>
                {st.time ? <Text style={fx.stepTime}>{st.time}</Text> : null}
              </View>
              {st.detail ? <Text style={fx.stepDetail}>{st.detail}</Text> : null}
            </View>
          </View>
        );
      })}
    </View>
  );
}

/** A "needs you" card. tone: plain | warn | ok | info. arrow: one action, shown as a round arrow (the whole card opens it). */
export function ActionCard({ tone = 'plain', title, text, left, icon, actions = [], arrow, onPress }) {
  const tones = {
    plain: [C.soft, C.border, C.icon],
    warn: [C.amberBg, darkSafe('#fbe7b2'), C.amberDark],
    ok: [C.greenBg, darkSafe('#c9f1de'), C.green],
    info: [C.soft, C.border, C.blue],
  };
  const [bg, border, fg] = tones[tone] || tones.plain;
  const Body = (
    <View style={[fx.actionCard, { backgroundColor: bg }, tone === 'warn' && { borderWidth: 1, borderColor: border }]}>
      <View style={{ flexDirection: 'row', gap: 12, alignItems: 'center' }}>
        {left || (icon ? <View style={fx.actionIcon}><Icon name={icon} size={24} color={fg} /></View> : null)}
        <View style={{ flex: 1 }}>
          <Text style={fx.actionTitle}>{tr(title)}</Text>
          {text ? <Text style={fx.actionText}>{tr(text)}</Text> : null}
        </View>
        {arrow ? <ArrowCircle size={40} /> : null}
      </View>
      {actions.length && !arrow ? (
        <View style={{ flexDirection: 'row', gap: 8, marginTop: 12 }}>
          {actions.map((a) => (
            <Pressable key={a.label} onPress={a.onPress} style={({ pressed }) => [fx.actionBtn, a.primary ? { backgroundColor: C.primary, flex: 1 } : { borderWidth: 1, borderColor: C.inputBorder, backgroundColor: C.card }, pressed && { opacity: 0.8 }]}>
              <Text style={[fx.actionBtnText, { color: a.primary ? C.primaryFg : C.text }]}>{tr(a.label)}</Text>
            </Pressable>
          ))}
        </View>
      ) : null}
    </View>
  );
  if (arrow && actions[0]) return <Pressable onPress={actions[0].onPress} accessibilityRole="button" style={({ pressed }) => pressed && { opacity: 0.85 }}>{Body}</Pressable>;
  if (onPress) return <Pressable onPress={onPress} style={({ pressed }) => pressed && { opacity: 0.9 }}>{Body}</Pressable>;
  return Body;
}

function darkSafe(light) { return C.bg === '#0f172a' ? C.border : light; }

/** Big number with a small caption, for stat strips. */
export function Stat({ value, label, style }) {
  return (
    <View style={[fx.stat, style]}>
      <Text style={fx.statValue} numberOfLines={1}>{value}</Text>
      <Text style={fx.statLabel} numberOfLines={2}>{tr(label)}</Text>
    </View>
  );
}

/** Days from today to a YYYY-MM-DD (or ISO) date; negative = past. */
export function daysUntil(dateStr) {
  if (!dateStr) return null;
  const d = new Date(String(dateStr).slice(0, 10) + 'T00:00:00');
  if (Number.isNaN(d.getTime())) return null;
  const today = new Date();
  today.setHours(0, 0, 0, 0);
  return Math.round((d - today) / 86400000);
}

const fx = themed(() => StyleSheet.create({
  slideTrack: { height: 64, borderRadius: 32, borderWidth: 1, justifyContent: 'center', overflow: 'hidden', marginVertical: 6 },
  slideFill: { position: 'absolute', left: 0, top: 0, bottom: 0, borderRadius: 32 },
  slideText: { textAlign: 'center', fontWeight: '800', fontSize: 15, paddingLeft: 56 },
  knob: { position: 'absolute', left: 4, top: 3, width: 56, height: 56, borderRadius: 28, alignItems: 'center', justifyContent: 'center' },
  knobArrow: { color: C.navy, fontSize: 26, fontWeight: '900', marginTop: -2 },
  dot: { width: 24, height: 24, borderRadius: 12, borderWidth: 2, borderColor: C.border, backgroundColor: C.card, alignItems: 'center', justifyContent: 'center' },
  dotTick: { color: '#fff', fontSize: 12, fontWeight: '900' },
  stepTitle: { fontSize: 14, fontWeight: '700', color: C.text, flex: 1 },
  stepTime: { fontSize: 12, color: C.muted },
  stepDetail: { fontSize: 12, color: C.muted, marginTop: 2 },
  actionCard: { borderRadius: 24, padding: 18, marginBottom: 14 },
  actionIcon: { width: 48, height: 48, borderRadius: 24, backgroundColor: C.card, alignItems: 'center', justifyContent: 'center' },
  actionTitle: { fontSize: 17, fontWeight: '500', color: C.text },
  actionText: { fontSize: 14, color: C.muted, marginTop: 3, lineHeight: 20 },
  actionBtn: { minHeight: 46, borderRadius: 23, paddingHorizontal: 16, alignItems: 'center', justifyContent: 'center' },
  actionBtnText: { fontWeight: '500', fontSize: 15 },
  stat: { flex: 1, backgroundColor: C.card, borderRadius: 18, padding: 14, borderWidth: 1, borderColor: C.border },
  statValue: { fontSize: 21, fontWeight: '600', color: C.text },
  statLabel: { fontSize: 12.5, color: C.muted, marginTop: 2 },
}));

/**
 * Press and HOLD for `seconds` to fire (used for SOS). A short tap does nothing except show `hint`.
 * The ring fills while the finger is down and the phone buzzes every second; letting go early cancels.
 */
export function HoldButton({ seconds = 3, onDone, label = 'SOS', size = 64, color = '#dc2626', onShortTap, style, disabled }) {
  const [pct, setPct] = useState(0);
  const timer = useRef(null);
  const started = useRef(0);
  const fired = useRef(false);
  const lastSec = useRef(0);
  const doneRef = useRef(onDone);
  doneRef.current = onDone;

  function stop(reset = true) {
    if (timer.current) { clearInterval(timer.current); timer.current = null; }
    if (reset) setPct(0);
  }
  function begin() {
    if (disabled) return;
    fired.current = false;
    lastSec.current = 0;
    started.current = Date.now();
    buzz(20);
    stop(false);
    timer.current = setInterval(() => {
      const ms = Date.now() - started.current;
      const p = Math.min(100, (100 * ms) / (seconds * 1000));
      setPct(p);
      const sec = Math.floor(ms / 1000);
      if (sec > lastSec.current && p < 100) { lastSec.current = sec; buzz(40); }
      if (p >= 100 && !fired.current) {
        fired.current = true;
        stop(false);
        buzz(400);
        setTimeout(() => setPct(0), 600);
        if (doneRef.current) doneRef.current();
      }
    }, 50);
  }
  function end() {
    if (fired.current) return;
    const held = Date.now() - started.current;
    stop(true);
    if (started.current && onShortTap) onShortTap(held);      // let go too early: always say so
    started.current = 0;
  }
  const left = Math.max(0, Math.ceil(seconds - (pct / 100) * seconds));
  return (
    <Pressable
      onPressIn={begin} onPressOut={end} disabled={disabled} cancelable={false}
      hitSlop={14} pressRetentionOffset={{ top: 90, bottom: 90, left: 90, right: 90 }}      // a shaking thumb may slide a little
      accessibilityRole="button" accessibilityLabel={`${label}. Press and hold for ${seconds} seconds.`}
      style={[{ width: size, height: size, borderRadius: size / 2, alignItems: 'center', justifyContent: 'center',
        backgroundColor: color, elevation: 6, shadowColor: '#000', shadowOpacity: 0.3, shadowRadius: 6 }, style]}
    >
      <Ring size={size} stroke={5} pct={pct} color="#fff" track="rgba(255,255,255,0.25)" style={[StyleSheet.absoluteFill, { pointerEvents: 'none' }]} />
      <Text style={{ color: '#fff', fontWeight: '900', fontSize: size > 90 ? 26 : 15 }}>{pct > 0 ? left : label}</Text>
    </Pressable>
  );
}
