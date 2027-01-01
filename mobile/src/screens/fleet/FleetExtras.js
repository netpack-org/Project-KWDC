import React, { useState } from 'react';
import { Alert, View } from 'react-native';
import { get, post } from '../../api/client';
import { useApp } from '../../context';
import { Badge, Banner, Button, Card, Choice, H2, LoadState, Muted, P, Row, Screen, useLoad } from '../../ui/kit';
import { PointMap } from '../../ui/map';

/* F1: independent owner-driver vs fleet company */
export function FleetMode() {
  const { push, updateUser } = useApp();
  const q = useLoad(() => get('/api/fleet/operator-profile'));
  const fleet = useLoad(() => get('/api/fleet/my-fleet'));
  const [busy, setBusy] = useState(false);
  const p = q.data || {};
  const vehicles = (fleet.data && fleet.data.vehicles) || [];

  async function choose(mode) {
    setBusy(true);
    try {
      const d = await post('/api/fleet/operator-type', { operator_type: mode });
      await updateUser({ fleet_operator_type: mode });
      Alert.alert('Saved', d.message || 'Saved.');
      q.reload();
    } catch (e) { Alert.alert('Could not save', e.message); } finally { setBusy(false); }
  }

  return (
    <Screen onRefresh={q.reload} refreshing={q.loading}>
      <LoadState q={q} />
      <Card>
        <H2>How do you work?</H2>
        <Choice value={p.operator_type} onChange={choose} options={[
          { value: 'INDEPENDENT_OWNER', label: 'I drive my own vehicle' },
          { value: 'COMMERCIAL_3PL', label: 'Company with hired drivers' },
        ]} />
        <Muted>I drive my own vehicle: you get jobs on your phone in the Ops app and finish them yourself.</Muted>
        <Muted style={{ marginTop: 6 }}>Company: you accept jobs here and assign them to your drivers. Your drivers never see open jobs.</Muted>
        {busy ? <Muted>Saving…</Muted> : null}
      </Card>
      {p.operator_type === 'INDEPENDENT_OWNER' && p.needs_driver_kyc ? (
        <Card>
          <Banner kind="warn">You drive yourself, so add your own driving licence and citizenship (driver KYC).</Banner>
          <Button kind="amber" title="Add my driver details" onPress={() => push('NewDriver', { title: 'My driver details', vehicles, licenceTypes: (fleet.data || {}).licence_types, selfDriver: true, onCreated: q.reload })} />
        </Card>
      ) : null}
      {p.operator_type === 'INDEPENDENT_OWNER' && !p.needs_driver_kyc ? (
        <Banner kind="ok">Sign in to the KTM-WDC Ops app with your mobile number and driver PIN to take jobs.</Banner>
      ) : null}
    </Screen>
  );
}

/* F3: where are my vehicles? */
export function FleetMap() {
  const fleet = useLoad(() => get('/api/fleet/my-fleet'));
  const orders = useLoad(() => get('/api/fleet/dispatch-orders'));
  const vehicles = (fleet.data && fleet.data.vehicles) || [];
  const live = (orders.data || []).filter((o) => ['PICKUP_IN_PROGRESS', 'IN_TRANSIT'].includes(String(o.status).toUpperCase()));
  const [sel, setSel] = useState(null);
  const placed = vehicles.map((v) => {
    const trip = live.find((o) => o.vehicle_plate === v.license_plate);
    return { ...v, lat: trip ? trip.live_lat : v.current_lat, lng: trip ? trip.live_lng : v.current_lng, trip };
  });
  const cur = placed.find((v) => v.id === sel) || placed[0];
  const reload = () => { fleet.reload(); orders.reload(); };
  return (
    <Screen onRefresh={reload} refreshing={fleet.loading}>
      <LoadState q={fleet} empty={!vehicles.length} emptyText="Add vehicles first." />
      {cur ? (
        <View>
          <Choice label="Vehicle" value={cur.id} onChange={setSel} options={placed.map((v) => ({ value: v.id, label: `${v.trip ? '● ' : ''}${v.license_plate}` }))} />
          <PointMap lat={cur.lat} lng={cur.lng} label={cur.license_plate} height={280} zoom={13} />
          <Card style={{ marginTop: 8 }}>
            <View style={{ flexDirection: 'row', justifyContent: 'space-between' }}>
              <P style={{ fontWeight: '800' }}>{cur.license_plate}</P>
              <Badge text={cur.trip ? cur.trip.status : (cur.is_available === false ? 'BUSY' : 'AVAILABLE')} />
            </View>
            <Muted>{cur.model_name}</Muted>
            {cur.trip ? <Row label="Trip" value={`${cur.trip.order_number} · ${cur.trip.driver_name || ''}`} /> : <Muted>Not on a trip. Position is the last one the app sent.</Muted>}
          </Card>
          <Muted>● = on a trip now. Positions update while a driver's trip is running. Pull down to refresh.</Muted>
        </View>
      ) : null}
    </Screen>
  );
}
