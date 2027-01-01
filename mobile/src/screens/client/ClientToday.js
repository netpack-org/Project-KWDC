// Client "Today" home: the app tells the client what needs them now.
// Also the live tracker (Track) and the warehouse map seen from above (SpaceMap).
import React, { useEffect, useState } from 'react';
import { Alert, Linking, Pressable, Share, StyleSheet, View } from 'react-native';
import { Text, TextInput } from '../../ui/text';
import Svg, { Circle, Path } from 'react-native-svg';
import { get, post } from '../../api/client';
import { useApp } from '../../context';
import { Banner, C, LoadState, Muted, Screen, money, themed, tr, useLoad } from '../../ui/kit';
import { AREA_COLORS, ArrowCircle, Facts, Gradient } from '../../ui/brand';
import { Icon } from '../../ui/icons';
import { ActionCard, Ring, StepBar, StepTrack, Stat, buzz } from '../../ui/fx';
import { PointMap } from '../../ui/map';
import { BankPayModal } from '../../ui/pay';
import { showTripProgress } from '../../notify';
import { spaceText } from '../../ui/space';

const FLOW_TAB = { INSURANCE: 'more', LEASE_ENDING: 'space', GATE_FROZEN: 'space', KYC: 'more' };

export function TodayTab() {
  const { push, openTab, t } = useApp();
  const q = useLoad(() => get('/api/app/today'));
  const [pay, setPay] = useState(null);
  const [hidden, setHidden] = useState({});
  const d = q.data || {};
  const live = d.live || [];
  const warnings = (d.warnings || []).filter((w) => !hidden[`${w.kind}-${w.booking_id || ''}`]);
  const hide = (w) => setHidden((h) => ({ ...h, [`${w.kind}-${w.booking_id || ''}`]: true }));

  // Keep each live move in the phone's notification bar (updated when its step changes).
  useEffect(() => { live.forEach((m) => showTripProgress(m)); }, [q.data]); // eslint-disable-line react-hooks/exhaustive-deps

  // Refresh every 20 s while this tab is open, so moving trucks move.
  useEffect(() => {
    const timer = setInterval(() => q.reload(), 20000);
    return () => clearInterval(timer);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const rent = d.rent;
  const openPay = () => rent && setPay({
    title: `Pay ${rent.bill_number}`, amount: rent.amount_npr, note: `Use ${rent.bill_number} as the payment remark.`, online: rent.pay_online,
    submit: async (ref) => (await post(`/api/finance/bills/${rent.bill_id}/submit-payment`, { payment_method: 'BANK_TRANSFER', payment_ref: ref })).message,
  });

  function warningActions(w) {
    if (w.kind === 'INSURANCE') {
      return [
        { label: w.title === 'Insurance needed first' ? 'Request insurance' : 'Increase cover', primary: true, onPress: () => push('Insurance', { title: t('insurance'), prefillWarehouseId: w.warehouse_id, onDone: q.reload }) },
        { label: 'Later', onPress: () => hide(w) },
      ];
    }
    if (w.kind === 'LEASE_ENDING') {
      return [
        { label: 'Renew / change', primary: true, onPress: () => openTab('space') },
        { label: 'Not now', onPress: () => hide(w) },
      ];
    }
    if (w.kind === 'KYC') return [{ label: 'Finish KYC', primary: true, onPress: () => push('Kyc', { title: t('kyc') }) }];
    return [{ label: 'Open', primary: true, onPress: () => openTab(FLOW_TAB[w.kind] || 'space') }];
  }

  return (
    <Screen onRefresh={q.reload} refreshing={q.loading} style={{ paddingTop: 18 }}>
      <LoadState q={q} kind="home" />

      {live.slice(0, 3).map((m) => <LiveCard key={`${m.kind}-${m.id}`} m={m} onPress={() => push('Track', { title: m.ref, kind: m.kind, id: m.id })} />)}

      {(d.spaces || []).slice(0, 2).map((sp) => (
        <SpaceCard key={sp.booking_id} sp={sp} onPress={() => push('SpaceMap', { title: sp.title, warehouseId: sp.warehouse_id })} />
      ))}
      {(d.spaces || []).length > 2 ? <MoreLink label="Show all my spaces" onPress={() => openTab('space')} /> : null}

      {q.data ? (
        <View style={[s.rowBetween, { marginTop: 8, marginBottom: 12 }]}>
          <Text style={s.h2}>{tr('Needs you')}</Text>
          <Muted>{tr(warnings.length + (rent ? 1 : 0) ? `${warnings.length + (rent ? 1 : 0)} things` : 'All clear')}</Muted>
        </View>
      ) : null}

      {rent ? (
        <ActionCard
          tone={rent.overdue ? 'warn' : 'plain'}
          left={<RentRing rent={rent} size={60} />}
          title={rent.overdue ? `Rent overdue by ${-rent.days_left} days` : rent.days_left === 0 ? 'Rent due today' : `Rent due in ${rent.days_left} days`}
          text={`${rent.warehouse_title} · ${money(rent.amount_npr)}`}
          actions={[{ label: 'Pay', primary: true, onPress: openPay }]}
        />
      ) : null}

      {warnings.map((w) => (
        <ActionCard key={`${w.kind}-${w.booking_id || ''}`} tone={w.tone} title={w.title} text={w.text} actions={warningActions(w)}
          icon={{ KYC: 'user', INSURANCE: 'shield', LEASE_ENDING: 'clock' }[w.kind] || 'alert'} arrow={w.kind === 'KYC'} />
      ))}

      {q.data && !rent && !warnings.length && !live.length ? (
        <ActionCard tone="ok" icon="check" title="Nothing needs you right now" text="Your space, stock and bills are all in order." />
      ) : null}

      {q.data || q.error ? <Text style={[s.h2, { marginTop: 10, marginBottom: 12 }]}>{tr('Services')}</Text> : null}
      <View style={[s.tiles, !q.data && !q.error && { display: 'none' }]}>
        <Tile icon="search" color="#047857" label="Find space" text="Warehouses near you" onPress={() => openTab('storage')} />
        <Tile icon="truck" color="#1d4ed8" label="Book a truck" text="Pickup and delivery" onPress={() => push('NewFreight', { title: 'New freight order', onCreated: q.reload })} />
        <Tile icon="box" label="Goods coming in" text="Tell the gate first" onPress={() => push('Inbound', { title: 'Goods coming in', onDone: q.reload })} />
        <Tile icon="machine" label="Hire machinery" text="Forklifts and cranes" onPress={() => openTab('machinery')} />
      </View>
      <BankPayModal pay={pay} onClose={() => setPay(null)} onDone={q.reload} />
    </Screen>
  );
}

/** The big green card of one leased space. */
function SpaceCard({ sp, onPress }) {
  const l = leased(sp);
  return (
    <Pressable onPress={onPress} accessibilityRole="button" style={({ pressed }) => [s.hero, pressed && { opacity: 0.9 }]}>
      <Gradient {...AREA_COLORS.GODOWN} />
      <View style={s.rowBetween}>
        <View style={{ flex: 1 }}>
          <Text style={s.heroTitle} numberOfLines={2}>{sp.title}</Text>
          <Text style={s.heroSmall}>{tr('Tap to see the map')}</Text>
        </View>
        <ArrowCircle light />
      </View>
      <Facts light pairs={[
        ['Units stored', Number(sp.units_stored || 0).toLocaleString('en-IN')],
        ['Your space', `${l.value} ${l.label.replace(/ leased$/, '')}`],
        ['Lease days left', sp.days_left == null ? '-' : `${sp.days_left}`],
      ]} />
    </Pressable>
  );
}

function MoreLink({ label, onPress }) {
  return (
    <Pressable onPress={onPress} accessibilityRole="button" style={{ flexDirection: 'row', alignItems: 'center', justifyContent: 'flex-end', gap: 6, paddingVertical: 8 }}>
      <Text style={{ fontSize: 15, color: C.text }}>{tr(label)}</Text><Icon name="right" size={16} width={2.2} />
    </Pressable>
  );
}

function Tile({ icon, color, label, text, onPress }) {
  return (
    <Pressable onPress={onPress} accessibilityRole="button" style={({ pressed }) => [s.tile, pressed && { opacity: 0.8 }]}>
      <View style={[s.tileIcon, color && { backgroundColor: color }]}><Icon name={icon} size={30} color={color ? '#fff' : undefined} /></View>
      <Text style={s.tileTitle}>{tr(label)}</Text>
      <Text style={s.tileText}>{tr(text)}</Text>
    </Pressable>
  );
}

function QuickBtn({ label, onPress }) {
  return (
    <Pressable onPress={onPress} style={({ pressed }) => [s.quick, pressed && { opacity: 0.8 }]}>
      <Text style={s.quickText}>{tr(label)}</Text>
    </Pressable>
  );
}

/** Ring that empties as the rent due date gets closer. */
export function RentRing({ rent, size = 60 }) {
  const left = rent.days_left == null ? 0 : rent.days_left;
  const period = rent.period_days || 30;
  const pct = left < 0 ? 100 : Math.round(100 * (1 - Math.min(left, period) / period));
  return (
    <Ring size={size} stroke={size > 90 ? 14 : 7} pct={pct} color={left < 0 ? C.red : C.amber}>
      <Text style={{ fontSize: size > 90 ? 40 : 17, fontWeight: '900', color: C.text }}>{Math.abs(left)}</Text>
      <Text style={{ fontSize: size > 90 ? 12 : 9, color: C.muted }}>{left < 0 ? 'days late' : 'days'}</Text>
    </Ring>
  );
}

function LiveCard({ m, onPress }) {
  return (
    <Pressable onPress={onPress} style={({ pressed }) => [s.hero, pressed && { opacity: 0.9 }]}>
      <Gradient {...AREA_COLORS[m.kind === 'freight' ? 'FREIGHT' : 'GODOWN']} />
      <View style={s.rowBetween}>
        <Text style={s.heroTag}>{m.done ? 'DONE' : 'LIVE'} · {m.ref}</Text>
        {m.live && m.live.seen ? <Text style={s.heroSmall}>seen {m.live.seen}</Text> : null}
      </View>
      <Text style={s.heroTitle}>{m.headline}</Text>
      <Text style={s.heroSmall} numberOfLines={1}>{m.title}</Text>
      {m.vehicle_plate || m.driver_name ? <Text style={s.heroSmall} numberOfLines={1}>{[m.vehicle_plate, m.driver_name].filter(Boolean).join(' · ')}</Text> : null}
      <View style={{ marginTop: 12 }}><StepBar total={m.steps_total} current={Math.min(m.step, m.steps_total)} /></View>
      <View style={[s.rowBetween, { marginTop: 8 }]}>
        <Text style={s.heroSmall}>{tr(`Step ${Math.min(m.step, m.steps_total)} of ${m.steps_total}`)}</Text>
        <Text style={s.heroLink}>{tr('Track →')}</Text>
      </View>
    </Pressable>
  );
}

/** "5 pallet places" -> big number 5 with the words under it. */
function leased(sp) {
  const m = /^([\d,.]+) (.+)$/.exec(spaceText(sp));
  return m ? { value: m[1], label: `${m[2]} leased` } : { value: '1', label: spaceText(sp).toLowerCase() };
}

/* ---------------- Live tracker ---------------- */
export function Track({ kind, id }) {
  const q = useLoad(() => get('/api/app/track', { kind, id }), [kind, id]);
  const m = q.data;
  const [showMap, setShowMap] = useState(false);
  useEffect(() => {
    const timer = setInterval(() => q.reload(), 20000);
    return () => clearInterval(timer);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);
  const prev = React.useRef(null);
  useEffect(() => {
    if (m && prev.current !== null && m.step !== prev.current) buzz(30);
    if (m) { prev.current = m.step; showTripProgress(m); }
  }, [m]);

  if (!m) return <Screen><LoadState q={q} /></Screen>;
  const cur = Math.min(m.step, m.steps_total + 1);
  return (
    <Screen onRefresh={q.reload} refreshing={q.loading}>
      {m.kind === 'freight' ? <RouteStrip m={m} /> : null}
      <Text style={s.tagAmber}>{m.ref}</Text>
      <Text style={[s.h1, { fontSize: 24 }]}>{m.headline}</Text>
      <Muted style={{ marginBottom: 14 }}>{[m.title, m.sub].filter(Boolean).join(' · ')}</Muted>
      {m.note ? <Banner kind="warn">In-charge: {m.note}</Banner> : null}
      <View style={s.card}><StepTrack steps={m.steps} current={cur} /></View>
      <View style={{ flexDirection: 'row', gap: 8 }}>
        {m.driver_phone ? <QuickBtn label={`Call ${m.driver_name || 'driver'}`} onPress={() => Linking.openURL(`tel:${m.driver_phone}`)} /> : null}
        <QuickBtn label="Share" onPress={() => Share.share({ message: `${m.ref}: ${m.headline}. ${m.title || ''} ${m.sub || ''}`.trim() })} />
        {m.live ? <QuickBtn label={showMap ? 'Hide map' : 'Real map'} onPress={() => setShowMap(!showMap)} /> : null}
      </View>
      {showMap && m.live ? <View style={{ marginTop: 12 }}><PointMap lat={m.live.lat} lng={m.live.lng} label="the truck" /></View> : null}
      {m.kind === 'freight' && (m.can_rate || m.rating) ? <RateTrip m={m} onDone={q.reload} /> : null}
      <Muted style={{ marginTop: 12, textAlign: 'center' }}>Updates by itself every 20 seconds.</Muted>
    </Screen>
  );
}

/** Stars for the driver after delivery. */
function RateTrip({ m, onDone }) {
  const [stars, setStars] = useState(0);
  const [note, setNote] = useState('');
  const [busy, setBusy] = useState(false);
  if (m.rating) {
    return (
      <View style={[s.card, { marginTop: 12, alignItems: 'center' }]}>
        <Text style={s.cardTitle}>{tr('You rated this trip')}</Text>
        <Text style={s.stars}>{'★'.repeat(m.rating)}{'☆'.repeat(5 - m.rating)}</Text>
        {m.rating_note ? <Muted>“{m.rating_note}”</Muted> : null}
      </View>
    );
  }
  async function send() {
    if (!stars) return Alert.alert('Choose stars', 'Tap 1 to 5 stars first.');
    setBusy(true);
    try {
      const r = await post(`/api/app/freight/${m.id}/rate`, { stars, note: note.trim() || undefined });
      buzz(40);
      Alert.alert('Thank you', r.message);
      onDone();
    } catch (e) { Alert.alert('Could not send', e.message); } finally { setBusy(false); }
  }
  return (
    <View style={[s.card, { marginTop: 12 }]}>
      <Text style={s.cardTitle}>{tr(`How was the delivery${m.driver_name ? ` by ${m.driver_name}` : ''}?`)}</Text>
      <View style={{ flexDirection: 'row', justifyContent: 'center', gap: 6, marginVertical: 10 }}>
        {[1, 2, 3, 4, 5].map((n) => (
          <Pressable key={n} onPress={() => { buzz(10); setStars(n); }} hitSlop={6} accessibilityLabel={`${n} star${n > 1 ? 's' : ''}`}>
            <Text style={[s.star, { color: n <= stars ? C.amber : C.border }]}>★</Text>
          </Pressable>
        ))}
      </View>
      <TextInput value={note} onChangeText={setNote} placeholder="Anything to say? (optional)" placeholderTextColor={C.placeholder} style={s.input} maxLength={300} />
      <Pressable onPress={send} disabled={busy} style={[s.amberBtn, { marginTop: 10, opacity: busy ? 0.6 : 1 }]}>
        <Text style={s.amberBtnText}>{tr(busy ? 'Sending…' : 'Send rating')}</Text>
      </Pressable>
    </View>
  );
}

/** Pickup → truck → drop on a drawn road, the truck placed by how far it has come. */
function RouteStrip({ m }) {
  const a = m.pickup;
  const b = m.drop;
  let f = { 1: 0, 2: 0, 3: 0.05, 4: 0.5, 6: 1 }[m.step] ?? 0;
  if (m.live && a && b && a.lat && b.lat) {
    const dist = (p, q) => Math.hypot((p.lat - q.lat), (p.lng - q.lng));
    const total = dist(a, b);
    if (total > 0) f = Math.max(0.03, Math.min(0.97, dist(a, m.live) / (dist(a, m.live) + dist(m.live, b))));
  }
  const W = 340;
  const pt = (t) => {
    // Cubic curve from (20,120) to (320,40)
    const p0 = [20, 120], p1 = [120, 150], p2 = [220, 10], p3 = [320, 40];
    const u = 1 - t;
    return [0, 1].map((k) => u * u * u * p0[k] + 3 * u * u * t * p1[k] + 3 * u * t * t * p2[k] + t * t * t * p3[k]);
  };
  const [tx, ty] = pt(f);
  return (
    <View style={s.routeBox}>
      <Svg width="100%" height={160} viewBox={`0 0 ${W} 160`}>
        <Path d="M20 120 C120 150 220 10 320 40" stroke={C.border} strokeWidth={10} fill="none" strokeLinecap="round" />
        <Path d="M20 120 C120 150 220 10 320 40" stroke={C.text} strokeWidth={3} strokeDasharray="2 8" fill="none" strokeLinecap="round" />
        <Circle cx={20} cy={120} r={8} fill={C.text} />
        <Circle cx={320} cy={40} r={10} fill={C.amber} stroke={C.text} strokeWidth={3} />
        <Circle cx={tx} cy={ty} r={16} fill={C.amber} stroke="#fff" strokeWidth={3} />
      </Svg>
      <View style={[s.rowBetween, { marginTop: -6 }]}>
        <Text style={s.routeLabel} numberOfLines={1}>{a ? a.address : ''}</Text>
        <Text style={[s.routeLabel, { textAlign: 'right' }]} numberOfLines={1}>{b ? b.address : ''}</Text>
      </View>
    </View>
  );
}

/* ---------------- Warehouse seen from above ---------------- */
const AGE = {
  NEW: { label: 'Under 1 month', bg: '#bae6fd', fg: '#0c4a6e' },
  MID: { label: '1–3 months', bg: '#0369a1', fg: '#ffffff' },
  OLD: { label: 'Over 3 months', bg: '#c2410c', fg: '#ffffff' },
};

export function SpaceMap({ warehouseId }) {
  const { push } = useApp();
  const q = useLoad(() => get('/api/app/space-map', { warehouse_id: warehouseId }), [warehouseId]);
  const [pick, setPick] = useState(null);
  const d = q.data;
  if (!d) return <Screen><LoadState q={q} /></Screen>;
  const bays = d.bays || [];
  const sel = bays.find((b) => b.code === pick) || bays.find((b) => b.state === 'MINE') || null;
  return (
    <Screen onRefresh={q.reload} refreshing={q.loading}>
      <View style={{ flexDirection: 'row', gap: 8, marginBottom: 12 }}>
        <Stat value={Number(d.units || 0).toLocaleString('en-IN')} label="units stored" />
        <Stat value={`${d.summary.mine}`} label="bays with your goods" />
        <Stat value={`${d.summary.old}`} label="bays over 3 months" />
      </View>
      {!d.has_bays ? (
        <Banner kind="info">{d.uses_bays ? 'None of your goods are in a bay yet.' : 'You lease a whole space here, so there are no bays. Your goods are listed below.'}</Banner>
      ) : (
        <View style={s.card}>
          <View style={[s.rowBetween, { marginBottom: 10 }]}>
            <Text style={s.mapGate}>{tr('GATE ↓')}</Text>
            <Muted>Tap a bay</Muted>
          </View>
          <View style={s.bayGrid}>
            {bays.map((b) => {
              const look = b.state === 'MINE' ? AGE[b.age_band] : null;
              const on = sel && sel.code === b.code;
              return (
                <Pressable
                  key={b.code}
                  onPress={() => { buzz(10); setPick(b.code); }}
                  accessibilityLabel={`Bay ${b.code}`}
                  style={[s.bay,
                    look ? { backgroundColor: look.bg, borderWidth: 0 } : b.state === 'OTHER' ? { backgroundColor: C.border, borderWidth: 0 } : { borderStyle: 'dashed' },
                    on && { borderWidth: 3, borderColor: C.amber, borderStyle: 'solid' }]}
                >
                  <Text style={[s.bayCode, { color: look ? look.fg : C.text }]} numberOfLines={1}>{b.code}</Text>
                  <Text style={[s.baySub, { color: look ? look.fg : C.muted }]} numberOfLines={1}>{b.state === 'MINE' ? `${b.units}` : tr(b.state === 'OTHER' ? 'not yours' : 'free')}</Text>
                </Pressable>
              );
            })}
          </View>
          <View style={s.legend}>
            {Object.values(AGE).map((a) => <Legend key={a.label} color={a.bg} label={a.label} />)}
            <Legend color={C.border} label="Other client" />
          </View>
        </View>
      )}

      {sel ? (
        <View style={s.hero}>
          <View style={s.rowBetween}>
            <Text style={s.heroTitle}>{tr(`Bay ${sel.code}`)}</Text>
            {sel.age_band ? <Text style={[s.ageTag, { backgroundColor: AGE[sel.age_band].bg, color: AGE[sel.age_band].fg }]}>{AGE[sel.age_band].label.toUpperCase()}</Text> : null}
          </View>
          {sel.state === 'MINE' ? sel.items.map((it) => (
            <View key={it.sku_code} style={{ marginTop: 8 }}>
              <Text style={{ color: '#fff', fontWeight: '800', fontSize: 15 }}>{it.item_name}</Text>
              <Text style={s.heroSmall}>{it.quantity} {String(it.unit_type || '').toLowerCase()}s · in {it.age_days} days ago{it.age_days > 90 ? ' · send these out first' : ''}</Text>
            </View>
          )) : <Text style={[s.heroSmall, { marginTop: 8 }]}>{tr(sel.state === 'FREE' ? 'Empty bay. Ask the in-charge to put your next inbound here.' : 'Another client’s goods (hidden for privacy).')}</Text>}
          {sel.state === 'MINE' ? (
            <Pressable onPress={() => push('Dispatch', { title: 'Send goods out', onDone: q.reload })} style={[s.amberBtn, { marginTop: 14 }]}>
              <Text style={s.amberBtnText}>{tr('Send out from here')}</Text>
            </Pressable>
          ) : null}
        </View>
      ) : null}

      {(d.whole_space || []).length ? (
        <View style={s.card}>
          <Text style={s.cardTitle}>{tr('Stored across your whole space')}</Text>
          {d.whole_space.map((it) => <Muted key={it.sku_code}>{it.item_name} · {it.quantity} · {it.age_days} days</Muted>)}
        </View>
      ) : null}
    </Screen>
  );
}

function Legend({ color, label }) {
  return (
    <View style={{ flexDirection: 'row', alignItems: 'center', gap: 5 }}>
      <View style={{ width: 12, height: 12, borderRadius: 3, backgroundColor: color }} />
      <Text style={{ fontSize: 11, color: C.muted }}>{label}</Text>
    </View>
  );
}

const s = themed(() => StyleSheet.create({
  h1: { fontSize: 26, fontWeight: '600', color: C.text },
  h2: { fontSize: 19, fontWeight: '600', color: C.text },
  rowBetween: { flexDirection: 'row', justifyContent: 'space-between', alignItems: 'center', gap: 8 },
  hero: { borderRadius: 26, padding: 20, marginBottom: 14, overflow: 'hidden', backgroundColor: C.navy },
  heroTag: { color: '#fbbf24', fontSize: 11, fontWeight: '900', letterSpacing: 1 },
  heroTitle: { color: '#fff', fontSize: 20, fontWeight: '500' },
  heroSmall: { color: '#cbd5e1', fontSize: 13, marginTop: 2 },
  heroLink: { color: '#fbbf24', fontSize: 13, fontWeight: '800' },
  card: { backgroundColor: C.card, borderRadius: 24, padding: 18, borderWidth: 1, borderColor: C.border, marginBottom: 14 },
  cardTitle: { fontSize: 15, fontWeight: '800', color: C.text, flex: 1 },
  link: { fontSize: 13, fontWeight: '800', color: C.text },
  tiles: { flexDirection: 'row', flexWrap: 'wrap', gap: 12 },
  tile: { flexBasis: '46%', flexGrow: 1, borderRadius: 24, backgroundColor: C.soft, padding: 18, minHeight: 150 },
  tileIcon: { width: 58, height: 58, borderRadius: 29, backgroundColor: C.card, alignItems: 'center', justifyContent: 'center', marginBottom: 14 },
  tileTitle: { fontSize: 16.5, fontWeight: '500', color: C.text },
  tileText: { fontSize: 13.5, color: C.muted, marginTop: 2 },
  quick: { flex: 1, minHeight: 48, borderRadius: 24, borderWidth: 1, borderColor: C.border, backgroundColor: C.card, alignItems: 'center', justifyContent: 'center', paddingHorizontal: 6 },
  quickText: { fontSize: 14, fontWeight: '500', color: C.text, textAlign: 'center' },
  tagAmber: { color: C.amberDark, fontSize: 11, fontWeight: '900', letterSpacing: 1, marginTop: 4 },
  routeBox: { backgroundColor: C.card, borderRadius: 18, padding: 10, borderWidth: 1, borderColor: C.border, marginBottom: 14 },
  routeLabel: { fontSize: 12, fontWeight: '700', color: C.text, flex: 1 },
  mapGate: { fontSize: 12, fontWeight: '900', letterSpacing: 1, color: C.muted },
  bayGrid: { flexDirection: 'row', flexWrap: 'wrap', gap: 8 },
  bay: { width: '23%', height: 58, borderRadius: 12, borderWidth: 1.5, borderColor: C.muted, alignItems: 'center', justifyContent: 'center' },
  bayCode: { fontSize: 13, fontWeight: '900' },
  baySub: { fontSize: 10 },
  legend: { flexDirection: 'row', flexWrap: 'wrap', gap: 12, marginTop: 12 },
  ageTag: { fontSize: 10, fontWeight: '900', paddingHorizontal: 8, paddingVertical: 4, borderRadius: 8, overflow: 'hidden' },
  amberBtn: { minHeight: 50, borderRadius: 25, backgroundColor: C.amber, alignItems: 'center', justifyContent: 'center' },
  amberBtnText: { color: C.navy, fontWeight: '900', fontSize: 14 },
  star: { fontSize: 40 },
  stars: { fontSize: 28, color: C.amber, marginVertical: 4 },
  input: { backgroundColor: C.inputBg, borderWidth: 1, borderColor: C.inputBorder, borderRadius: 12, paddingHorizontal: 12, paddingVertical: 10, fontSize: 15, color: C.text },
}));
