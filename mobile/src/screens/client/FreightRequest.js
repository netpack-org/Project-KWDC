import React, { useState } from 'react';
import { Alert } from 'react-native';
import { post } from '../../api/client';
import { useApp } from '../../context';
import { Banner, Button, Card, H2, LoadState, Muted, P, Row, Screen, money, useLoad } from '../../ui/kit';

/**
 * The client says what they need, sees the estimated fare and sends the request.
 * Every matching owner and driver sees it; the first to accept gets the job. No picking, no bargaining.
 * booking: {order, loading_help, night, full_day, gate_pass_id}. closeForm: also leave the form under this page.
 */
export default function FreightRequest({ booking, onDone, closeForm }) {
  const { pop, push } = useApp();
  const [busy, setBusy] = useState(false);
  const { order, gate_pass_id, ...extras } = booking;
  const q = useLoad(() => post('/api/freight/estimate', {
    required_vehicle_category: order.required_vehicle_category, cargo_weight_kg: order.cargo_weight_kg,
    distance_km: order.estimated_distance_km, pickup_address: order.pickup_address, destination_address: order.destination_address,
    pickup_lat: order.pickup_lat, pickup_lng: order.pickup_lng, dest_lat: order.dest_lat, dest_lng: order.dest_lng, ...extras,
  }));
  const d = q.data;

  async function send() {
    setBusy(true);
    try {
      const r = await post('/api/freight/request', { order, ...extras, shown_fare_npr: d.estimated_fare_npr, gate_pass_id: gate_pass_id || undefined });
      if (onDone) onDone();
      pop();
      if (closeForm) pop();
      if (r.delivery_code) push('DeliveryCode', { title: 'Request sent', sent: r });      // the code comes first, large
      else Alert.alert('Request sent', r.message);
    } catch (e) {
      Alert.alert('Could not send', e.message);
      q.reload();
    } finally { setBusy(false); }
  }

  const more = [extras.loading_help && 'Loading help', extras.night && 'Night trip', extras.full_day && 'Full-day hire'].filter(Boolean);
  return (
    <Screen onRefresh={q.reload} refreshing={q.loading}>
      <LoadState q={q} />
      {d ? (
        <>
          <Card style={{ alignItems: 'center' }}>
            <Muted>Estimated fare</Muted>
            <P style={{ fontWeight: '900', fontSize: 32, lineHeight: 42 }}>{money(d.estimated_fare_npr)}</P>
            <Muted>No VAT on freight. Waiting time is extra.</Muted>
          </Card>
          <Card>
            <H2>Your request</H2>
            <Row label="Goods" value={order.cargo_description} />
            <Row label="Weight" value={`${d.cargo_weight_kg} kg`} />
            <Row label="Vehicle" value={d.vehicle_label} />
            <Row label="Distance" value={`${d.distance_km} km`} />
            <Row label="From" value={order.pickup_address} />
            <Row label="To" value={order.destination_address} />
            {more.map((x) => <Row key={x} label={x} value="✓" />)}
          </Card>
          <Card>
            <H2>Matching vehicles</H2>
            <Row label="Free now" value={String(d.free_now)} />
            <Row label="On trip" value={String(d.on_trip)} />
            {d.free_now ? null : <Muted>None is free this minute. Your request stays open until one is.</Muted>}
          </Card>
          <Banner kind="info">Owners and drivers with a matching vehicle see your request. The first to accept gets the job at this fare.</Banner>
          <Button kind="amber" title="Send request" onPress={send} loading={busy} />
          {gate_pass_id ? <Muted style={{ marginTop: 8 }}>Your gate pass is ready. The vehicle is added to it when someone accepts.</Muted> : null}
        </>
      ) : null}
    </Screen>
  );
}
