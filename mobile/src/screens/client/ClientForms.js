import React, { useState } from 'react';
import { Alert, Linking, View } from 'react-native';
import { get, post } from '../../api/client';
import { useApp } from '../../context';
import {
  Badge, Banner, Button, Card, Choice, Field, H2, LoadState, Muted, MultiChoice, P, Row, Screen, Section, Thumb, confirm, money, useLive, useLoad,
} from '../../ui/kit';
import { BankPayModal } from '../../ui/pay';
import { PointMap } from '../../ui/map';
import { Payments } from '../../ui/handling';
import { MapPick } from '../../ui/mappick';
import { DeliveryCode } from '../../ui/code';
import { PhotoField } from '../../ui/photo';
import { absoluteUrl } from '../../api/client';
import { LoadPicker, loadKg } from '../../ui/load';
import { freightPayStatus } from './ClientHome';

const VEHICLES = [
  { value: 'TWO_WHEELER', label: 'Bike' },
  { value: 'THREE_WHEELER', label: 'Tempo' },
  { value: 'MINI_TRUCK', label: 'Mini truck' },
  { value: 'MEDIUM_PICKUP', label: 'Pickup' },
  { value: 'SIX_WHEELER', label: '6-wheeler' },
  { value: 'TEN_WHEELER', label: '10-wheeler' },
  { value: 'CONTAINER_TRAILER', label: 'Container' },
];

function num(v) {
  const n = parseFloat(String(v || '').replace(/,/g, ''));
  return Number.isFinite(n) ? n : undefined;
}

/* ---------------- New freight order ---------------- */
export function NewFreight({ onCreated }) {
  const { push, session } = useApp();
  const [extra, setExtra] = useState({ loading_help: false, night: false, full_day: false });
  const [f, setF] = useState({
    cargo_description: '', cargo_weight_kg: '', required_vehicle_category: 'MINI_TRUCK',
    pickup_address: '', pickup_contact_name: session.user.full_name || '', pickup_contact_phone: '',
    destination_address: '', consignee_name: '', consignee_phone: '', estimated_distance_km: '',
  });
  const [pin, setPin] = useState(null);
  const set = (k) => (v) => setF((cur) => ({ ...cur, [k]: v }));

  function submit() {
    const need = ['cargo_description', 'pickup_address', 'pickup_contact_name', 'pickup_contact_phone', 'destination_address', 'consignee_name', 'consignee_phone'];
    if (need.some((k) => !String(f[k]).trim())) return Alert.alert('Missing details', 'Please fill in goods, pickup and delivery details.');
    const order = { ...f, pickup_lat: pin ? pin.lat : undefined, pickup_lng: pin ? pin.lng : undefined, cargo_weight_kg: loadKg(f.cargo_weight_kg, f.cargo_description), estimated_distance_km: num(f.estimated_distance_km) };
    if (!order.cargo_weight_kg) return Alert.alert('Weight needed', 'Type the weight of the goods, so the right vehicles see your request.');
    return push('FreightRequest', { title: 'Estimated fare', booking: { order, ...extra }, onDone: onCreated, closeForm: true });
  }

  return (
    <Screen>
      <Card>
        <Field label="What are you sending? *" value={f.cargo_description} onChangeText={set('cargo_description')} placeholder="e.g. 40 bags of cement" autoCapitalize="sentences" />
        <LoadPicker goods={f.cargo_description} weight={f.cargo_weight_kg} onWeight={set('cargo_weight_kg')}
          value={f.required_vehicle_category} onChange={set('required_vehicle_category')} options={VEHICLES} />
      </Card>
      <Card>
        <H2>Pickup</H2>
        <Field label="Pickup address *" value={f.pickup_address} onChangeText={set('pickup_address')} autoCapitalize="sentences" />
        <MapPick pickup point={pin} near={f.pickup_address} onChange={setPin} />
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
        <Muted style={{ marginBottom: 8 }}>Next you see the estimated fare. Then owners and drivers with a matching vehicle can accept your job.</Muted>
        <Button title="See estimated fare" onPress={submit} />
      </Card>
    </Screen>
  );
}

/* ---------------- Freight order detail & tracking ---------------- */
export function FreightDetail({ orderId }) {
  const q = useLoad(() => get('/api/fleet/client-orders'));
  const [pay, setPay] = useState(null);
  useLive(q.reload);
  const o = (q.data || []).find((x) => x.id === orderId);
  if (!o) return <Screen onRefresh={q.reload} refreshing={q.loading}><LoadState q={q} empty emptyText="Order not found." /></Screen>;
  const st = String(o.status || '').toUpperCase();
  const hasDriver = !!o.driver_name && !/^Awaiting/.test(o.driver_name);
  const payable = String(o.client_payment_status || 'UNPAID').toUpperCase() === 'UNPAID' && !['REQUESTED', 'CANCELLED'].includes(st) && hasDriver;

  async function openAll() {
    try { const r = await post(`/api/freight/orders/${o.id}/open`); Alert.alert('Request sent', r.message); q.reload(); }
    catch (e) { Alert.alert('Could not send', e.message); q.reload(); }
  }

  async function cancel() {
    if (!(await confirm('Cancel this request?', o.order_number))) return;
    try { const r = await post(`/api/freight/orders/${o.id}/cancel-request`); Alert.alert('Cancelled', r.message); q.reload(); }
    catch (e) { Alert.alert('Could not cancel', e.message); q.reload(); }
  }

  return (
    <Screen onRefresh={q.reload} refreshing={q.loading}>
      {['DELIVERED', 'CANCELLED'].includes(st) ? null : <DeliveryCode code={o.delivery_otp} number={o.order_number} />}
      <Card>
        <View style={{ flexDirection: 'row', justifyContent: 'space-between' }}>
          <H2>{o.order_number}</H2>
          <Badge text={o.status} />
        </View>
        <Row label="Goods" value={o.cargo_description} />
        <Row label="From" value={o.pickup_address} />
        <Row label="To" value={o.destination_address} />
        <Row label="Receiver" value={`${o.consignee_name || ''} ${o.consignee_phone || ''}`} />
        <Row label={st === 'REQUESTED' ? 'Estimated fare' : 'Fare'} value={money(o.agreed_fare_npr || o.total_fare_npr || o.client_offered_fare_npr)} strong />
        <Row label="Payment" value={st === 'REQUESTED' ? 'After a vehicle accepts' : freightPayStatus(o)} />
      </Card>
      {hasDriver ? (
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
          <Button kind="amber" title="Show it to all matching vehicles" onPress={openAll} />
        </Card>
      ) : null}
      {st === 'REQUESTED' && o.pricing_mode === 'OPEN_FARE' ? (
        <Banner kind="info">Waiting for an owner or driver to accept. The first to accept gets the job. We tell you when that happens.</Banner>
      ) : null}
      {st === 'REQUESTED' ? <Button kind="light" title="Cancel request" onPress={cancel} style={{ marginBottom: 12 }} /> : null}
      {o.delivery_proof_photo_url ? <Card><H2>Proof of delivery</H2><Thumb url={o.delivery_proof_photo_url} /></Card> : null}
      {payable ? (
        <Button kind="green" title="Pay fare by bank transfer" onPress={() => setPay({
          title: `Pay ${o.order_number}`, amount: o.agreed_fare_npr || o.total_fare_npr,
          note: 'If you pay here, the driver will not ask you for cash.', online: `/api/payments/freight/${o.id}/initiate`,
          submit: async (ref) => (await post(`/api/finance/freight/${o.id}/submit-payment`, { payment_method: 'BANK_TRANSFER', payment_ref: ref })).message,
        })} />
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
export function Insurance({ prefillWarehouseId, nextSendIn, onDone }) {
  const { push, pop } = useApp();
  const q = useLoad(() => get('/api/insurance/my-policies'));
  const bookings = useLoad(() => get('/api/warehouses/my-bookings'));
  const agencies = ((useLoad(() => get('/api/insurance/agencies')).data || {}).agencies) || [];
  const agencyList = agencies.map((a) => ({ value: a.id, label: `${a.name}${a.rating ? ` ★ ${Number(a.rating).toFixed(1)}` : ''}` }));
  const [moving, setMoving] = useState(null);      // the policy that goes to another agency
  useLive(q.reload);
  const [pay, setPay] = useState(null);
  const [form, setForm] = useState(null);
  const list = q.data || [];
  const active = (Array.isArray(bookings.data) ? bookings.data : []).filter((b) => b.warehouse_id && b.booking_stage !== 'CANCELLED')
    .sort((a, b) => (b.status === 'ACTIVE_LEASED') - (a.status === 'ACTIVE_LEASED'));     // leased places before unpaid bookings
  const opened = React.useRef(false);
  React.useEffect(() => {
    if (opened.current || !prefillWarehouseId || !active.length) return;
    const b = active.find((x) => x.warehouse_id === prefillWarehouseId) || active[0];
    opened.current = true;
    start(b);
  }, [prefillWarehouseId, active.length]); // eslint-disable-line

  /** Opens the form for this warehouse, filled in from the client's own stock there. Everything can be changed. */
  async function start(b, papers) {
    setForm({ warehouse_id: b.warehouse_id, booking_id: b.id, commodity: '', value: '', qty: '', summary: '', invoice: '', packing: '', ...papers, loading: true });
    let d = {};
    try { d = await get('/api/insurance/prefill', { warehouse_id: b.warehouse_id }); } catch { /* the form can still be filled by hand */ }
    setForm((f) => (f && f.booking_id === b.id ? {
      ...f, loading: false, info: d,
      commodity: f.commodity || d.commodity_type || '', value: f.value || (d.value_npr ? String(Math.ceil(d.value_npr)) : ''),
      qty: f.qty || (d.quantity ? String(d.quantity) : ''), summary: f.summary || d.summary || '', packing: f.packing || d.packing_list_doc_url || '',
    } : f));
  }

  async function toAgency(id) {
    try { const d = await post(`/api/insurance/${moving}/agency`, { agency_id: id }); Alert.alert('Sent', d.message); setMoving(null); q.reload(); }
    catch (e) { Alert.alert('Could not send', e.message); }
  }

  async function request() {
    if (!form.commodity.trim() || !num(form.value)) return Alert.alert('Missing', 'Enter the type of goods and their value.');
    try {
      const d = await post('/api/insurance/request', {
        invoice_document_ref: form.invoice || undefined, packing_list_doc_url: form.packing || undefined,
        agency_id: form.agency || (agencies[0] || {}).id, warehouse_id: form.warehouse_id, booking_id: form.booking_id, commodity_type: form.commodity.trim(),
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
        <Button kind="amber" title="+ Insure my stored goods" onPress={() => start(active[0])} style={{ marginBottom: 12 }} />
      )}
      {form && (
        <Card>
          <H2>New insurance request</H2>
          <Choice label="Warehouse" value={form.booking_id} onChange={(id) => start(active.find((x) => x.id === id), { invoice: form.invoice, packing: form.packing })} options={active.map((b) => ({ value: b.id, label: b.warehouse_title || `Booking ${b.id}` }))} />
          {form.loading ? <Muted style={{ marginBottom: 8 }}>Reading your stock...</Muted> : null}
          {form.info && form.info.has_goods ? (
            <Banner kind="ok">{form.info.needed ? 'Filled in from your stock. You can change anything.' : 'Your stock here is already covered. Send a new request only if you want more.'}</Banner>
          ) : null}
          {agencies.length ? <Choice label="Insurance agency" value={form.agency || agencies[0].id} onChange={(v) => setForm({ ...form, agency: v })} options={agencyList} /> : null}
          {agencies.length ? <Muted style={{ marginTop: -4, marginBottom: 12 }}>Your request goes straight to this agency. They send you the price.</Muted> : null}
          <Field label="Type of goods *" value={form.commodity} onChangeText={(v) => setForm({ ...form, commodity: v })} autoCapitalize="sentences" />
          <Field label="Value of goods (Rs.) *" value={form.value} onChangeText={(v) => setForm({ ...form, value: v })} keyboardType="numeric" />
          <Field label="Number of units to insure" value={form.qty} onChangeText={(v) => setForm({ ...form, qty: v })} keyboardType="number-pad" hint="Goods above this number or value are not covered." />
          <Muted style={{ marginBottom: 8 }}>Your first goods can come in as soon as this request is sent. You can pay the premium later.</Muted>
          <Field label="Short list of goods (optional)" value={form.summary} onChangeText={(v) => setForm({ ...form, summary: v })} multiline />
          <PhotoField label="Invoice (optional)" value={form.invoice} onChange={(v) => setForm((f) => ({ ...f, invoice: v }))} category="INVOICE_PACKING_LIST" hint="Helps the insurer check the value." />
          <PhotoField label="Packing list (optional)" value={form.packing} onChange={(v) => setForm((f) => ({ ...f, packing: v }))} category="INVOICE_PACKING_LIST" />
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
          {p.underwriter_name ? <Row label="Agency" value={p.underwriter_name} /> : null}
          {p.step ? <P style={{ marginVertical: 6 }}>{p.step.text}</P> : null}
          {p.agency_note ? <Muted>{p.agency_note}</Muted> : null}
          {(p.documents || []).map((x) => <Button key={x.url} small kind="light" title={`📄 ${x.name || 'Policy paper'}`} onPress={() => Linking.openURL(absoluteUrl(x.url))} />)}
          {p.can_change_agency && agencies.length > 1 ? (moving === p.id
            ? <Choice label="Send it to" value={p.agency_id} onChange={toAgency} options={agencyList} />
            : <Button small kind="light" title="Choose another agency" onPress={() => setMoving(p.id)} />) : null}
          {p.can_pay && Number(p.total_payable_npr) > 0 && (
            <Button small kind="green" title="Pay premium" onPress={() => setPay({
              title: 'Pay insurance premium', amount: p.total_payable_npr,
              online: `/api/payments/insurance/${p.id}/initiate`,
              submit: async (ref) => (await post(`/api/insurance/${p.id}/pay-premium`, { payment_method: 'BANK_TRANSFER', payment_ref: ref })).message,
            })} />
          )}
          {p.can_claim && (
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
