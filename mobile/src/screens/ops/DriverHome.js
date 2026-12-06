import React, { useEffect, useRef, useState } from 'react';
import { Alert, Linking, View } from 'react-native';
import * as Location from 'expo-location';
import { get, post } from '../../api/client';
import { useApp } from '../../context';
import {
  Badge, Banner, Button, Card, Field, FormModal, H2, LoadState, Muted, P, Row, Screen, Tabs, confirm, money, useLoad,
} from '../../ui/kit';
import { PhotoField } from '../../ui/photo';

export default function DriverHome() {
  const { t } = useApp();
  return (
    <Tabs dark tabs={[
      { key: 'trip', label: t('trip'), render: () => <TripTab /> },
      { key: 'jobs', label: t('jobs'), render: () => <JobsTab /> },
      { key: 'me', label: t('profile'), render: () => <MeTab /> },
    ]} />
  );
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

function TripTab() {
  const q = useLoad(() => get('/api/fleet/driver/active-trip'));
  const trip = q.data && q.data.trip;
  const st = trip ? String(trip.status).toUpperCase() : '';
  const onRoad = ['IN_TRANSIT', 'PICKUP_IN_PROGRESS'].includes(st);
  const gps = useTripGps(trip && trip.id, onRoad);
  const [otp, setOtp] = useState('');
  const [photo, setPhoto] = useState('');
  const [remarks, setRemarks] = useState('');
  const [busy, setBusy] = useState(false);

  async function act(fn) {
    setBusy(true);
    try { const r = await fn(); if (r && r.message) Alert.alert('Done', r.message); q.reload(); } catch (e) { Alert.alert('Could not complete', e.message); } finally { setBusy(false); }
  }

  if (!trip) {
    return (
      <Screen onRefresh={q.reload} refreshing={q.loading}>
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
    <Screen onRefresh={q.reload} refreshing={q.loading}>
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
        <Button kind="green" title="Start trip (goods loaded)" loading={busy} onPress={() => act(() => post(`/api/fleet/driver/trips/${trip.id}/start`))} />
      )}

      {onRoad && (
        <>
          <Muted style={{ textAlign: 'center', marginBottom: 8 }}>
            {gps === 'on' ? 'Live location is shared with the client while this trip is on the road.'
              : gps === 'denied' ? 'Location is off — the client cannot track the truck. Allow location in phone settings.' : ''}
          </Muted>
          <Card>
            <H2>Finish delivery</H2>
            <Field label="Delivery code from the receiver" value={otp} onChangeText={setOtp} keyboardType="number-pad" maxLength={6} />
            <PhotoField label="Proof of delivery photo" value={photo} onChange={setPhoto} category="DELIVERY_PROOF" />
            <Field label="Remarks (optional)" value={remarks} onChangeText={setRemarks} />
            <Button kind="green" title="Delivered" loading={busy} onPress={() => {
              if (!otp.trim()) return Alert.alert('Delivery code', 'Ask the receiver for the delivery code.');
              act(async () => {
                const r = await post(`/api/fleet/driver/trips/${trip.id}/complete`, { delivery_otp: otp.trim(), proof_photo_url: photo || undefined, consignee_remarks: remarks.trim() || undefined });
                setOtp(''); setPhoto(''); setRemarks('');
                return r;
              });
            }} />
          </Card>
        </>
      )}
    </Screen>
  );
}

function JobsTab() {
  const q = useLoad(() => get('/api/fleet/driver/available-jobs'));
  const [counter, setCounter] = useState(null);
  const d = q.data || {};
  const jobs = d.jobs || [];
  async function act(fn) {
    try { const r = await fn(); Alert.alert('Done', r.message || 'Saved.'); q.reload(); } catch (e) { Alert.alert('Could not complete', e.message); }
  }
  return (
    <Screen onRefresh={q.reload} refreshing={q.loading}>
      {d.kyc_required ? <Banner kind="warn">{d.message || 'Your KYC must be verified before you can see jobs.'}</Banner> : null}
      <LoadState q={q} empty={!jobs.length && !d.kyc_required} emptyText="No open jobs near you right now. Pull down to refresh." />
      {jobs.map((j) => (
        <Card key={j.id || j.order_id}>
          <P style={{ fontWeight: '800' }}>{j.order_number}</P>
          <Muted numberOfLines={2}>{j.pickup_address} → {j.delivery_address}</Muted>
          <Row label="Goods" value={`${j.cargo_description || '-'} ${j.cargo_weight_kg ? `(${j.cargo_weight_kg} kg)` : ''}`} />
          <Row label="Distance" value={j.total_distance_km ? `${j.total_distance_km} km` : '-'} />
          <Row label="Fare" value={money(j.client_offered_fare_npr || j.agreed_fare_npr || j.benchmark_fare_npr)} strong />
          <Row label="You keep" value={money(j.net_retained_npr)} />
          {j.my_counter_offer ? <Banner kind="info">Your offer is waiting for the client.</Banner> : (
            <View style={{ flexDirection: 'row', gap: 8 }}>
              <Button small kind="green" title="Accept" style={{ flex: 1 }} onPress={async () => {
                if (await confirm('Accept job?', j.order_number)) act(() => post(`/api/fleet/driver/jobs/${j.id || j.order_id}/accept`));
              }} />
              {j.can_bid !== false && <Button small kind="light" title="Offer fare" style={{ flex: 1 }} onPress={() => setCounter(j)} />}
              <Button small kind="light" title="Skip" style={{ flex: 1 }} onPress={() => act(() => post(`/api/fleet/driver/jobs/${j.id || j.order_id}/decline`))} />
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
      <Button kind="light" title={t('profile')} onPress={() => push('Profile', { title: t('profile') })} />
    </Screen>
  );
}
