import React, { useEffect, useRef, useState } from 'react';
import { Alert, Image, Linking, Pressable, Text, View } from 'react-native';
import * as Location from 'expo-location';
import { get, post } from '../../api/client';
import { useApp } from '../../context';
import {
  Badge, Banner, Button, C, Card, Field, FormModal, H2, LoadState, Muted, P, Row, Screen, Tabs, confirm, money, useLoad,
} from '../../ui/kit';
import { PhotoField } from '../../ui/photo';
import { SignatureField } from '../../ui/signature';
import AsyncStorage from '@react-native-async-storage/async-storage';
import { Ring, SlideToConfirm, Stat, buzz } from '../../ui/fx';

export default function DriverHome() {
  const { t, session } = useApp();
  // Fleet-company drivers never see open jobs: their manager assigns trips.
  const companyDriver = (session.user || {}).driver_mode === 'COMMERCIAL_3PL';
  const tabs = [{ key: 'trip', label: t('trip'), render: () => <TripTab /> }];
  if (!companyDriver) tabs.push({ key: 'jobs', label: t('jobs'), render: () => <JobsTab /> });
  tabs.push({ key: 'earn', label: 'Earnings', render: () => <EarningsTab /> });
  tabs.push({ key: 'me', label: t('profile'), render: () => <MeTab /> });
  return <Tabs dark tabs={tabs} />;
}

/** Sends the phone's location while the trip is on the road and this screen is open. */
function useTripGps(orderId, active) {
  const [state, setState] = useState('off'); // off | on | denied
  const lastSent = useRef(0);
  useEffect(() => {
    let sub = null;
    let cancelled = false;
    (async () => {
      if (!active || !orderId) { setState('off'); return; }
      const perm = await Location.requestForegroundPermissionsAsync();
      if (!perm.granted) { setState('denied'); return; }
      if (cancelled) return;
      setState('on');
      sub = await Location.watchPositionAsync(
        { accuracy: Location.Accuracy.Balanced, timeInterval: 15000, distanceInterval: 30 },
        (loc) => {
          const now = Date.now();
          if (now - lastSent.current < 15000) return;
          lastSent.current = now;
          post(`/api/fleet/driver/trips/${orderId}/location`, {
            latitude: loc.coords.latitude, longitude: loc.coords.longitude, heading: loc.coords.heading || 0,
          }).catch(() => {});
        },
      );
    })();
    return () => { cancelled = true; if (sub) sub.remove(); };
  }, [orderId, active]);
  return state;
}

/** Streak, trips and today's earnings against the driver's own goal. */
function DriverScores({ refreshKey }) {
  const q = useLoad(() => get('/api/app/driver/scores'), [refreshKey]);
  const [goal, setGoal] = useState(3000);
  const [edit, setEdit] = useState(false);
  useEffect(() => { AsyncStorage.getItem('driver_goal_npr').then((v) => { if (Number(v) > 0) setGoal(Number(v)); }).catch(() => {}); }, []);
  const d = q.data;
  if (!d) return null;
  const earned = Number(d.earned_today_npr || 0);
  const pct = Math.min(100, Math.round((100 * earned) / Math.max(1, goal)));
  return (
    <Card>
      <View style={{ flexDirection: 'row', alignItems: 'center', gap: 14 }}>
        <Pressable onPress={() => setEdit(true)} accessibilityLabel="Change daily goal">
          <Ring size={84} stroke={9} pct={pct} color={pct >= 100 ? '#22c55e' : '#f59e0b'}>
            <Text style={{ fontSize: 13, fontWeight: '900', color: C.text }}>{earned.toLocaleString('en-IN')}</Text>
            <Text style={{ fontSize: 9, color: C.muted }}>of {goal.toLocaleString('en-IN')}</Text>
          </Ring>
        </Pressable>
        <View style={{ flex: 1 }}>
          <P style={{ fontWeight: '900' }}>{pct >= 100 ? 'Goal reached today!' : "Today's earnings"}</P>
          <Muted>{d.delivered_today} deliveries today. Tap the ring to change your goal.</Muted>
          {d.next_badge ? <Muted style={{ marginTop: 4 }}>Next badge: {d.next_badge.label} ({d.to_next_badge} to go)</Muted> : <Muted style={{ marginTop: 4 }}>All badges earned!</Muted>}
        </View>
      </View>
      <View style={{ flexDirection: 'row', gap: 8, marginTop: 12 }}>
        <Stat value={`${d.streak_days}`} label="days in a row" />
        <Stat value={`${d.trips_month}`} label="trips this month" />
        <Stat value={d.rating_avg ? `★ ${d.rating_avg}` : '-'} label={d.ratings_count ? `${d.ratings_count} rating${d.ratings_count > 1 ? 's' : ''}` : 'no ratings yet'} />
        <Stat value={`${d.completion_percent}%`} label="trips completed" />
      </View>
      <View style={{ flexDirection: 'row', flexWrap: 'wrap', gap: 6, marginTop: 10 }}>
        {d.badges.filter((b) => b.earned).map((b) => <Badge key={b.at} text={b.label} />)}
      </View>
      {(d.recent_comments || []).slice(0, 2).map((c, i) => (
        <Muted key={i} style={{ marginTop: 6 }}>{'★'.repeat(c.stars)} “{c.note}”</Muted>
      ))}
      <FormModal
        visible={edit} title="Daily earnings goal" submitLabel="Save"
        fields={[{ key: 'goal', label: 'Goal for one day (Rs)', keyboardType: 'number-pad', default: goal }]}
        onClose={() => setEdit(false)}
        onSubmit={async (v) => {
          const n = parseInt(v.goal, 10);
          if (!(n > 0)) throw new Error('Enter an amount in rupees.');
          setGoal(n); await AsyncStorage.setItem('driver_goal_npr', String(n)); setEdit(false);
        }}
      />
    </Card>
  );
}

function TripTab() {
  const { t } = useApp();
  const [scoreKey, setScoreKey] = useState(0);
  const q = useLoad(() => get('/api/fleet/driver/active-trip'));
  const trip = q.data && q.data.trip;
  const st = trip ? String(trip.status).toUpperCase() : '';
  const onRoad = ['IN_TRANSIT', 'PICKUP_IN_PROGRESS'].includes(st);
  const gps = useTripGps(trip && trip.id, onRoad);
  const [otp, setOtp] = useState('');
  const [photo, setPhoto] = useState('');
  const [sign, setSign] = useState('');
  const [remarks, setRemarks] = useState('');
  const [busy, setBusy] = useState(false);

  async function act(fn) {
    setBusy(true);
    try {
      const r = await fn();
      buzz(60);
      if (r && r.message) Alert.alert('Done', r.message);
      q.reload(); setScoreKey((k) => k + 1);
    } catch (e) { Alert.alert('Could not complete', e.message); } finally { setBusy(false); }
  }

  if (!trip) {
    return (
      <Screen onRefresh={() => { q.reload(); setScoreKey((k) => k + 1); }} refreshing={q.loading}>
        <DriverScores refreshKey={scoreKey} />
        <LoadState q={q} />
        {!q.loading && !q.error && <Banner kind="info">No active trip. Check the Jobs tab, or wait for your manager to assign one.</Banner>}
      </Screen>
    );
  }

  const stops = trip.stops || [];
  const maps = (lat, lng, addr) => Linking.openURL(lat && lng
    ? `https://www.google.com/maps/dir/?api=1&destination=${lat},${lng}`
    : `https://www.google.com/maps/search/?api=1&query=${encodeURIComponent(addr || '')}`);

  return (
    <Screen onRefresh={() => { q.reload(); setScoreKey((k) => k + 1); }} refreshing={q.loading}>
      <DriverScores refreshKey={scoreKey} />
      <Card>
        <View style={{ flexDirection: 'row', justifyContent: 'space-between' }}>
          <H2>{trip.order_number}</H2>
          <Badge text={trip.status} />
        </View>
        <Row label="Goods" value={`${trip.cargo_description || '-'} (${trip.cargo_weight_kg || '-'} kg)`} />
        <Row label="Vehicle" value={trip.vehicle ? `${trip.vehicle.plate} · ${trip.vehicle.model}` : '-'} />
        <Row label="Fare" value={money(trip.agreed_fare_npr)} strong />
        {trip.reassignment_notice ? <Banner kind="warn">{trip.reassignment_notice}</Banner> : null}
      </Card>

      <Banner kind={trip.prepaid_to_kwdc || trip.client_payment_status === 'SUBMITTED' ? 'ok' : 'warn'}>{trip.payment_note}</Banner>
      {trip.can_mark_cash && (
        <Button kind="amber" title={`Cash collected (${money(trip.cash_to_collect_npr)})`} loading={busy} onPress={async () => {
          if (await confirm('Cash received?', `Did you receive ${money(trip.cash_to_collect_npr)} in cash?`)) act(() => post(`/api/fleet/driver/trips/${trip.id}/cash-collected`));
        }} style={{ marginBottom: 12 }} />
      )}

      {(trip.gate_passes || []).filter((g) => g.qr_image).map((g) => (
        <Card key={g.id} style={{ alignItems: 'center' }}>
          <H2>Warehouse gate pass</H2>
          <Muted style={{ textAlign: 'center' }}>{g.pass_type === 'INWARD' ? 'Delivering into' : 'Collecting from'} {g.warehouse_title}. Show this QR to the in-charge at the gate.</Muted>
          <View style={{ backgroundColor: '#fff', padding: 10, borderRadius: 12, marginTop: 8 }}>
            <Image source={{ uri: g.qr_image }} style={{ width: 220, height: 220 }} />
          </View>
          <Text style={{ fontWeight: '900', fontSize: 18, marginTop: 6, color: '#f59e0b' }}>{g.pass_token}</Text>
        </Card>
      ))}

      <Card>
        <H2>Pickup</H2>
        <P>{trip.pickup_address}</P>
        <Button small kind="light" title="Navigate to pickup" onPress={() => maps(trip.pickup_lat, trip.pickup_lng, trip.pickup_address)} />
      </Card>
      {stops.map((s) => (
        <Card key={s.id || s.stop_sequence}>
          <View style={{ flexDirection: 'row', justifyContent: 'space-between' }}>
            <H2>Drop {s.stop_sequence || ''}</H2>
            {s.is_completed ? <Badge text="DELIVERED" /> : null}
          </View>
          <P>{s.destination_address}</P>
          <Row label="Receiver" value={`${s.consignee_name || '-'} ${s.consignee_phone || ''}`} />
          <View style={{ flexDirection: 'row', gap: 8, flexWrap: 'wrap' }}>
            <Button small kind="light" title="Navigate" onPress={() => maps(s.dest_lat, s.dest_lng, s.destination_address)} />
            {s.consignee_phone ? <Button small kind="light" title="Call" onPress={() => Linking.openURL(`tel:${s.consignee_phone}`)} /> : null}
            {stops.length > 1 && !s.is_completed && onRoad ? (
              <Button small title="Drop done" onPress={() => act(() => post(`/api/fleet/driver/trips/${trip.id}/stops/${s.id}/complete`))} />
            ) : null}
          </View>
        </Card>
      ))}

      {st === 'ASSIGNED' && (
        <SlideToConfirm label={t('loaded')} disabled={busy} onConfirm={() => act(() => post(`/api/fleet/driver/trips/${trip.id}/start`))} />
      )}

      {onRoad && (
        <>
          <Muted style={{ textAlign: 'center', marginBottom: 8 }}>
            {gps === 'on' ? 'Live location is shared with the client while this trip is on the road.'
              : gps === 'denied' ? 'Location is off — the client cannot track the truck. Allow location in phone settings.' : ''}
          </Muted>
          <Card>
            <H2>Finish delivery</H2>
            {trip.delivery_code_required ? (
              <Field label="Delivery code (ask the receiver)" value={otp} onChangeText={setOtp} keyboardType="number-pad" maxLength={6} hint="The client gave this code to the receiver. You do not get it." />
            ) : null}
            <PhotoField label="Proof of delivery photo" value={photo} onChange={setPhoto} category="DELIVERY_PROOF" />
            <SignatureField value={sign} onChange={setSign} />
            <Field label="Receiver name / remarks (optional)" value={remarks} onChangeText={setRemarks} />
            <SlideToConfirm label={t('delivered')} disabled={busy} onConfirm={() => {
              if (trip.delivery_code_required && !otp.trim()) return Alert.alert('Delivery code', 'Ask the receiver for the delivery code.');
              return act(async () => {
                const r = await post(`/api/fleet/driver/trips/${trip.id}/complete`, {
                  delivery_otp: otp.trim() || undefined, proof_photo_url: photo || undefined, signature_url: sign || undefined,
                  consignee_remarks: remarks.trim() || undefined,
                });
                setOtp(''); setPhoto(''); setSign(''); setRemarks('');
                return r;
              });
            }} />
          </Card>
        </>
      )}
    </Screen>
  );
}

const VEHICLE_NAME = {
  TWO_WHEELER: 'bike', THREE_WHEELER: 'tempo', MINI_TRUCK: 'mini truck', MEDIUM_PICKUP: 'pickup',
  SIX_WHEELER: '6-wheeler', TEN_WHEELER: '10-wheeler', CONTAINER_TRAILER: 'container truck',
};

function JobsTab() {
  const q = useLoad(() => get('/api/fleet/driver/available-jobs'));
  const [counter, setCounter] = useState(null);
  const d = q.data || {};
  const jobs = d.jobs || [];
  async function act(fn) {
    try { const r = await fn(); Alert.alert('Done', r.message || 'Saved.'); q.reload(); } catch (e) { Alert.alert('Could not complete', e.message); }
  }
  useEffect(() => { const id = setInterval(() => q.reload(), 30000); return () => clearInterval(id); }, []); // eslint-disable-line react-hooks/exhaustive-deps
  const vehicle = VEHICLE_NAME[d.vehicle_category] || '';
  const others = (d.other_open || []).filter((o) => o.count > 0);
  return (
    <Screen onRefresh={q.reload} refreshing={q.loading}>
      {d.kyc_required ? <Banner kind="warn">{d.message || 'KTM-WDC is checking your papers. You will see jobs here once they are approved.'}</Banner> : null}
      {!d.kyc_required && vehicle ? <Muted style={{ marginBottom: 8 }}>Jobs for your {vehicle} (and one size smaller). New jobs appear here by themselves.</Muted> : null}
      <LoadState q={q} empty={!jobs.length && !d.kyc_required} emptyText="No open jobs for your vehicle right now. Pull down to refresh." />
      {!jobs.length && others.length ? (
        <Card>
          <P style={{ fontWeight: '800' }}>Open jobs for other vehicles</P>
          <Muted style={{ marginBottom: 6 }}>You only see jobs your vehicle can carry.</Muted>
          {others.map((o) => <Row key={o.vehicle_category} label={o.label} value={`${o.count} job${o.count > 1 ? 's' : ''}`} />)}
        </Card>
      ) : null}
      {d.skipped_count ? (
        <Button small kind="ghost" title={`Show ${d.skipped_count} skipped job${d.skipped_count > 1 ? 's' : ''} again`}
          onPress={() => act(() => post('/api/fleet/driver/jobs/unskip-all'))} />
      ) : null}
      {jobs.map((j) => (
        <Card key={j.id || j.order_id}>
          <View style={{ flexDirection: 'row', justifyContent: 'space-between', alignItems: 'center' }}>
            <P style={{ fontWeight: '800' }}>{j.order_number}</P>
            {j.exact_vehicle === false ? <Badge text={`${VEHICLE_NAME[j.required_vehicle_category] || 'Small'} job`} /> : null}
          </View>
          <Muted numberOfLines={2}>{j.pickup_address} → {j.delivery_address}</Muted>
          <Row label="Goods" value={`${j.cargo_description || '-'} ${j.cargo_weight_kg ? `(${j.cargo_weight_kg} kg)` : ''}`} />
          <Row label="Distance" value={j.total_distance_km ? `${j.total_distance_km} km` : '-'} />
          <Row label="Fare" value={money(j.client_offered_fare_npr || j.agreed_fare_npr || j.benchmark_fare_npr)} strong />
          <Row label="You keep" value={money(j.net_retained_npr)} />
          {j.offered_to_me ? <Banner kind="warn">The client picked your vehicle at your price. Accept within {Math.ceil((j.offer_seconds_left || 0) / 60)} min.</Banner> : null}
          {j.my_counter_offer ? <Banner kind="info">Your offer is waiting for the client.</Banner> : (
            <View style={{ flexDirection: 'row', gap: 8 }}>
              <Button small kind="green" title="Accept" style={{ flex: 1 }} onPress={async () => {
                if (await confirm('Accept job?', j.order_number)) act(() => post(`/api/fleet/driver/jobs/${j.id || j.order_id}/accept`));
              }} />
              {j.can_bid !== false && j.can_counter_offer !== false && <Button small kind="light" title="Offer fare" style={{ flex: 1 }} onPress={() => setCounter(j)} />}
              <Button small kind="light" title={j.offered_to_me ? 'Decline' : 'Skip'} style={{ flex: 1 }} onPress={() => act(() => post(`/api/fleet/driver/jobs/${j.id || j.order_id}/decline`))} />
            </View>
          )}
        </Card>
      ))}
      <FormModal
        visible={!!counter}
        title={`Offer a fare — ${counter ? counter.order_number : ''}`}
        fields={[
          { key: 'fare', label: 'Your fare (Rs.)', keyboardType: 'numeric', default: counter ? (counter.client_offered_fare_npr || '') : '' },
          { key: 'note', label: 'Note (optional)' },
        ]}
        submitLabel="Send offer"
        onClose={() => setCounter(null)}
        onSubmit={async (v) => {
          const fare = parseFloat(v.fare);
          if (!fare) throw new Error('Enter a fare.');
          const r = await post(`/api/fleet/driver/jobs/${counter.id || counter.order_id}/counter-offer`, { offered_fare_npr: fare, counter_note: v.note || undefined });
          Alert.alert('Sent', r.message || 'Offer sent to the client.');
          setCounter(null);
          q.reload();
        }}
      />
    </Screen>
  );
}

/* D1: trip history and earnings. Independent drivers also see the KTM-WDC fee they owe for cash trips. */
function EarningsTab() {
  const q = useLoad(() => get('/api/fleet/driver/earnings'));
  const [settle, setSettle] = useState(false);
  const d = q.data || {};
  const trips = d.trips || [];
  return (
    <Screen onRefresh={q.reload} refreshing={q.loading}>
      <LoadState q={q} />
      <Card>
        <Row label="Trips delivered" value={d.trips_count || 0} />
        <Row label="Total fares" value={money(d.total_fares_npr)} />
        {d.is_independent ? <Row label="You keep" value={money(d.you_keep_npr)} strong /> : null}
        {d.is_independent ? <Row label="KTM-WDC fee due" value={money(d.commission_due_npr)} /> : null}
      </Card>
      {d.is_independent && Number(d.commission_due_npr) > 0 ? (
        <Button kind="amber" title="I have paid the KTM-WDC fee" onPress={() => setSettle(true)} style={{ marginBottom: 12 }} />
      ) : null}
      {!d.is_independent && !q.loading ? <Muted style={{ marginBottom: 8 }}>Your fleet company pays you and settles fees with KTM-WDC.</Muted> : null}
      {trips.map((tr) => (
        <Card key={tr.id}>
          <View style={{ flexDirection: 'row', justifyContent: 'space-between' }}>
            <P style={{ fontWeight: '800' }}>{tr.order_number}</P>
            <Muted>{tr.date}</Muted>
          </View>
          <Muted numberOfLines={1}>{tr.route}</Muted>
          <Row label="Fare" value={money(tr.fare_npr)} strong />
          <Row label="Payment" value={tr.payment} />
          {d.is_independent ? <Row label="KTM-WDC fee" value={`${money(tr.kwdc_fee_npr)} · ${tr.commission}`} /> : null}
        </Card>
      ))}
      {!trips.length && !q.loading ? <Muted>No delivered trips yet.</Muted> : null}
      <FormModal
        visible={settle}
        title="KTM-WDC fee paid"
        note={`Amount due: ${money(d.commission_due_npr)}. Pay to the KTM-WDC bank account, then type the bank / eSewa / Khalti reference. KTM-WDC checks it.`}
        fields={[{ key: 'ref', label: 'Payment reference', autoCapitalize: 'characters' }]}
        submitLabel="Send"
        onClose={() => setSettle(false)}
        onSubmit={async (v) => {
          if (String(v.ref || '').trim().length < 4) throw new Error('Enter the payment reference.');
          const r = await post('/api/fleet/driver/commission/settle', { payment_ref: v.ref.trim(), payment_method: 'BANK_TRANSFER' });
          Alert.alert('Sent', r.message || 'KTM-WDC will check it.');
          setSettle(false);
          q.reload();
        }}
      />
    </Screen>
  );
}

function MeTab() {
  const { push, t, session } = useApp();
  const u = session.user || {};
  return (
    <Screen>
      <Card>
        <H2>{u.full_name}</H2>
        <Row label="Mobile" value={u.phone_number} />
        <Row label="Licence" value={u.license_number} />
        <Row label="Vehicle" value={u.assigned_vehicle_plate || 'Not assigned'} />
        <Row label="Company" value={u.fleet_company_name} />
      </Card>
      {u.driver_mode !== 'COMMERCIAL_3PL' ? <Button kind="amber" title="My prices" onPress={() => push('RateCards', { title: 'My prices' })} style={{ marginBottom: 10 }} /> : null}
      <Button kind="light" title={t('profile')} onPress={() => push('Profile', { title: t('profile') })} />
    </Screen>
  );
}
