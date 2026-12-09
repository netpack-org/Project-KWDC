import React, { useEffect, useState } from 'react';
import { Alert, Image, Linking, Modal, Pressable, Share, Text, View } from 'react-native';
import { absoluteUrl, del, get, post } from '../../api/client';
import { useApp } from '../../context';
import { PhotoField } from '../../ui/photo';
import {
  Badge, Banner, Button, C, Card, Choice, Field, H2, LoadState, Muted, MultiChoice, P, Row, Screen, Section, money, useLoad,
} from '../../ui/kit';

const UNIT_TYPES = [{ value: 'CARTOON', label: 'Carton / box' }, { value: 'PALLET', label: 'Pallet' }, { value: 'CONTAINER', label: 'Container' }];
const TRUCKS = [
  { value: 'two_wheeler', label: 'Bike' }, { value: 'three_wheeler', label: 'Tempo' }, { value: 'mini_truck', label: 'Mini truck' },
  { value: 'medium_pickup', label: 'Pickup' }, { value: 'six_wheeler', label: '6-wheeler' }, { value: 'ten_wheeler', label: '10-wheeler' },
];

const num = (v) => { const n = parseFloat(String(v || '').replace(/,/g, '')); return Number.isFinite(n) ? n : undefined; };
const int = (v) => { const n = parseInt(String(v || ''), 10); return Number.isFinite(n) ? n : undefined; };

/** Signed links come back with the server address; open them on the address the app uses. */
function openLink(url) {
  const i = url.indexOf('/api/labels');
  return Linking.openURL(i >= 0 ? absoluteUrl(url.slice(i)) : url);
}

/** Send the gate pass QR to the driver (Viber / WhatsApp / SMS) or open it to save. */
async function gatePassAction(g, kind) {
  try {
    const d = await post(`/api/labels/gate-pass/${g.id}/link`);
    const i = d.url.indexOf('/api/labels');
    const url = i >= 0 ? absoluteUrl(d.url.slice(i)) : d.url;
    if (kind === 'share') await Share.share({ message: d.share_text.replace(d.url, url) });
    else await Linking.openURL(url);
  } catch (e) { Alert.alert('Could not open the gate pass', e.message); }
}

function useInventory() {
  return useLoad(() => get('/api/warehouses/my-inventory'));
}

/** Shows the server's insurance caution with a shortcut to increase cover. */
export function showInsuranceWarning(push, warning, warehouseId) {
  if (!warning) return;
  Alert.alert('Insurance caution', warning, [
    { text: 'OK' },
    { text: 'Increase cover', onPress: () => push('Insurance', { title: 'Insurance', prefillWarehouseId: warehouseId }) },
  ]);
}

/* In-charge found goods short / damaged when unloading: client sees photos and replies */
function ArrivalProblem({ d, onDone }) {
  const [note, setNote] = useState('');
  const [busy, setBusy] = useState(false);
  async function ack() {
    setBusy(true);
    try {
      const r = await post(`/api/incharge/discrepancies/${d.id}/acknowledge`, { note: note.trim() || undefined });
      Alert.alert('Sent', r.message);
      onDone();
    } catch (e) { Alert.alert('Could not send', e.message); } finally { setBusy(false); }
  }
  return (
    <Card style={{ borderColor: C.red, borderWidth: 2 }}>
      <View style={{ flexDirection: 'row', justifyContent: 'space-between' }}>
        <P style={{ fontWeight: '800' }}>{d.pass_token} · {d.vehicle_plate}</P>
        <Badge text={d.kind} />
      </View>
      <Muted>{d.warehouse_title} · {d.created_at}</Muted>
      <Row label="Expected" value={d.expected_qty} />
      <Row label="Arrived" value={d.received_qty} strong />
      {d.damaged_qty ? <Row label="Damaged" value={d.damaged_qty} /> : null}
      {d.notes ? <P>{d.notes}</P> : null}
      {(d.photos || []).length ? (
        <View style={{ flexDirection: 'row', gap: 6, marginVertical: 6 }}>
          {d.photos.map((u) => <Image key={u} source={{ uri: absoluteUrl(u) }} style={{ width: 90, height: 90, borderRadius: 8, backgroundColor: C.border }} />)}
        </View>
      ) : null}
      <Field label="Your reply (optional)" value={note} onChangeText={setNote} autoCapitalize="sentences" placeholder="e.g. OK, I will claim from the transporter" />
      <Button small title="I have seen this" onPress={ack} loading={busy} />
      <Muted style={{ marginTop: 6 }}>If goods are insured, you can also file an insurance claim.</Muted>
    </Card>
  );
}

/* ---------------- Stock tab (home) ---------------- */
export function StockTab() {
  const { push } = useApp();
  const inv = useInventory();
  const passes = useLoad(() => get('/api/incharge/my-gate-passes'));
  const problems = useLoad(() => get('/api/incharge/discrepancies'));
  const [qr, setQr] = useState(null);
  const items = (inv.data && inv.data.items) || [];
  const sum = (inv.data && inv.data.summary) || {};
  const bookings = (inv.data && inv.data.active_bookings) || [];
  const openPasses = (passes.data || []).filter((g) => g.status === 'PENDING');
  const reload = () => { inv.reload(); passes.reload(); problems.reload(); };
  const openProblems = (problems.data || []).filter((d) => d.status === 'OPEN');

  return (
    <Screen onRefresh={reload} refreshing={inv.loading}>
      {!bookings.length && !inv.loading ? <Banner kind="info">Book warehouse space first. Then you can store stock here.</Banner> : null}
      <View style={{ flexDirection: 'row', gap: 8 }}>
        <Button style={{ flex: 1 }} kind="amber" title="⬇ Bring goods in" onPress={() => push('Inbound', { title: 'Bring goods in', onDone: reload })} />
        <Button style={{ flex: 1 }} title="⬆ Send goods out" onPress={() => push('Dispatch', { title: 'Send goods out', onDone: reload })} />
      </View>
      <Button kind="light" title="+ Add stock entry" onPress={() => push('AddStock', { title: 'Add stock', onDone: reload })} style={{ marginBottom: 12 }} />

      <Card>
        <Row label="Stock entries" value={sum.total_skus || 0} />
        <Row label="Free to send out" value={sum.total_stored_units || 0} strong />
        {sum.total_expected_units ? <Row label="Waiting to be checked in" value={sum.total_expected_units} /> : null}
        <Row label="Units waiting to go out" value={sum.total_reserved_units || 0} />
        <Row label="Space used" value={sum.utilization_percent !== undefined ? `${sum.utilization_percent}%` : '-'} />
      </Card>

      {openProblems.length ? (
        <Section title="⚠ Problems with goods arriving">
          {openProblems.map((d) => <ArrivalProblem key={d.id} d={d} onDone={reload} />)}
        </Section>
      ) : null}

      {openPasses.length ? (
        <Section title="Open gate passes">
          {openPasses.map((g) => (
            <Card key={g.id} onPress={() => g.qr_image && setQr(g)}>
              <View style={{ flexDirection: 'row', justifyContent: 'space-between' }}>
                <P style={{ fontWeight: '800' }}>{g.pass_token}</P>
                <Badge text={g.pass_type} />
              </View>
              <Muted>{g.warehouse_title} · {g.vehicle_plate} · {g.driver_name}</Muted>
              {g.expires_at ? <Row label="Valid until" value={g.expires_at} /> : null}
              {g.qr_image ? <Muted style={{ color: C.blue, marginTop: 4 }}>Tap to show the QR (your driver shows it at the gate)</Muted> : null}
              {g.pass_type === 'INWARD' && g.arrived_at ? <Muted style={{ color: C.amber }}>Truck is inside. The in-charge is counting the goods.</Muted> : null}
              <View style={{ flexDirection: 'row', gap: 8, marginTop: 6 }}>
                <Button small kind="light" style={{ flex: 1 }} title="Send to driver" onPress={() => gatePassAction(g, 'share')} />
                <Button small kind="light" style={{ flex: 1 }} title="⬇ Download" onPress={() => gatePassAction(g, 'open')} />
              </View>
            </Card>
          ))}
        </Section>
      ) : null}

      <Section title="My stock">
        <LoadState q={inv} empty={!items.length} emptyText="No stock yet. Tap “Add stock entry”." />
        {items.map((it) => (
          <Card key={it.id} onPress={() => push('StockLabels', { title: it.sku_code, item: it, onDone: reload })}>
            <View style={{ flexDirection: 'row', justifyContent: 'space-between', gap: 8 }}>
              <P style={{ fontWeight: '800', flex: 1 }}>{it.item_name}</P>
              <Badge text={it.has_active_lock ? 'IN GATE PASS' : it.verification_status} />
            </View>
            <Muted>{it.sku_code} · {it.warehouse_title}</Muted>
            <Row label="Free to send out" value={`${it.available_quantity} ${String(it.unit_type).toLowerCase()}`} strong />
            {it.expected_quantity ? <Row label="Waiting to be checked in" value={it.expected_quantity} /> : null}
            {it.expected_quantity && !it.available_quantity
              ? <Muted style={{ color: C.amber }}>Not usable yet. The warehouse in-charge scans or counts these when the truck arrives.</Muted> : null}
            {it.reserved_quantity ? <Row label="Going out" value={it.reserved_quantity} /> : null}
            <Row label="Location" value={it.bay_rack_location} />
          </Card>
        ))}
      </Section>

      <Modal visible={!!qr} transparent animationType="fade" onRequestClose={() => setQr(null)}>
        <Pressable onPress={() => setQr(null)} style={{ flex: 1, backgroundColor: 'rgba(0,0,0,0.75)', alignItems: 'center', justifyContent: 'center', padding: 24 }}>
          {qr ? (
            <View style={{ backgroundColor: '#fff', borderRadius: 18, padding: 20, alignItems: 'center' }}>
              <Text style={{ fontWeight: '900', fontSize: 20, color: '#0f172a' }}>{qr.pass_token}</Text>
              <Text style={{ color: '#475569', marginBottom: 10 }}>{qr.pass_type} · {qr.warehouse_title}</Text>
              <Image source={{ uri: qr.qr_image }} style={{ width: 240, height: 240 }} />
              <Text style={{ color: '#475569', marginTop: 10, textAlign: 'center' }}>Show this at the warehouse gate. Tap anywhere to close.</Text>
            </View>
          ) : null}
        </Pressable>
      </Modal>
    </Screen>
  );
}

/* ---------------- Add stock entry ---------------- */
export function AddStock({ onDone }) {
  const { pop, push } = useApp();
  const inv = useInventory();
  const bookings = (inv.data && inv.data.active_bookings) || [];
  const [f, setF] = useState({ booking_id: null, item_name: '', category: '', unit_type: 'CARTOON', quantity: '', unit_value_npr: '', bay_code: '', rack_code: '' });
  const [busy, setBusy] = useState(false);
  const set = (k) => (v) => setF((cur) => ({ ...cur, [k]: v }));
  useEffect(() => { if (!f.booking_id && bookings.length) set('booking_id')(bookings[0].booking_id); }, [bookings.length]); // eslint-disable-line

  async function save() {
    const b = bookings.find((x) => x.booking_id === f.booking_id);
    if (!b) return Alert.alert('Choose space', 'Pick the warehouse booking for this stock.');
    if (!f.item_name.trim() || !int(f.quantity)) return Alert.alert('Missing', 'Enter the item name and quantity.');
    setBusy(true);
    try {
      const d = await post('/api/warehouses/my-inventory', {
        warehouse_id: b.warehouse_id, booking_id: b.booking_id, item_name: f.item_name.trim(), category: f.category.trim() || undefined,
        unit_type: f.unit_type, quantity: int(f.quantity), unit_value_npr: num(f.unit_value_npr),
        bay_code: f.bay_code.trim() || undefined, rack_code: f.rack_code.trim() || undefined,
      });
      Alert.alert('Saved', d.message);
      if (onDone) onDone();
      pop();
      showInsuranceWarning(push, d.insurance_warning, b.warehouse_id);
    } catch (e) {
      Alert.alert('Could not save', e.message);
    } finally {
      setBusy(false);
    }
  }

  return (
    <Screen>
      <LoadState q={inv} />
      {bookings.length ? (
        <Card>
          <Choice label="Warehouse" value={f.booking_id} onChange={set('booking_id')} options={bookings.map((b) => ({ value: b.booking_id, label: b.warehouse_title }))} />
          <Field label="Item name *" value={f.item_name} onChangeText={set('item_name')} autoCapitalize="sentences" placeholder="e.g. Wai Wai noodles" />
          <Field label="Category" value={f.category} onChangeText={set('category')} autoCapitalize="sentences" placeholder="e.g. FMCG, Electronics" />
          <Choice label="Packed as" value={f.unit_type} onChange={set('unit_type')} options={UNIT_TYPES} />
          <Field label="Quantity *" value={f.quantity} onChangeText={set('quantity')} keyboardType="number-pad" />
          <Field label="Value of one unit (Rs.)" value={f.unit_value_npr} onChangeText={set('unit_value_npr')} keyboardType="numeric" hint="Used to check that your insurance covers all your goods." />
          <View style={{ flexDirection: 'row', gap: 8 }}>
            <Field style={{ flex: 1 }} label="Bay" value={f.bay_code} onChangeText={set('bay_code')} autoCapitalize="characters" />
            <Field style={{ flex: 1 }} label="Rack" value={f.rack_code} onChangeText={set('rack_code')} autoCapitalize="characters" />
          </View>
          <Muted style={{ marginBottom: 6 }}>You can change this entry until a gate pass uses it. QR stickers are made for each unit.</Muted>
          <Button title="Save stock" onPress={save} loading={busy} />
        </Card>
      ) : (!inv.loading && <Banner kind="warn">You have no active warehouse booking yet.</Banner>)}
    </Screen>
  );
}

/* ---------------- Stock entry: QR stickers ---------------- */
export function StockLabels({ item, onDone }) {
  const { pop } = useApp();
  const [page, setPage] = useState(1);
  const q = useLoad(() => get(`/api/warehouses/my-inventory/${item.id}/qr-labels`, { page, per_page: 12 }), [page]);
  const stickers = (q.data && q.data.stickers) || [];
  const pg = (q.data && q.data.pagination) || {};
  const batch = (q.data && q.data.batch) || {};
  const [opt, setOpt] = useState({ which: 'all', size: 'a4', frm: '', to: '', pallet: '', box: '' });
  const [busy, setBusy] = useState('');
  const setO = (k) => (v) => setOpt((cur) => ({ ...cur, [k]: v }));

  async function download() {
    setBusy('pdf');
    try {
      const d = await post(`/api/labels/stock/${item.id}/link`, {
        which: opt.which, size: opt.size, pallet_size: int(opt.pallet) || 0,
        frm: opt.which === 'range' ? int(opt.frm) : undefined, to: opt.which === 'range' ? int(opt.to) : undefined,
      });
      await openLink(d.url);
    } catch (e) { Alert.alert('Could not make the PDF', e.message); } finally { setBusy(''); }
  }

  async function reprint() {
    const n = int(opt.box);
    if (!n) return Alert.alert('Box number', 'Type the number of the box with the torn sticker (e.g. 7).');
    setBusy('reprint');
    try {
      const d = await post(`/api/labels/stock/${item.id}/boxes/${n}/reprint`);
      Alert.alert('New sticker made', d.message, [{ text: 'Later' }, { text: 'Print it now', onPress: async () => {
        try { const l = await post(`/api/labels/stock/${item.id}/link`, { which: 'one', box: n, size: opt.size }); await openLink(l.url); }
        catch (e) { Alert.alert('Could not open', e.message); }
      } }]);
      q.reload();
    } catch (e) { Alert.alert('Could not reprint', e.message); } finally { setBusy(''); }
  }

  async function remove() {
    try {
      const d = await del(`/api/warehouses/my-inventory/${item.id}`);
      Alert.alert('Deleted', d.message || 'Stock entry removed.');
      if (onDone) onDone();
      pop();
    } catch (e) { Alert.alert('Could not delete', e.message); }
  }

  return (
    <Screen onRefresh={q.reload} refreshing={q.loading}>
      <Card>
        <H2>{item.item_name}</H2>
        <Row label="SKU" value={item.sku_code} />
        <Row label="Warehouse" value={item.warehouse_title} />
        <Row label="Free to send out" value={item.available_quantity} strong />
        {item.expected_quantity ? <Row label="Waiting to be checked in" value={item.expected_quantity} /> : null}
        <Row label="Insurance" value={String(batch.insurance_status || '-').replace(/_/g, ' ')} />
        {!item.is_locked ? <Button small kind="danger" title="Delete this entry" onPress={() => Alert.alert('Delete?', 'Remove this stock entry?', [{ text: 'No' }, { text: 'Delete', style: 'destructive', onPress: remove }])} /> : null}
      </Card>
      <Card>
        <H2>Print stickers</H2>
        <Muted style={{ marginBottom: 8 }}>One QR sticker for each box. Stick them before the truck leaves, so the warehouse can scan each box in.</Muted>
        <Choice label="Which stickers?" value={opt.which} onChange={setO('which')} options={[
          { value: 'all', label: 'All' }, { value: 'new', label: 'Not printed yet' }, { value: 'range', label: 'Box numbers…' }]} />
        {opt.which === 'range' ? (
          <View style={{ flexDirection: 'row', gap: 8 }}>
            <Field style={{ flex: 1 }} label="From box" value={opt.frm} onChangeText={setO('frm')} keyboardType="number-pad" />
            <Field style={{ flex: 1 }} label="To box" value={opt.to} onChangeText={setO('to')} keyboardType="number-pad" />
          </View>
        ) : null}
        <Choice label="Paper" value={opt.size} onChange={setO('size')} options={[
          { value: 'a4', label: 'A4 sheet (24)' }, { value: 'r50', label: 'Label roll 50×25' }, { value: 'r100', label: 'Label roll 100×50' }]} />
        <Field label="Boxes per pallet (optional)" value={opt.pallet} onChangeText={setO('pallet')} keyboardType="number-pad"
          hint="Adds one pallet QR for every this many boxes. Scanning it checks in all its boxes." />
        <Button title="⬇ Download sticker PDF" onPress={download} loading={busy === 'pdf'} />
        <View style={{ flexDirection: 'row', gap: 8, alignItems: 'flex-end', marginTop: 10 }}>
          <Field style={{ flex: 1 }} label="Sticker torn? Box number" value={opt.box} onChangeText={setO('box')} keyboardType="number-pad" />
          <Button small kind="light" title="New sticker" onPress={reprint} loading={busy === 'reprint'} style={{ marginBottom: 12 }} />
        </View>
      </Card>
      <Section title={`QR stickers ${pg.total_stickers ? `(${pg.total_stickers})` : ''}`}>
        <LoadState q={q} empty={!stickers.length} emptyText="No stickers." />
        <View style={{ flexDirection: 'row', flexWrap: 'wrap', gap: 10 }}>
          {stickers.map((s) => (
            <View key={s.unit_id || s.serial} style={{ width: '47%', backgroundColor: '#fff', borderRadius: 12, padding: 8, alignItems: 'center', borderWidth: 1, borderColor: C.border }}>
              {s.qr_data_uri ? <Image source={{ uri: s.qr_data_uri }} style={{ width: 120, height: 120 }} /> : null}
              <Text style={{ fontSize: 11, fontWeight: '800', color: '#0f172a' }} numberOfLines={1}>{s.serial}</Text>
              <Text style={{ fontSize: 10, color: '#475569' }}>{s.label_badge || `${s.unit_index}/${s.unit_total}`}</Text>
            </View>
          ))}
        </View>
        {pg.total_pages > 1 ? (
          <View style={{ flexDirection: 'row', gap: 8, marginTop: 10 }}>
            <Button small kind="light" style={{ flex: 1 }} title="‹ Previous" disabled={page <= 1} onPress={() => setPage(page - 1)} />
            <Button small kind="light" style={{ flex: 1 }} title={`Next › (${page}/${pg.total_pages})`} disabled={page >= pg.total_pages} onPress={() => setPage(page + 1)} />
          </View>
        ) : null}
      </Section>
    </Screen>
  );
}

/* ---------------- Saved address picker (used by inbound / dispatch) ---------------- */
function AddressPicker({ onPick }) {
  const q = useLoad(() => get('/api/warehouses/saved-addresses'));
  const list = q.data || [];
  if (!list.length) return null;
  return (
    <Choice label="Saved addresses" value={null} onChange={(id) => { const a = list.find((x) => x.id === id); if (a) onPick(a); }}
      options={list.map((a) => ({ value: a.id, label: a.label }))} />
  );
}

/* ---------------- Bring goods in (own vehicle or KTM truck) ---------------- */
export function Inbound({ onDone }) {
  const { pop, push } = useApp();
  const inv = useInventory();
  const bookings = (inv.data && inv.data.active_bookings) || [];
  const [bid, setBid] = useState(null);
  const b = bookings.find((x) => x.booking_id === bid) || bookings[0];
  const cover = useLoad(() => (b ? get('/api/insurance/cover-status', { warehouse_id: b.warehouse_id }) : Promise.resolve(null)), [b && b.warehouse_id]);
  const [mode, setMode] = useState('own');
  const [f, setF] = useState({ vehicle_plate: '', driver_name: '', pallet_count: '1', links: [], value: '', pickup_address: '', pickup_contact_phone: '', cargo_description: '', truck: 'mini_truck', distance: '', fare: '',
    expected_date: '', supplier_name: '', supplier_phone: '', supplier_address: '', driver_phone: '', notes: '', doc1: '', doc2: '', doc3: '' });
  const [busy, setBusy] = useState(false);
  const set = (k) => (v) => setF((cur) => ({ ...cur, [k]: v }));
  const stock = ((inv.data && inv.data.items) || []).filter((i) => b && i.warehouse_id === b.warehouse_id && !i.has_active_lock && Number(i.expected_quantity) > 0);
  const cs = cover.data;

  async function submit() {
    if (!b) return;
    setBusy(true);
    try {
      let d;
      const links = f.links.map((id) => ({ stock_item_id: id }));
      if (mode === 'assist') {
        if (!f.cargo_description.trim()) throw new Error('Write what is coming (e.g. 300 cartons noodles).');
        const docs = [['Paper 1', f.doc1], ['Paper 2', f.doc2], ['Paper 3', f.doc3]].filter(([, u]) => u).map(([name, url]) => ({ name, url }));
        d = await post('/api/inbound-assist', {
          warehouse_id: b.warehouse_id, goods_description: f.cargo_description.trim(), quantity: int(f.pallet_count) || 1,
          declared_value_npr: num(f.value), expected_date: f.expected_date.trim() || undefined,
          supplier_name: f.supplier_name.trim() || undefined, supplier_phone: f.supplier_phone.trim() || undefined,
          supplier_address: f.supplier_address.trim() || undefined, vehicle_plate: f.vehicle_plate.trim() || undefined,
          driver_name: f.driver_name.trim() || undefined, driver_phone: f.driver_phone.trim() || undefined,
          documents: docs, notes: f.notes.trim() || undefined,
        });
      } else if (mode === 'own') {
        if (!f.vehicle_plate.trim() || !f.driver_name.trim()) throw new Error('Enter the vehicle number and driver name.');
        d = await post('/api/warehouses/gate-passes/multi-vehicle', {
          warehouse_id: b.warehouse_id, booking_id: b.booking_id, movement_type: 'INWARD', declared_value_npr: num(f.value),
          vehicles: [{ vehicle_plate: f.vehicle_plate.trim(), driver_name: f.driver_name.trim(), pallet_count: int(f.pallet_count) || 1, linked_stock_entries: links }],
        });
      } else {
        if (!f.pickup_address.trim() || !f.cargo_description.trim()) throw new Error('Enter the pickup address and what the goods are.');
        d = await post('/api/warehouses/inbound/ktm-truck', {
          warehouse_id: b.warehouse_id, booking_id: b.booking_id, pickup_address: f.pickup_address.trim(),
          pickup_contact_phone: f.pickup_contact_phone.trim() || undefined, cargo_description: f.cargo_description.trim(),
          pallet_count: int(f.pallet_count) || 1, linked_stock_entries: links, declared_value_npr: num(f.value),
          required_vehicle_category: f.truck, estimated_distance_km: num(f.distance), client_offered_fare_npr: num(f.fare),
        });
      }
      Alert.alert('Done', d.message);
      if (onDone) onDone();
      pop();
      showInsuranceWarning(push, d.insurance_warning, b.warehouse_id);
    } catch (e) {
      Alert.alert('Could not continue', e.message);
    } finally {
      setBusy(false);
    }
  }

  if (!bookings.length) {
    return <Screen><LoadState q={inv} />{!inv.loading && <Banner kind="warn">You need an active warehouse booking first.</Banner>}</Screen>;
  }
  return (
    <Screen onRefresh={() => { inv.reload(); cover.reload(); }} refreshing={inv.loading}>
      <Card>
        <Choice label="Into which warehouse?" value={b.booking_id} onChange={setBid} options={bookings.map((x) => ({ value: x.booking_id, label: x.warehouse_title }))} />
        {cs && cs.needs_first_insurance_request ? (
          <View>
            <Banner kind="error">Stock insurance is needed before your first goods come into this warehouse. Send a request first — you can pay for it later.</Banner>
            <Button kind="amber" title="Request insurance" onPress={() => push('Insurance', { title: 'Insurance', prefillWarehouseId: b.warehouse_id, onDone: cover.reload })} />
          </View>
        ) : null}
        {cs && cs.has_insurance_request ? (
          <Muted>Insured: {money(cs.covered_value_npr)}{cs.covered_quantity ? ` · ${cs.covered_quantity} units` : ''} — stored now: {cs.stored_quantity} units</Muted>
        ) : null}
        {cs && cs.warning ? <Banner kind="warn">{cs.warning}</Banner> : null}
      </Card>

      {cs && !cs.needs_first_insurance_request ? (
        <Card>
          <Choice label="How will the goods come?" value={mode} onChange={setMode} options={[{ value: 'own', label: 'My own vehicle' }, { value: 'ktm', label: 'Book a KTM truck' }, { value: 'assist', label: 'Ask the in-charge' }]} />
          {mode === 'assist' ? (
            <View>
              <Muted style={{ marginBottom: 8 }}>No time? The warehouse in-charge arranges it with your supplier and issues the gate pass. Add photos of the invoice, challan or packing list.</Muted>
              <Field label="What is coming? *" value={f.cargo_description} onChangeText={set('cargo_description')} autoCapitalize="sentences" />
              <Field label="Expected date (YYYY-MM-DD)" value={f.expected_date} onChangeText={set('expected_date')} placeholder="2026-12-10" />
              <Field label="Supplier name" value={f.supplier_name} onChangeText={set('supplier_name')} autoCapitalize="words" />
              <Field label="Supplier phone" value={f.supplier_phone} onChangeText={set('supplier_phone')} keyboardType="phone-pad" />
              <Field label="Supplier address" value={f.supplier_address} onChangeText={set('supplier_address')} autoCapitalize="sentences" />
              <Field label="Truck number (if known)" value={f.vehicle_plate} onChangeText={set('vehicle_plate')} autoCapitalize="characters" />
              <Field label="Driver name / phone (if known)" value={f.driver_name} onChangeText={set('driver_name')} autoCapitalize="words" />
              {f.driver_name ? <Field label="Driver phone" value={f.driver_phone} onChangeText={set('driver_phone')} keyboardType="phone-pad" /> : null}
              <PhotoField label="Invoice / bill" value={f.doc1} onChange={set('doc1')} category="INBOUND_DOCUMENT" />
              <PhotoField label="Challan / packing list" value={f.doc2} onChange={set('doc2')} category="INBOUND_DOCUMENT" />
              <PhotoField label="Other paper" value={f.doc3} onChange={set('doc3')} category="INBOUND_DOCUMENT" />
              <Field label="Instructions for the in-charge" value={f.notes} onChangeText={set('notes')} multiline />
            </View>
          ) : mode === 'own' ? (
            <View>
              <Field label="Vehicle number *" value={f.vehicle_plate} onChangeText={set('vehicle_plate')} autoCapitalize="characters" placeholder="BA 2 KHA 1234" />
              <Field label="Driver name *" value={f.driver_name} onChangeText={set('driver_name')} autoCapitalize="words" />
            </View>
          ) : (
            <View>
              <AddressPicker onPick={(a) => setF((cur) => ({ ...cur, pickup_address: a.address, pickup_contact_phone: a.contact_phone || cur.pickup_contact_phone }))} />
              <Field label="Pickup address *" value={f.pickup_address} onChangeText={set('pickup_address')} autoCapitalize="sentences" />
              <Field label="Contact phone at pickup" value={f.pickup_contact_phone} onChangeText={set('pickup_contact_phone')} keyboardType="phone-pad" />
              <Field label="What are the goods? *" value={f.cargo_description} onChangeText={set('cargo_description')} autoCapitalize="sentences" />
              <Choice label="Truck size" value={f.truck} onChange={set('truck')} options={TRUCKS} />
              <Field label="Distance (km, approx.)" value={f.distance} onChangeText={set('distance')} keyboardType="numeric" />
              <Field label="Your offered fare (Rs., optional)" value={f.fare} onChangeText={set('fare')} keyboardType="numeric" />
              <Muted style={{ marginBottom: 8 }}>When a carrier accepts, the gate pass fills in the truck and driver by itself. The driver shows its QR at the gate.</Muted>
            </View>
          )}
          <Field label="Number of pallets / packages" value={f.pallet_count} onChangeText={set('pallet_count')} keyboardType="number-pad" />
          {stock.length && mode !== 'assist' ? (
            <MultiChoice label="Stock entries on this vehicle (optional)" value={f.links} onChange={set('links')}
              options={stock.map((i) => ({ value: i.id, label: `${i.item_name} (${i.expected_quantity} coming)` }))} />
          ) : null}
          {!f.links.length || mode === 'assist' ? <Field label="Value of these goods (Rs.)" value={f.value} onChangeText={set('value')} keyboardType="numeric" hint="Helps check your insurance cover." /> : null}
          <Button kind="amber" title={mode === 'own' ? 'Create gate pass' : mode === 'assist' ? 'Send to the in-charge' : 'Book KTM truck'} onPress={submit} loading={busy} />
        </Card>
      ) : null}
    </Screen>
  );
}

/* ---------------- Send goods out ---------------- */
export function Dispatch({ onDone }) {
  const { pop } = useApp();
  const inv = useInventory();
  const items = ((inv.data && inv.data.items) || []).filter((i) => Number(i.available_quantity) > 0 && !i.has_active_lock);
  const [sid, setSid] = useState(null);
  const it = items.find((x) => x.id === sid) || items[0];
  const [mode, setMode] = useState('SELF_PICKUP');
  const [f, setF] = useState({ quantity: '', all: false, vehicle_plate: '', driver_name: '', destination_address: '', consignee_name: '', consignee_phone: '', truck: 'mini_truck', distance: '', fare: '' });
  const [busy, setBusy] = useState(false);
  const set = (k) => (v) => setF((cur) => ({ ...cur, [k]: v }));

  async function submit() {
    if (!it) return;
    const qty = f.all ? it.available_quantity : int(f.quantity);
    if (!qty) return Alert.alert('Quantity', 'How many units should go out?');
    if (mode === 'KTM_FREIGHT' && !f.destination_address.trim()) return Alert.alert('Address', 'Where should the truck deliver?');
    setBusy(true);
    try {
      const d = await post('/api/warehouses/my-inventory/dispatch', {
        stock_item_id: it.id, quantity: qty, dispatch_all: !!f.all, dispatch_mode: mode,
        vehicle_plate: mode === 'SELF_PICKUP' ? (f.vehicle_plate.trim() || undefined) : undefined,
        driver_name: mode === 'SELF_PICKUP' ? (f.driver_name.trim() || undefined) : undefined,
        destination_address: f.destination_address.trim() || undefined, consignee_name: f.consignee_name.trim() || undefined,
        consignee_phone: f.consignee_phone.trim() || undefined, required_vehicle_category: f.truck,
        estimated_distance_km: num(f.distance), client_offered_fare_npr: num(f.fare),
      });
      Alert.alert('Done', d.message);
      if (onDone) onDone();
      pop();
    } catch (e) {
      Alert.alert('Could not send out', e.message);
    } finally {
      setBusy(false);
    }
  }

  return (
    <Screen onRefresh={inv.reload} refreshing={inv.loading}>
      <LoadState q={inv} empty={!items.length} emptyText="Nothing is free to send out yet. Goods can go out only after the warehouse in-charge checks them in." />
      {it ? (
        <Card>
          <Choice label="Which stock?" value={it.id} onChange={setSid} options={items.map((i) => ({ value: i.id, label: `${i.item_name} (${i.available_quantity})` }))} />
          <Choice label="How much?" value={f.all} onChange={set('all')} options={[{ value: false, label: 'Some' }, { value: true, label: `All ${it.available_quantity}` }]} />
          {!f.all ? <Field label="Quantity" value={f.quantity} onChangeText={set('quantity')} keyboardType="number-pad" /> : null}
          <Choice label="Who carries it?" value={mode} onChange={setMode} options={[{ value: 'SELF_PICKUP', label: 'My own vehicle' }, { value: 'KTM_FREIGHT', label: 'KTM truck delivers' }]} />
          {mode === 'SELF_PICKUP' ? (
            <View>
              <Field label="Vehicle number" value={f.vehicle_plate} onChangeText={set('vehicle_plate')} autoCapitalize="characters" />
              <Field label="Driver name" value={f.driver_name} onChangeText={set('driver_name')} autoCapitalize="words" />
            </View>
          ) : (
            <View>
              <AddressPicker onPick={(a) => setF((cur) => ({ ...cur, destination_address: a.address, consignee_name: a.contact_name, consignee_phone: a.contact_phone }))} />
              <Field label="Deliver to *" value={f.destination_address} onChangeText={set('destination_address')} autoCapitalize="sentences" />
              <Field label="Receiver name" value={f.consignee_name} onChangeText={set('consignee_name')} autoCapitalize="words" />
              <Field label="Receiver phone" value={f.consignee_phone} onChangeText={set('consignee_phone')} keyboardType="phone-pad" />
              <Choice label="Truck size" value={f.truck} onChange={set('truck')} options={TRUCKS} />
              <Field label="Distance (km, approx.)" value={f.distance} onChangeText={set('distance')} keyboardType="numeric" />
              <Field label="Your offered fare (Rs., optional)" value={f.fare} onChangeText={set('fare')} keyboardType="numeric" />
            </View>
          )}
          <Button title="Create outward gate pass" onPress={submit} loading={busy} />
        </Card>
      ) : null}
    </Screen>
  );
}
