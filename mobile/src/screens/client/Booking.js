import React, { useState } from 'react';
import { Alert, Linking, Pressable, View } from 'react-native';
import { Text } from '../../ui/text';
import { post } from '../../api/client';
import { useApp } from '../../context';
import {
  Badge, Banner, Button, C, Card, Choice, Field, H2, Muted, Row, Screen, Section, money, tr,
} from '../../ui/kit';
import { PhotoStrip, VideoRows, photoLinks } from '../../ui/gallery';
import { KycCard } from '../owner/OwnerToday';
import { WaysToLease } from './ClientHome';
import { LeaseLength, pickOf } from '../../ui/lease';
import { UNIT_LABEL, UNIT_QUESTION, n, spaceText } from '../../ui/space';

function num(v) {
  const x = parseFloat(String(v || '').replace(/,/g, ''));
  return Number.isFinite(x) ? x : undefined;
}

export const saveWarehouse = (id, saved, plan) => post('/api/warehouses/saved', { warehouse_id: id, saved, ...plan });

/** The star that keeps a warehouse in the client's favourites. */
export function FavStar({ w, onChanged }) {
  const [on, setOn] = useState(!!w.saved);
  React.useEffect(() => setOn(!!w.saved), [w.saved]);
  async function press() {
    const next = !on;
    setOn(next);
    try {
      await saveWarehouse(w.id, next);
      if (onChanged) onChanged(next);
    } catch (e) { setOn(!next); Alert.alert('Could not save', e.message); }
  }
  return (
    <Pressable onPress={press} hitSlop={8} accessibilityRole="button" accessibilityState={{ selected: on }} accessibilityLabel={tr(on ? 'Remove from favourites' : 'Add to favourites')}
      style={{ width: 40, height: 40, borderRadius: 20, alignItems: 'center', justifyContent: 'center', borderWidth: 1, borderColor: C.border, backgroundColor: C.card }}>
      <Text style={{ fontSize: 20, lineHeight: 24, color: on ? C.amber : C.muted }}>{on ? '★' : '☆'}</Text>
    </Pressable>
  );
}

/* ---------------- One warehouse: look, then choose the space ---------------- */
export function WarehouseDetail({ warehouse: w, onChanged }) {
  const { push, pop, openTab, session } = useApp();
  const whole = !w.uses_bays && w.is_shared === false;       // not shared: one client leases all of it
  const plan = w.saved_plan || {};                            // what they had chosen when they put it off for later
  const ways = w.uses_bays ? w.offers || [] : [{ unit: 'AREA', price: Number(w.monthly_rate_per_sqft || 0), free: Number(w.available_sqft || 0) }];
  const first = ways.find((o) => o.unit === plan.lease_unit) || ways.find((o) => o.unit === 'PLACE') || ways[0];
  const [unit, setUnit] = useState((first || {}).unit);
  const [size, setSize] = useState(first && first.unit === plan.lease_unit && plan.amount ? String(plan.amount) : '');
  const [time, setTime] = useState({ type: plan.booking_duration_type || 'MONTHLY', value: plan.duration_value || 3 });
  const [use, setUse] = useState(plan.use || '');
  const [busy, setBusy] = useState(false);
  const way = ways.find((o) => o.unit === unit);
  const noSize = whole || unit === 'BUILDING';
  const byArea = unit === 'AREA';
  const amount = byArea ? num(size) : parseInt(num(size), 10);

  async function next() {
    if (!noSize && !(amount > 0)) return Alert.alert('Space needed', byArea ? 'Enter how many square feet you need.' : 'Enter how many you need.');
    if (!noSize && amount > way.free) return Alert.alert('Not enough space', `Only ${n(way.free)} free here.`);
    const t = pickOf(time, w.lease_options);
    if (t.type === 'OTHER') return askOther(t.text, amount);
    const months = t.type === 'MONTHLY' ? t.value : t.type === 'YEARLY' ? t.value * 12 : 1;
    const body = {
      warehouse_id: w.id, lease_unit: unit, requested_sqft: byArea && !noSize ? amount : 0, unit_count: byArea || noSize ? undefined : amount,
      booking_duration_type: t.type, duration_value: t.value, duration_months: months, client_intended_use: use.trim() || undefined,
    };
    setBusy(true);
    try {
      const quote = await post('/api/warehouses/book/quote', body);
      push('BookingReview', { title: 'What you will pay', quote, body, onChanged });
    } catch (e) { Alert.alert('Could not work out the price', e.message); } finally { setBusy(false); }
  }

  /** A length that is not on the list: KTM-WDC gets the wish and calls the client. */
  async function askOther(text, amount) {
    if (!(text || '').trim()) return Alert.alert('Please specify', 'Please write how long you need it.');
    setBusy(true);
    try {
      const count = !noSize && !byArea;
      await post('/api/warehouses/schedule-requests', {
        lease_unit: count ? unit : 'AREA', unit_count: count ? amount : undefined, required_sqft: count ? 0 : noSize ? Number(w.total_sqft || 100) : amount,
        location_preference: String(w.title).slice(0, 200), duration_type: 'YEARLY', duration_value: 3, goods_type: use.trim() || 'Goods',
        notes: `Length wanted: ${text.trim()}. Please contact me.`,
      });
      pop();
      Alert.alert('Thank you', 'KTM-WDC will contact you.');
    } catch (e) { Alert.alert('Could not send', e.message); } finally { setBusy(false); }
  }

  let booking;
  if (w.my_lease) {
    booking = (
      <Section title="Your lease here">
        <Card>
          <Badge text="LEASED_BY_YOU" />
          <Row label="Space" value={spaceText(w.my_lease)} />
          <Row label="Lease" value={`${w.my_lease.lease_start_date || '-'} → ${w.my_lease.lease_end_date || '-'}`} strong />
          <Muted>To add more space or renew, use My space → Extend / change space.</Muted>
          <Button title="Open my lease" onPress={() => { pop(); openTab('space'); }} />
        </Card>
      </Section>
    );
  } else if (w.sla_hold_by_me) {
    booking = (
      <View>
        <Banner kind="info">You have booked this warehouse. It is held for you for 2 hours; pay in My space.</Banner>
        <Button title="Open my booking" onPress={() => { pop(); openTab('space'); }} />
      </View>
    );
  } else if (w.sla_hold_active) {
    booking = <Banner kind="warn">Another client is booking this warehouse now. If they do not pay within 2 hours, it is free again. Press the star to find it quickly.</Banner>;
  } else if (w.is_full || !way) {
    booking = <Banner kind="warn">Nothing is free here right now. Try another warehouse, or use Menu → Ask us to find space.</Banner>;
  } else if (session.user.kyc_status !== 'VERIFIED') {
    booking = <KycCard status={session.user.kyc_status || 'PENDING_SUBMISSION'} why="You can look at all warehouses. To book one, KTM-WDC must approve your KYC first." />;
  } else {
    booking = (
      <Section title="Lease this space">
        <Card>
          {ways.length > 1 ? (
            <Choice label="What do you want to lease?" value={unit} onChange={(v) => { setUnit(v); setSize(''); }} options={ways.map((o) => ({ value: o.unit, label: UNIT_LABEL[o.unit] }))} />
          ) : null}
          {whole ? <Banner kind="info">This warehouse is not shared. You lease all of it, and no other client stores there.</Banner> : null}
          {noSize ? null : <Field label={UNIT_QUESTION[unit]} value={size} onChangeText={setSize} keyboardType={byArea ? 'numeric' : 'number-pad'} />}
          {unit === 'PLACE' ? <Muted style={{ marginBottom: 12 }}>One pallet place holds one pallet on a rack or on the floor.</Muted> : null}
          <LeaseLength options={w.lease_options} value={time} onChange={setTime} unitPrice={byArea ? undefined : way.price} />
          <Field label="What will you store? (optional)" value={use} onChangeText={setUse} />
          <Button title={time.type === 'OTHER' ? 'Ask KTM-WDC to contact me' : 'Next: see all payments'} onPress={next} loading={busy} />
        </Card>
      </Section>
    );
  }

  return (
    <Screen>
      <PhotoStrip urls={photoLinks(w)} height={210} style={{ marginBottom: 10 }} />
      <View style={{ flexDirection: 'row', alignItems: 'center', gap: 10 }}>
        <H2 style={{ flex: 1 }}>{w.title}</H2>
        <FavStar w={w} onChanged={onChanged} />
      </View>
      <Muted>{[w.neighborhood_landmark, w.municipality, w.district].filter(Boolean).join(', ')}</Muted>
      <Card style={{ marginTop: 10 }}>
        <Row label="Type" value={String(w.space_type || '').replace(/_/g, ' ')} />
        <WaysToLease w={w} />
        <Row label="Ceiling" value={w.ceiling_height_ft ? `${w.ceiling_height_ft} ft` : '-'} />
        <Row label="Road access" value={w.road_access_ft || w.road_access_width_ft ? `${w.road_access_ft || w.road_access_width_ft} ft` : '-'} />
        <Row label="CCTV / 3-phase / Cold" value={[w.has_cctv ? 'CCTV' : null, w.has_three_phase_power ? '3-phase' : null, w.has_cold_storage ? 'Cold' : null].filter(Boolean).join(' · ') || '-'} />
        {w.latitude && w.longitude ? (
          <Button small kind="ghost" title="Open in Google Maps" onPress={() => Linking.openURL(`https://www.google.com/maps/search/?api=1&query=${w.latitude},${w.longitude}`)} />
        ) : null}
      </Card>
      {(w.video_urls || []).length ? <Section title="Videos"><VideoRows urls={w.video_urls} /></Section> : null}
      {booking}
    </Screen>
  );
}

/* ---------------- Last page: every payment, then book or come back later ---------------- */
export function BookingReview({ quote: q, body, onChanged }) {
  const { pop, openTab } = useApp();
  const [agree, setAgree] = useState(false);
  const [busy, setBusy] = useState('');

  async function proceed() {
    if (!agree) return Alert.alert('Terms', 'Please accept the KTM-WDC storage terms.');
    setBusy('book');
    try {
      const d = await post('/api/warehouses/book', { ...body, accepted_terms: true, terms_accepted: true });
      if (onChanged) onChanged();
      pop();
      pop();
      openTab('space');
      Alert.alert('The space is held for you', d.message || 'Pay within 2 hours and KTM-WDC confirms it.');
    } catch (e) { Alert.alert('Could not book', e.message); } finally { setBusy(''); }
  }

  async function later() {
    setBusy('later');
    try {
      await saveWarehouse(body.warehouse_id, true, {
        lease_unit: body.lease_unit, amount: body.unit_count || body.requested_sqft || undefined,
        booking_duration_type: body.booking_duration_type, duration_value: body.duration_value, use: (body.client_intended_use || '').slice(0, 200) || undefined,
      });
      if (onChanged) onChanged();
      pop();
      pop();
      Alert.alert('Saved for later', 'You find it with what you chose under Find space → Favourites. Nothing is booked.');
    } catch (e) { Alert.alert('Could not save', e.message); } finally { setBusy(''); }
  }

  return (
    <Screen>
      <Card>
        <H2>{q.warehouse_title}</H2>
        <Row label="Space" value={q.space_text} />
        {q.is_shared ? null : <Muted>The whole warehouse, only for you</Muted>}
        <Row label="Price" value={q.price_text} />
        <Row label="For" value={q.duration_text} />
      </Card>
      <Section title="Pay now">
        <Card>
          <Row label={['DAILY', 'WEEKLY'].includes(body.booking_duration_type) ? 'Rent, before VAT' : 'First month, before VAT'} value={money(q.rent_before_vat_npr)} />
          <Row label="VAT 13%" value={money(q.vat_13_percent_npr)} />
          {q.security_deposit_npr ? <Row label="Security deposit (you get it back)" value={money(q.security_deposit_npr)} /> : null}
          <Row label="Total now" value={money(q.pay_now_npr)} strong />
        </Card>
      </Section>
      <Section title="Later">
        <Card>
          {['DAILY', 'WEEKLY'].includes(body.booking_duration_type) ? null : <Row label="Rent every month after that" value={q.later_payments ? `${q.later_payments} × ${money(q.rent_npr)}` : 'Nothing more'} />}
          <Row label="Rent for the whole time, VAT included" value={money(q.total_rent_npr)} strong />
          <Muted>Stock insurance and any loading charge are separate. You see them before you pay them.</Muted>
        </Card>
      </Section>
      <Banner kind="info">If you proceed, the space is held for you for 2 hours. Pay in that time and KTM-WDC confirms it. If you come back later, nothing is held and another client may book it first.</Banner>
      <Pressable onPress={() => setAgree(!agree)} accessibilityRole="checkbox" accessibilityState={{ checked: agree }} style={{ flexDirection: 'row', alignItems: 'center', marginVertical: 10, minHeight: 44 }}>
        <View style={{ width: 24, height: 24, borderRadius: 6, borderWidth: 2, borderColor: C.primary, backgroundColor: agree ? C.primary : C.inputBg, marginRight: 10, alignItems: 'center', justifyContent: 'center' }}>
          {agree ? <Text style={{ color: C.primaryFg, fontWeight: '900', fontSize: 14 }}>✓</Text> : null}
        </View>
        <Text style={{ flex: 1, color: C.text }}>{tr('I accept the KTM-WDC storage terms and conditions.')}</Text>
      </Pressable>
      <Button title="Proceed with booking" onPress={proceed} loading={busy === 'book'} disabled={busy === 'later'} />
      <Button kind="light" title="I will come back later" onPress={later} loading={busy === 'later'} disabled={busy === 'book'} />
    </Screen>
  );
}
