import React, { useState } from 'react';
import { Alert, View } from 'react-native';
import { get, put } from '../../api/client';
import { Badge, Banner, Button, Card, Choice, Field, H2, LoadState, Muted, P, Row, Screen, Section, money, useLoad } from '../../ui/kit';

// Fleet owners and independent drivers set their own freight prices. KTM-WDC sets none.
const FUELS = [{ value: 'PETROL', label: 'Petrol' }, { value: 'DIESEL', label: 'Diesel' }, { value: 'EV', label: 'Electric (EV)' }, { value: 'CNG', label: 'CNG' }];
const KEYS = [
  ['min_fare_npr', 'Minimum fare (Rs.) *', 'What a short trip costs.'],
  ['min_km', 'Km covered by the minimum fare', 'e.g. 5'],
  ['per_km_npr', 'Price per km after that (Rs.) *', ''],
  ['waiting_per_hour_npr', 'Waiting, per hour (Rs.)', 'Charged if the client keeps you waiting.'],
  ['full_day_npr', 'Full-day hire (Rs., optional)', ''],
  ['loading_help_npr', 'Loading help (Rs., optional)', 'Extra if the client wants help loading.'],
  ['night_extra_pct', 'Night extra (%, optional)', 'e.g. 15'],
];

function n(v) {
  const x = parseFloat(String(v ?? '').replace(/,/g, ''));
  return Number.isFinite(x) ? x : null;
}

export default function RateCards() {
  const q = useLoad(() => get('/api/freight/rates/mine'));
  const [edit, setEdit] = useState(null); // {vehicle_category, vehicle_id, label, values}
  const [busy, setBusy] = useState(false);
  const d = q.data || {};

  function open(size, card, vehicle) {
    const vals = {};
    KEYS.forEach(([k]) => { vals[k] = card && card[k] != null ? String(card[k]) : (k === 'min_km' ? '5' : ''); });
    setEdit({ vehicle_category: size, vehicle_id: vehicle ? vehicle.id : null, label: vehicle ? `${vehicle.license_plate} only` : size, values: vals });
  }

  async function save() {
    const v = edit.values;
    if (!n(v.min_fare_npr) || n(v.per_km_npr) == null) return Alert.alert('Missing', 'Enter the minimum fare and the price per km.');
    setBusy(true);
    try {
      const body = { vehicle_category: edit.vehicle_category, vehicle_id: edit.vehicle_id || undefined };
      KEYS.forEach(([k]) => { body[k] = n(v[k]); });
      if (body.min_km == null) body.min_km = 0;
      if (body.waiting_per_hour_npr == null) body.waiting_per_hour_npr = 0;
      const r = await put('/api/freight/rates/mine', body);
      Alert.alert('Saved', r.message);
      setEdit(null);
      q.reload();
    } catch (e) { Alert.alert('Not saved', e.message); } finally { setBusy(false); }
  }

  async function fuel(v, f) {
    let range = v.ev_range_km;
    if (f === 'EV' && !range) range = 100;
    try {
      await put(`/api/freight/vehicles/${v.id}/fuel`, { fuel_type: f, ev_range_km: f === 'EV' ? range : undefined });
      q.reload();
    } catch (e) { Alert.alert('Not saved', e.message); }
  }

  if (edit) {
    const sample = n(edit.values.min_fare_npr) != null && n(edit.values.per_km_npr) != null
      ? (n(edit.values.min_fare_npr) + Math.max(0, 12 - (n(edit.values.min_km) || 0)) * n(edit.values.per_km_npr)) : null;
    return (
      <Screen>
        <H2>Prices: {edit.label.replace(/_/g, ' ')}</H2>
        <Banner kind="info">You set your own prices. After you save, you can change them again only after {d.lock_hours || 24} hours. New prices apply to new bookings only.</Banner>
        {KEYS.map(([k, label, hint]) => (
          <Field key={k} label={label} hint={hint || undefined} value={edit.values[k]} keyboardType="numeric"
            onChangeText={(x) => setEdit({ ...edit, values: { ...edit.values, [k]: x } })} />
        ))}
        {sample ? <Muted style={{ marginBottom: 8 }}>Example: a 12 km trip costs the client about {money(Math.round(sample / 10) * 10)}. KTM-WDC's fee comes out of this.</Muted> : null}
        <Button kind="amber" title="Save prices" onPress={save} loading={busy} />
        <Button kind="light" title="Cancel" onPress={() => setEdit(null)} style={{ marginTop: 8 }} />
      </Screen>
    );
  }

  return (
    <Screen onRefresh={q.reload} refreshing={q.loading}>
      <LoadState q={q} empty={false} />
      {q.data ? (
        <>
          <Banner kind="info">Clients see one estimated fare: the middle of all owners' prices for that vehicle size. You see the fare and accept the job or leave it. No bargaining.</Banner>
          {(d.vehicles || []).some((v) => !v.has_price) ? <Banner kind="warn">Set your prices, so the estimated fare is fair for you too.</Banner> : null}
          <Section title="Price per vehicle size">
            {(d.sizes || []).map((s) => (
              <Card key={s.vehicle_category}>
                <View style={{ flexDirection: 'row', justifyContent: 'space-between', alignItems: 'center' }}>
                  <P style={{ fontWeight: '800' }}>{s.label} ({s.vehicles})</P>
                  {s.card ? <Badge text={s.card.locked ? `LOCKED ${s.card.hours_left}h` : 'CAN EDIT'} /> : <Badge text="NO PRICE YET" />}
                </View>
                {s.card ? (
                  <>
                    <Row label="Minimum fare" value={`${money(s.card.min_fare_npr)} (first ${s.card.min_km} km)`} strong />
                    <Row label="Per km after that" value={money(s.card.per_km_npr)} />
                    <Row label="Waiting / hour" value={money(s.card.waiting_per_hour_npr)} />
                    {s.card.full_day_npr ? <Row label="Full day" value={money(s.card.full_day_npr)} /> : null}
                    {s.card.loading_help_npr ? <Row label="Loading help" value={money(s.card.loading_help_npr)} /> : null}
                    {s.card.night_extra_pct ? <Row label="Night extra" value={`${s.card.night_extra_pct}%`} /> : null}
                  </>
                ) : <Muted>Set a price so clients can book this size.</Muted>}
                <Button small kind={s.card ? 'light' : 'amber'} title={s.card ? 'Change prices' : 'Set prices'}
                  disabled={!!(s.card && s.card.locked)} onPress={() => open(s.vehicle_category, s.card)} />
              </Card>
            ))}
          </Section>
          <Section title="Vehicles">
            {(d.vehicles || []).map((v) => (
              <Card key={v.id}>
                <P style={{ fontWeight: '800' }}>{v.license_plate} · {v.model_name}</P>
                <Muted>{v.label}{v.is_verified ? '' : ' · waiting for KTM-WDC approval'}</Muted>
                <Choice label="Fuel" value={v.fuel_type} onChange={(f) => fuel(v, f)} options={FUELS} />
                {v.fuel_type === 'EV' ? (
                  <Field label="Km on one full charge" value={String(v.ev_range_km || '')} keyboardType="numeric"
                    hint="Trips longer than this are not offered to this vehicle."
                    onEndEditing={(e) => { const r = n(e.nativeEvent.text); if (r) put(`/api/freight/vehicles/${v.id}/fuel`, { fuel_type: 'EV', ev_range_km: r }).then(q.reload).catch((er) => Alert.alert('Not saved', er.message)); }} />
                ) : null}
                {v.own_card ? <Row label="Own price for this vehicle" value={`${money(v.own_card.min_fare_npr)} + ${money(v.own_card.per_km_npr)}/km`} /> : null}
                <Button small kind="ghost" title={v.own_card ? 'Change this vehicle\'s own price' : 'Give this vehicle its own price'}
                  disabled={!!(v.own_card && v.own_card.locked)} onPress={() => open(v.vehicle_category, v.own_card, v)} />
              </Card>
            ))}
          </Section>
          {(d.history || []).length ? (
            <Section title="Price changes">
              {d.history.slice(0, 10).map((h, i) => (
                <Card key={i}>
                  <Row label={h.label} value={String(h.changed_at || '').slice(0, 16).replace('T', ' ')} />
                  <Muted>{h.old ? `${money(h.old.min_fare_npr)} + ${money(h.old.per_km_npr)}/km → ` : 'First price: '}{money(h.new.min_fare_npr)} + {money(h.new.per_km_npr)}/km</Muted>
                </Card>
              ))}
            </Section>
          ) : null}
        </>
      ) : null}
    </Screen>
  );
}
