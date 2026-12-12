import React, { useState } from 'react';
import { Alert, View } from 'react-native';
import { get, post } from '../../api/client';
import { useApp } from '../../context';
import { Badge, Banner, Button, Card, Choice, LoadState, Muted, P, Row, Screen, money, useLoad } from '../../ui/kit';

const SORTS = [{ value: 'cheapest', label: 'Cheapest' }, { value: 'rating', label: 'Best rated' }, { value: 'nearest', label: 'Nearest' }];
const FUEL = { EV: 'Electric', PETROL: 'Petrol', DIESEL: 'Diesel', CNG: 'CNG' };

/**
 * The client sees vehicles that fit, each priced by its own owner, and picks one.
 * New booking: pass `booking` ({order, loading_help, night, full_day}). Picking again: pass `orderId`.
 */
export default function PickVehicle({ booking, orderId, onDone }) {
  const { pop } = useApp();
  const [sort, setSort] = useState('cheapest');
  const [busy, setBusy] = useState(null);
  const q = useLoad(() => (orderId
    ? get(`/api/freight/orders/${orderId}/options`, { sort })
    : post('/api/freight/quote', {
      required_vehicle_category: booking.order.required_vehicle_category, cargo_weight_kg: booking.order.cargo_weight_kg,
      distance_km: booking.order.estimated_distance_km, pickup_address: booking.order.pickup_address,
      destination_address: booking.order.destination_address, loading_help: booking.loading_help, night: booking.night,
      full_day: booking.full_day, sort,
    })), [sort]);
  const d = q.data || {};
  const opts = d.options || [];

  async function choose(o) {
    setBusy(o.vehicle_id);
    try {
      const r = orderId
        ? await post(`/api/freight/orders/${orderId}/choose-vehicle`, { vehicle_id: o.vehicle_id, sort })
        : await post('/api/freight/book', { vehicle_id: o.vehicle_id, sort, loading_help: booking.loading_help, night: booking.night, full_day: booking.full_day, order: booking.order, gate_pass_id: booking.gate_pass_id || undefined });
      Alert.alert('Booking sent', r.message);
      if (onDone) onDone();
      pop();
    } catch (e) {
      Alert.alert('Could not book', e.message);
      q.reload();
    } finally { setBusy(null); }
  }

  return (
    <Screen onRefresh={q.reload} refreshing={q.loading}>
      {d.distance_km ? <Muted style={{ marginBottom: 6 }}>Trip about {d.distance_km} km. Prices are set by each owner; waiting time is extra by the hour.</Muted> : null}
      <Choice label="Sort by" value={sort} onChange={setSort} options={SORTS} />
      <LoadState q={q} empty={!opts.length} emptyText="No free vehicle of this size right now. Try a bigger size or again a little later." />
      {opts.map((o, i) => (
        <Card key={o.vehicle_id} style={i === 0 ? { borderColor: '#f59e0b', borderWidth: 2 } : undefined}>
          <View style={{ flexDirection: 'row', justifyContent: 'space-between', alignItems: 'center' }}>
            <P style={{ fontWeight: '800', flex: 1 }}>{o.model_name}</P>
            <P style={{ fontWeight: '900', fontSize: 18 }}>{money(o.price_npr)}</P>
          </View>
          <Muted>{o.label} · {FUEL[o.fuel_type] || o.fuel_type}{o.capacity_kg ? ` · up to ${Math.round(o.capacity_kg)} kg` : ''} · ...{o.plate_hint}</Muted>
          <Row label={o.is_independent ? 'Driver-owner' : 'Company'} value={o.owner_name} />
          <Row label="Rating" value={o.rating ? `★ ${o.rating} (${o.ratings_count})` : 'New'} />
          {o.distance_to_pickup_km != null ? <Row label="Distance to pickup" value={`${o.distance_to_pickup_km} km`} /> : null}
          <Muted>{money(o.rate.min_fare_npr)} for the first {o.rate.min_km} km, then {money(o.rate.per_km_npr)}/km · waiting {money(o.rate.waiting_per_hour_npr)}/hour</Muted>
          {!o.exact_size ? <Badge text="BIGGER VEHICLE" /> : null}
          <Button small kind={i === 0 ? 'amber' : 'light'} title={`Book for ${money(o.price_npr)}`} loading={busy === o.vehicle_id} onPress={() => choose(o)} />
        </Card>
      ))}
      {opts.length ? <Banner kind="info">If they do not accept within 10 minutes, we ask the next vehicle at the same price or cheaper.</Banner> : null}
    </Screen>
  );
}
