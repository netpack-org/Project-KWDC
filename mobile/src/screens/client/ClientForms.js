import React, { useState } from 'react';
import { Alert, Linking, Pressable, View } from 'react-native';
import { Text } from '../../ui/text';
import { get, post } from '../../api/client';
import { useApp } from '../../context';
import {
  Badge, Banner, Button, C, Card, Choice, Field, H2, LoadState, Muted, MultiChoice, P, Row, Screen, Section, Thumb, confirm, money, useLoad, tr,
} from '../../ui/kit';
import { BankPayModal } from '../../ui/pay';
import { PointMap } from '../../ui/map';
import { Payments } from '../../ui/handling';
import { WaysToLease, freightPayStatus } from './ClientHome';
import { UNIT_LABEL, UNIT_QUESTION, spaceText } from '../../ui/space';

const VEHICLES = [
  { value: 'TWO_WHEELER', label: 'Bike' },
  { value: 'THREE_WHEELER', label: 'Tempo' },
  { value: 'MINI_TRUCK', label: 'Mini truck' },
  { value: 'MEDIUM_PICKUP', label: 'Pickup (3 ton)' },
  { value: 'SIX_WHEELER', label: '6-wheeler' },
  { value: 'TEN_WHEELER', label: '10-wheeler' },
  { value: 'CONTAINER_TRAILER', label: 'Container' },
];

function num(v) {
  const n = parseFloat(String(v || '').replace(/,/g, ''));
  return Number.isFinite(n) ? n : undefined;
}

/* ---------------- Book warehouse space ---------------- */
export function WarehouseDetail({ warehouse: w }) {
  const { pop, openTab } = useApp();
  const [sqft, setSqft] = useState('');
  const [months, setMonths] = useState('3');
  const [use, setUse] = useState('');
  const [agree, setAgree] = useState(false);
  const [busy, setBusy] = useState(false);
  const photos = (w.photos || []).map((p) => (typeof p === 'string' ? p : p.url)).filter(Boolean);
  // Racked warehouses: the ways to lease that are free now. Everywhere else: by the sq ft.
  const ways = w.uses_bays ? w.offers || [] : [{ unit: 'AREA', price: Number(w.monthly_rate_per_sqft || 0), free: Number(w.available_sqft || 0) }];
  const [unit, setUnit] = useState(((ways.find((o) => o.unit === 'PLACE') || ways[0]) || {}).unit);
  const way = ways.find((o) => o.unit === unit);
  const whole = unit === 'BUILDING';
  const byArea = unit === 'AREA';
  const amount = whole ? 1 : byArea ? num(sqft) : parseInt(num(sqft), 10);
  const est = way && amount > 0 ? amount * way.price : 0;

  async function book() {
    if (!(amount > 0)) return Alert.alert('Space needed', byArea ? 'Enter how many square feet you need.' : 'Enter how many you need.');
    if (amount > way.free) return Alert.alert('Not enough space', `Only ${Number(way.free).toLocaleString('en-IN')} free here.`);
    if (!agree) return Alert.alert('Terms', 'Please accept the KTM-WDC storage terms.');
    setBusy(true);
    try {
      const d = await post('/api/warehouses/book', {
        warehouse_id: w.id, requested_sqft: byArea ? amount : 0, lease_unit: unit, unit_count: byArea || whole ? undefined : amount, booking_duration_type: 'MONTHLY',
        duration_value: parseInt(months, 10) || 3, duration_months: parseInt(months, 10) || 3,
        client_intended_use: use.trim() || undefined, accepted_terms: true, terms_accepted: true,
      });
      Alert.alert('Request sent', d.message || 'KTM-WDC will confirm your booking.');
      pop();
    } catch (e) {
      Alert.alert('Could not book', e.message);
    } finally {
      setBusy(false);
    }
  }

  return (
    <Screen>
      <Thumb url={w.cover_photo_url || photos[0]} style={{ height: 190, marginBottom: 10 }} />
      <H2>{w.title}</H2>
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
      {w.my_lease ? (
        <Section title="Your lease here">
          <Card>
            <Badge text="LEASED_BY_YOU" />
            <Row label="Space" value={spaceText(w.my_lease)} />
            <Row label="Lease" value={`${w.my_lease.lease_start_date || '-'} → ${w.my_lease.lease_end_date || '-'}`} strong />
            <Muted>To add more space or renew, use My space → Extend / change space.</Muted>
            <Button title="Open my lease" onPress={() => { pop(); openTab('space'); }} />
          </Card>
        </Section>
      ) : !way ? (
        <Banner kind="warn">Nothing is free here right now. Try another warehouse, or use Menu → Ask us to find space.</Banner>
      ) : (
      <Section title="Request this space">
        <Card>
          {ways.length > 1 ? (
            <Choice label="What do you want to lease?" value={unit} onChange={(v) => { setUnit(v); setSqft(''); }} options={ways.map((o) => ({ value: o.unit, label: UNIT_LABEL[o.unit] }))} />
          ) : null}
          {whole ? null : <Field label={UNIT_QUESTION[unit]} value={sqft} onChangeText={setSqft} keyboardType={byArea ? 'numeric' : 'number-pad'} />}
          {unit === 'PLACE' ? <Muted style={{ marginBottom: 12 }}>One pallet place holds one pallet on a rack or on the floor.</Muted> : null}
          <Choice label="For how many months?" value={months} onChange={setMonths} options={['1', '3', '6', '12', '24']} />
          <Field label="What will you store? (optional)" value={use} onChangeText={setUse} />
          {est > 0 && <Banner kind="info">{`About ${money(est)} per month, VAT included. The first payment also has one month’s deposit.`}</Banner>}
          <Pressable onPress={() => setAgree(!agree)} style={{ flexDirection: 'row', alignItems: 'center', marginBottom: 8 }}>
            <View style={{ width: 22, height: 22, borderRadius: 6, borderWidth: 2, borderColor: C.primary, backgroundColor: agree ? C.primary : C.inputBg, marginRight: 10 }} />
            <Text style={{ flex: 1, color: C.text }}>{tr('I accept the KTM-WDC storage terms and conditions.')}</Text>
          </Pressable>
          <Button title="Send booking request" onPress={book} loading={busy} />
        </Card>
      </Section>
      )}
    </Screen>
  );
}

/* ---------------- New freight order ---------------- */
export function NewFreight({ onCreated }) {
  const { push, pop, session } = useApp();
  const [extra, setExtra] = useState({ loading_help: false, night: false, full_day: false });
  const [f, setF] = useState({
    cargo_description: '', cargo_weight_kg: '', required_vehicle_category: 'MINI_TRUCK',
    pickup_address: '', pickup_contact_name: session.user.full_name || '', pickup_contact_phone: '',
    destination_address: '', consignee_name: '', consignee_phone: '', estimated_distance_km: '',
  });
  const [busy, setBusy] = useState(false);
  const set = (k) => (v) => setF((cur) => ({ ...cur, [k]: v }));

  async function submit() {
    const need = ['cargo_description', 'pickup_address', 'pickup_contact_name', 'pickup_contact_phone', 'destination_address', 'consignee_name', 'consignee_phone'];
    if (need.some((k) => !String(f[k]).trim())) return Alert.alert('Missing details', 'Please fill in goods, pickup and delivery details.');
    const order = { ...f, cargo_weight_kg: num(f.cargo_weight_kg), estimated_distance_km: num(f.estimated_distance_km) };
    pop();
    push('PickVehicle', { title: 'Pick a vehicle', booking: { order, ...extra }, onDone: onCreated });
  }

  return (
    <Screen>
      <Card>
        <Field label="What are you sending? *" value={f.cargo_description} onChangeText={set('cargo_description')} placeholder="e.g. 40 bags of cement" autoCapitalize="sentences" />
        <Field label="Weight (kg)" value={f.cargo_weight_kg} onChangeText={set('cargo_weight_kg')} keyboardType="numeric" />
        <Choice label="Vehicle" value={f.required_vehicle_category} onChange={set('required_vehicle_category')} options={VEHICLES} />
      </Card>
      <Card>
        <H2>Pickup</H2>
        <Field label="Pickup address *" value={f.pickup_address} onChangeText={set('pickup_address')} autoCapitalize="sentences" />
        <Field label="Contact name *" value={f.pickup_contact_name} onChangeText={set('pickup_contact_name')} autoCapitalize="words" />
        <Field label="Contact phone *" value={f.pickup_contact_phone} onChangeText={set('pickup_contact_phone')} keyboardType="phone-pad" />
      </Card>
      <Card>
        <H2>Delivery</H2>
        <Field label="Delivery address *" value={f.destination_address} onChangeText={set('destination_address')} autoCapitalize="sentences" />
        <Field label="Receiver name *" value={f.consignee_name} onChangeText={set('consignee_name')} autoCapitalize="words" />
        <Field label="Receiver phone *" value={f.consignee_phone} onChangeText={set('consignee_phone')} keyboardType="phone-pad" />
      </Card>
      <Card>
        <Field label="Distance (km, approx.)" value={f.estimated_distance_km} onChangeText={set('estimated_distance_km')} keyboardType="numeric" />
        <MultiChoice label="Extras (optional)" value={Object.keys(extra).filter((k) => extra[k])}
          onChange={(vals) => setExtra({ loading_help: vals.includes('loading_help'), night: vals.includes('night'), full_day: vals.includes('full_day') })}
          options={[{ value: 'loading_help', label: 'Loading help' }, { value: 'night', label: 'Night trip' }, { value: 'full_day', label: 'Full-day hire' }]} />
        <Muted style={{ marginBottom: 8 }}>Next you see the vehicles that fit, each with its owner's own price. Freight has no VAT.</Muted>
        <Button title="See vehicles and prices" onPress={submit} loading={busy} />
      </Card>
    </Screen>
  );
}

/* ---------------- Freight order detail & tracking ---------------- */
export function FreightDetail({ orderId }) {
  const q = useLoad(() => get('/api/fleet/client-orders'));
  const [pay, setPay] = useState(null);
  const { push } = useApp();
  const o = (q.data || []).find((x) => x.id === orderId);
  if (!o) return <Screen onRefresh={q.reload} refreshing={q.loading}><LoadState q={q} empty emptyText="Order not found." /></Screen>;
  const st = String(o.status || '').toUpperCase();
  const payable = String(o.client_payment_status || 'UNPAID').toUpperCase() === 'UNPAID' && !['REQUESTED', 'CANCELLED'].includes(st) && o.driver_name && o.driver_name !== 'Awaiting Driver';

  async function acceptOffer(off) {
    if (!(await confirm('Accept offer?', `${off.fleet_partner_name} for ${money(off.offered_fare_npr)}`))) return;
    try {
      const d = await post(`/api/fleet/counter-offers/${off.id}/accept`);
      Alert.alert('Accepted', d.message || 'Carrier confirmed.');
      q.reload();
    } catch (e) { Alert.alert('Could not accept', e.message); }
  }

  return (
    <Screen onRefresh={q.reload} refreshing={q.loading}>
      <Card>
        <View style={{ flexDirection: 'row', justifyContent: 'space-between' }}>
          <H2>{o.order_number}</H2>
          <Badge text={o.status} />
        </View>
        <Row label="Goods" value={o.cargo_description} />
        <Row label="From" value={o.pickup_address} />
        <Row label="To" value={o.destination_address} />
        <Row label="Receiver" value={`${o.consignee_name || ''} ${o.consignee_phone || ''}`} />
        <Row label="Fare" value={money(o.agreed_fare_npr || o.total_fare_npr || o.client_offered_fare_npr)} strong />
        <Row label="Payment" value={freightPayStatus(o)} />
      </Card>
      {o.driver_name && o.driver_name !== 'Awaiting Driver' ? (
        <Card>
          <H2>Driver</H2>
          <Row label="Name" value={o.driver_name} />
          <Row label="Phone" value={o.driver_phone} />
          <Row label="Carrier" value={o.fleet_partner_name} />
          {o.driver_phone ? <Button small kind="light" title="Call driver" onPress={() => Linking.openURL(`tel:${o.driver_phone}`)} /> : null}
          {o.live_lat && o.live_lng && ['IN_TRANSIT', 'PICKED_UP', 'EN_ROUTE', 'ASSIGNED', 'ACCEPTED', 'PICKUP_IN_PROGRESS'].includes(st) ? (
            <View style={{ marginTop: 8 }}><PointMap lat={o.live_lat} lng={o.live_lng} label="truck" /></View>
          ) : null}
          {o.last_telemetry_at ? <Muted>Last location: {o.last_telemetry_at}</Muted> : null}
        </Card>
      ) : null}
      {st === 'REQUESTED' && o.offer_state === 'WAITING' ? (
        <Banner kind="info">Waiting for {o.offered_vehicle || 'the vehicle owner'} to accept ({Math.ceil((o.offer_seconds_left || 0) / 60)} min left). If they do not, we ask the next vehicle at the same price or cheaper.</Banner>
      ) : null}
      {st === 'REQUESTED' && o.offer_state === 'NONE_ACCEPTED' ? (
        <Card>
          <Banner kind="warn">The vehicles you chose could not take this trip.</Banner>
          <Button kind="amber" title="Pick another vehicle" onPress={() => push('PickVehicle', { title: 'Pick a vehicle', orderId: o.id, onDone: q.reload })} />
        </Card>
      ) : null}
      {o.delivery_otp && st !== 'DELIVERED' ? (
        <Banner kind="info">Delivery code: {o.delivery_otp} — give this to the receiver. The driver needs it to finish delivery.</Banner>
      ) : null}
      {o.delivery_proof_photo_url ? <Card><H2>Proof of delivery</H2><Thumb url={o.delivery_proof_photo_url} /></Card> : null}
      {payable ? (
        <Button kind="green" title="Pay fare by bank transfer" onPress={() => setPay({
          title: `Pay ${o.order_number}`, amount: o.agreed_fare_npr || o.total_fare_npr,
          note: 'If you pay here, the driver will not ask you for cash.', online: `/api/payments/freight/${o.id}/initiate`,
          submit: async (ref) => (await post(`/api/finance/freight/${o.id}/submit-payment`, { payment_method: 'BANK_TRANSFER', payment_ref: ref })).message,
        })} />
      ) : null}
      {o.pricing_mode !== 'RATE_CARD' && (o.counter_offers || []).length ? (
        <Section title="Carrier offers">
          {o.counter_offers.map((off) => (
            <Card key={off.id}>
              <P style={{ fontWeight: '800' }}>{off.fleet_partner_name}</P>
              <Muted>{off.vehicle_category} · {off.vehicle_plate} · {off.driver_name}</Muted>
              {off.counter_note ? <Muted>“{off.counter_note}”</Muted> : null}
              <Row label="Offer" value={money(off.offered_fare_npr)} strong />
              {st === 'REQUESTED' && <Button small title="Accept this offer" onPress={() => acceptOffer(off)} />}
            </Card>
          ))}
        </Section>
      ) : null}
      <BankPayModal pay={pay} onClose={() => setPay(null)} onDone={q.reload} />
    </Screen>
  );
}

/* ---------------- Hire machinery ---------------- */
export function BookEquipment({ machine: m, onBooked }) {
  const { pop } = useApp();
  const [type, setType] = useState('DAILY');
  const [units, setUnits] = useState('1');
  const [site, setSite] = useState('');
  const [notes, setNotes] = useState('');
  const [busy, setBusy] = useState(false);
  const rate = type === 'HOURLY' ? m.hourly_rate_npr : type === 'MONTHLY' ? m.monthly_rate_npr : m.daily_rate_npr;
  const base = Number(rate || 0) * (parseInt(units, 10) || 0);

  async function book() {
    if (site.trim().length < 3) return Alert.alert('Site needed', 'Enter the work site address.');
    setBusy(true);
    try {
      const d = await post('/api/equipment/book', { equipment_id: m.id, duration_type: type, duration_units: parseInt(units, 10) || 1, site_address: site.trim(), notes: notes.trim() || undefined });
      Alert.alert('Booked', d.message || 'Rental requested.');
      if (onBooked) onBooked();
      pop();
    } catch (e) {
      Alert.alert('Could not book', e.message);
    } finally {
      setBusy(false);
    }
  }

  return (
    <Screen>
      <Thumb url={m.photo_url} style={{ marginBottom: 10 }} />
      <H2>{m.model_name}</H2>
      <Muted>{m.equipment_type} · {m.capacity_ton} ton · {m.operator_included ? 'with operator' : 'no operator'}</Muted>
      <Card style={{ marginTop: 10 }}>
        <Choice label="Hire by" value={type} onChange={setType} options={[{ value: 'HOURLY', label: 'Hour' }, { value: 'DAILY', label: 'Day' }, { value: 'MONTHLY', label: 'Month' }]} />
        <Field label="How many?" value={units} onChangeText={setUnits} keyboardType="number-pad" />
        <Field label="Work site address *" value={site} onChangeText={setSite} autoCapitalize="sentences" />
        <Field label="Notes (optional)" value={notes} onChangeText={setNotes} multiline />
        <Row label="Rental" value={money(base)} />
        <Row label="VAT 13%" value={money(base * 0.13)} />
        <Row label="Total" value={money(base * 1.13)} strong />
        <Button title="Book machine" onPress={book} loading={busy} />
      </Card>
    </Screen>
  );
}

/* ---------------- Insurance ---------------- */
export function Insurance({ prefillWarehouseId, prefillValue, prefillQty, prefillSummary, nextSendIn, onDone }) {
  const { push, pop } = useApp();
  const q = useLoad(() => get('/api/insurance/my-policies'));
  const bookings = useLoad(() => get('/api/warehouses/my-bookings'));
  const [pay, setPay] = useState(null);
  const [form, setForm] = useState(null);
  const list = q.data || [];
  const active = (Array.isArray(bookings.data) ? bookings.data : []).filter((b) => b.warehouse_id);
  const opened = React.useRef(false);
  React.useEffect(() => {
    if (opened.current || !prefillWarehouseId || !active.length) return;
    const b = active.find((x) => x.warehouse_id === prefillWarehouseId) || active[0];
    opened.current = true;
    // From Register stock: the registered goods' value and count come filled in (the client can change them)
    setForm({ warehouse_id: b.warehouse_id, booking_id: b.id, commodity: '', value: prefillValue ? String(Math.round(prefillValue)) : '',
      qty: prefillQty ? String(prefillQty) : '', summary: prefillSummary || '' });
  }, [prefillWarehouseId, active.length]); // eslint-disable-line

  async function request() {
    try {
      const d = await post('/api/insurance/request', {
        warehouse_id: form.warehouse_id, booking_id: form.booking_id, commodity_type: form.commodity.trim(),
        declared_valuation_npr: num(form.value), covered_quantity: num(form.qty) ? Math.round(num(form.qty)) : undefined,
        stock_manifest_summary: form.summary.trim() || form.commodity.trim(),
      });
      const sentFor = form.warehouse_id;
      Alert.alert('Requested', d.message || 'KTM-WDC will send you a quote.', nextSendIn ? [
        { text: 'Later' },
        { text: 'Next: send goods in', onPress: () => { pop(); push('Inbound', { title: 'Send goods in', warehouseId: sentFor, onDone }); } },
      ] : undefined);
      setForm(null);
      q.reload();
      if (onDone) onDone();
    } catch (e) { Alert.alert('Could not request', e.message); }
  }

  return (
    <Screen onRefresh={q.reload} refreshing={q.loading}>
      {!form && active.length > 0 && (
        <Button kind="amber" title="+ Insure my stored goods" onPress={() => setForm({ warehouse_id: active[0].warehouse_id, booking_id: active[0].id, commodity: '', value: '', qty: '', summary: '' })} style={{ marginBottom: 12 }} />
      )}
      {form && (
        <Card>
          <H2>New insurance request</H2>
          <Choice label="Warehouse" value={form.booking_id} onChange={(id) => {
            const b = active.find((x) => x.id === id);
            setForm({ ...form, booking_id: id, warehouse_id: b.warehouse_id });
          }} options={active.map((b) => ({ value: b.id, label: b.warehouse_title || `Booking ${b.id}` }))} />
          <Field label="Type of goods *" value={form.commodity} onChangeText={(v) => setForm({ ...form, commodity: v })} autoCapitalize="sentences" />
          <Field label="Value of goods (Rs.) *" value={form.value} onChangeText={(v) => setForm({ ...form, value: v })} keyboardType="numeric" />
          <Field label="Number of units to insure" value={form.qty} onChangeText={(v) => setForm({ ...form, qty: v })} keyboardType="number-pad" hint="Goods above this number or value are not covered." />
          <Muted style={{ marginBottom: 8 }}>Your first goods can come in as soon as this request is sent. You can pay the premium later.</Muted>
          <Field label="Short list of goods (optional)" value={form.summary} onChangeText={(v) => setForm({ ...form, summary: v })} multiline />
          <View style={{ flexDirection: 'row', gap: 8 }}>
            <Button kind="light" title="Cancel" onPress={() => setForm(null)} style={{ flex: 1 }} />
            <Button title="Request quote" onPress={request} style={{ flex: 1 }} />
          </View>
        </Card>
      )}
      <LoadState q={q} empty={!list.length} emptyText="No insurance policies yet." />
      {list.map((p) => (
        <Card key={p.id}>
          <View style={{ flexDirection: 'row', justifyContent: 'space-between' }}>
            <P style={{ fontWeight: '800' }}>{p.policy_number || `Request #${p.id}`}</P>
            <Badge text={p.status} />
          </View>
          <Muted>{p.warehouse_title} · {p.commodity_type}</Muted>
          <Row label="Goods value" value={money(p.declared_valuation_npr)} />
          {p.covered_quantity ? <Row label="Units covered" value={p.covered_quantity} /> : null}
          <Row label="Premium (incl. VAT)" value={p.total_payable_npr ? money(p.total_payable_npr) : 'Waiting for quote'} strong />
          <Row label="Cover" value={p.coverage_start_date ? `${p.coverage_start_date} → ${p.coverage_end_date}` : '-'} />
          {Number(p.total_payable_npr) > 0 && !['PAID', 'PAYMENT_SUBMITTED'].includes(String(p.payment_status).toUpperCase()) && (
            <Button small kind="green" title="Pay premium" onPress={() => setPay({
              title: 'Pay insurance premium', amount: p.total_payable_npr,
              online: `/api/payments/insurance/${p.id}/initiate`,
              submit: async (ref) => (await post(`/api/insurance/${p.id}/pay-premium`, { payment_method: 'BANK_TRANSFER', payment_ref: ref })).message,
            })} />
          )}
          {!['REJECTED', 'CANCELLED', 'EXPIRED', 'UNDER_REVIEW', 'REQUESTED'].includes(String(p.status).toUpperCase()) && (
            <Button small kind="light" title="Make a claim" onPress={() => push('InsuranceClaim', { title: 'Insurance claim', policy: p })} />
          )}
        </Card>
      ))}
      <BankPayModal pay={pay} onClose={() => setPay(null)} onDone={q.reload} />
    </Screen>
  );
}

/* ---------------- Invoices ---------------- */
export function Invoices() {
  const q = useLoad(() => get('/api/warehouses/my-invoices'));
  const fr = useLoad(() => get('/api/warehouses/feature-requests'));
  const loading = useLoad(() => get('/api/handling/charges'));
  const list = q.data || [];
  const extras = (Array.isArray(fr.data) ? fr.data : []).filter((r) => Number(r.estimated_addon_charge_npr) > 0 && r.status !== 'REJECTED');
  return (
    <Screen onRefresh={() => { q.reload(); fr.reload(); loading.reload(); }} refreshing={q.loading || fr.loading}>
      {extras.length ? (
        <Section title="Extra facility charges">
          <Muted style={{ marginBottom: 6 }}>Billed separately from rent. Pay by bank transfer with the remark shown; KTM-WDC Accounts confirms it.</Muted>
          {extras.map((r) => (
            <Card key={`fr-${r.id}`}>
              <View style={{ flexDirection: 'row', justifyContent: 'space-between' }}>
                <P style={{ fontWeight: '800', flex: 1 }}>FR-{r.id} · {(r.requested_features || []).join(', ')}</P>
                <Badge text={r.status} />
              </View>
              <Muted>{r.warehouse_title} (Lease #{r.booking_id})</Muted>
              {r.admin_notes ? <Muted>KTM-WDC: {r.admin_notes}</Muted> : null}
              <Row label="Payment remark" value={`FR-${r.id}`} />
              <Row label="Amount" value={money(r.estimated_addon_charge_npr)} strong />
            </Card>
          ))}
        </Section>
      ) : null}
      {loading.data && loading.data.rows.length ? <Section title="Loading and unloading"><Payments q={loading} mine hideEmpty /></Section> : null}
      <Section title="Tax invoices" />
      <Banner kind="info">Download invoice PDFs from the website (Invoices section).</Banner>
      <LoadState q={q} empty={!list.length} emptyText="No invoices yet." />
      {list.map((i) => (
        <Card key={`${i.kind}-${i.id}`}>
          <View style={{ flexDirection: 'row', justifyContent: 'space-between' }}>
            <P style={{ fontWeight: '800', flex: 1 }}>{i.invoice_number}</P>
            <Badge text={i.payment_status} />
          </View>
          <Muted>{i.service_title || i.kind}{i.is_provisional ? ' · provisional' : ''}</Muted>
          <Row label="Issued" value={String(i.issued_at || '').slice(0, 10)} />
          <Row label="Total" value={money(i.gross_total_npr)} strong />
        </Card>
      ))}
    </Screen>
  );
}
