import React, { useEffect, useState } from 'react';
import { Alert, View } from 'react-native';
import { del, get, post, put } from '../../api/client';
import Menu from '../common/Menu';
import { useApp } from '../../context';
import {
  Badge, Banner, Button, Card, Choice, Field, FormModal, H2, LoadState, Muted, MultiChoice, P, Row, Screen, Tabs, confirm, money, useLive, useLoad,
} from '../../ui/kit';
import { PhotoField, VehiclePapers } from '../../ui/photo';
import { CommissionCard } from '../../ui/commission';

const VEHICLES = [
  { value: 'TWO_WHEELER', label: 'Bike' }, { value: 'THREE_WHEELER', label: 'Tempo' }, { value: 'MINI_TRUCK', label: 'Mini truck' },
  { value: 'MEDIUM_PICKUP', label: 'Pickup' }, { value: 'SIX_WHEELER', label: '6-wheeler' }, { value: 'TEN_WHEELER', label: '10-wheeler' },
  { value: 'CONTAINER_TRAILER', label: 'Container' },
];

// Used until the server's own list has loaded.
const LICENCES = ['Category A (Motorcycle / Courier Bike)', 'Category K (Scooter / Moped)', 'Category B (Van / Pickup / Light 4-Wheeler)',
  'Category C (Tempo / Auto-rickshaw)', 'Category F (Minibus / Mini-Truck)', 'Category G (Heavy / Multi-Axle Truck)', 'Category H (Tractor / Trailer)'];

export default function FleetHome() {
  const { t } = useApp();
  const fleet = useLoad(() => get('/api/fleet/my-fleet'));
  return (
    <Tabs tabs={[
      { key: 'jobs', label: t('jobs'), render: () => <JobsTab fleet={fleet} /> },
      { key: 'fleet', label: t('fleet'), render: () => <FleetTab fleet={fleet} /> },
      { key: 'earnings', label: t('earnings'), render: () => <EarningsTab /> },
      { key: 'more', label: t('more'), render: () => <FleetMore /> },
    ]} />
  );
}
FleetHome.menuTab = 'more';

function pickFirst(list, key = 'id') {
  return list && list.length ? list[0][key] : undefined;
}

/* ---------------- Jobs: open requests + my active trips ---------------- */
function JobsTab({ fleet }) {
  const q = useLoad(() => get('/api/fleet/dispatch-orders'));
  useEffect(() => { const id = setInterval(() => q.reload(), 20000); return () => clearInterval(id); }, []); // eslint-disable-line react-hooks/exhaustive-deps
  const [accepting, setAccepting] = useState(null); // {order, mode:'accept'|'assign'|'breakdown'}
  const [sel, setSel] = useState({});
  const [skipped, setSkipped] = useState([]);       // hidden until the app is opened again
  const vehicles = (fleet.data && fleet.data.vehicles) || [];
  const drivers = (fleet.data && fleet.data.drivers) || [];
  const list = q.data || [];
  const openAll = list.filter((o) => String(o.status).toUpperCase() === 'REQUESTED' && !o.offered_to_me);
  const open = openAll.filter((o) => !skipped.includes(o.id));
  // Only the vehicles that can carry the job can be chosen when accepting it.
  const canTake = (o) => (o.matching_vehicle_ids && o.matching_vehicle_ids.length ? vehicles.filter((v) => o.matching_vehicle_ids.includes(v.id)) : vehicles);
  const forMe = list.filter((o) => String(o.status).toUpperCase() === 'REQUESTED' && o.offered_to_me);

  async function decline(o) {
    if (!(await confirm('Decline booking?', `${o.order_number} goes to the next vehicle.`))) return;
    try { const r = await post(`/api/freight/offers/${o.id}/decline`); Alert.alert('Declined', r.message); q.reload(); }
    catch (e) { Alert.alert('Could not decline', e.message); }
  }
  const mine = list.filter((o) => String(o.status).toUpperCase() !== 'REQUESTED');

  function start(order, mode) {
    // The driver who is on the picked vehicle comes first, not just the first driver in the list.
    const vid = order.offered_to_me ? order.offered_vehicle_id : (canTake(order).find((v) => drivers.some((x) => x.assigned_vehicle_id === v.id)) || {}).id || pickFirst(canTake(order));
    const onIt = drivers.find((x) => x.assigned_vehicle_id === vid);
    setSel({ vehicle_id: vid, driver_id: onIt ? onIt.id : pickFirst(drivers), note: '' });
    setAccepting({ order, mode });
  }

  async function submit() {
    const { order, mode } = accepting;
    try {
      let r;
      if (mode === 'accept') r = await post(`/api/fleet/dispatch-orders/${order.id}/accept`, undefined, { vehicle_id: sel.vehicle_id, driver_id: sel.driver_id });
      else if (mode === 'breakdown') {
        if (String(sel.note || '').trim().length < 5) throw new Error('Say what happened (at least 5 letters).');
        r = await post(`/api/fleet/dispatch-orders/${order.id}/reassign`, { new_vehicle_id: sel.vehicle_id, new_driver_id: sel.driver_id, breakdown_reason: sel.note.trim() });
      }
      else r = await post(`/api/fleet/dispatch-orders/${order.id}/assign`, undefined, { vehicle_id: sel.vehicle_id, driver_id: sel.driver_id });
      Alert.alert('Done', r.message || 'Saved.');
      setAccepting(null);
      q.reload();
    } catch (e) { Alert.alert('Could not complete', e.message); }
  }

  async function cash(o) {
    if (!(await confirm('Cash collected?', `Did your driver collect ${money(o.agreed_fare_npr || o.gross_fare_npr)} in cash for ${o.order_number}?`))) return;
    try {
      const r = await post(`/api/fleet/orders/${o.id}/cash-collected`);
      Alert.alert('Saved', r.message);
      q.reload();
    } catch (e) { Alert.alert('Could not save', e.message); }
  }

  if (q.error && /KYC/i.test(q.error)) {
    return <Screen><Banner kind="warn">{q.error}</Banner></Screen>;
  }

  // The form gets the whole page: under the list it was easy to miss, and a booking waits only 10 minutes.
  if (accepting) return <Screen>{(
        <Card style={{ borderColor: '#f59e0b', borderWidth: 2 }}>
          <H2>{{ assign: 'Change driver / vehicle', breakdown: 'Breakdown: send another truck', accept: 'Accept job' }[accepting.mode]} — {accepting.order.order_number}</H2>
          {accepting.mode === 'breakdown' ? <Muted style={{ marginBottom: 8 }}>The goods move to the new truck and driver. The client and KTM-WDC are told.</Muted> : null}
          {accepting.order.offered_to_me && accepting.mode === 'accept' ? <Muted style={{ marginBottom: 6 }}>The client picked {accepting.order.offered_vehicle_plate}. Choose who drives it.</Muted> : null}
          {(accepting.order.offered_to_me && accepting.mode === 'accept') ? null : vehicles.length ? <Choice label="Vehicle" value={sel.vehicle_id} onChange={(v) => setSel({ ...sel, vehicle_id: v })} options={(accepting.mode === 'accept' ? canTake(accepting.order) : vehicles).map((v) => ({ value: v.id, label: v.license_plate }))} /> : <Banner kind="warn">Add a vehicle in the Fleet tab first.</Banner>}
          {drivers.length ? <Choice label="Driver" value={sel.driver_id} onChange={(v) => setSel({ ...sel, driver_id: v })} options={drivers.map((d) => ({ value: d.id, label: d.full_name }))} /> : <Banner kind="warn">Add a driver in the Fleet tab first.</Banner>}
          {accepting.mode === 'breakdown' && (
            <Field label="What happened? *" value={sel.note} onChangeText={(v) => setSel({ ...sel, note: v })} placeholder="e.g. Engine failure near Naubise" />
          )}
          <View style={{ flexDirection: 'row', gap: 8 }}>
            <Button kind="light" title="Cancel" onPress={() => setAccepting(null)} style={{ flex: 1 }} />
            <Button title="Confirm" onPress={submit} style={{ flex: 1 }} disabled={!vehicles.length || !drivers.length} />
          </View>
        </Card>
  )}</Screen>;

  return (
    <Screen onRefresh={() => { q.reload(); fleet.reload(); }} refreshing={q.loading}>
      <CommissionCard c={fleet.data && fleet.data.commission_limit} who="fleet" onPaid={fleet.reload} quiet />
      <LoadState q={q} empty={!list.length} emptyText="No freight jobs right now. Pull down to refresh." />
      {forMe.length ? <H2>Booked for your vehicles</H2> : null}
      {forMe.map((o) => (
        <Card key={o.id} style={{ borderColor: '#f59e0b', borderWidth: 2 }}>
          <View style={{ flexDirection: 'row', justifyContent: 'space-between' }}>
            <P style={{ fontWeight: '800' }}>{o.order_number}</P>
            <Badge text={`${Math.ceil((o.offer_seconds_left || 0) / 60)} MIN LEFT`} />
          </View>
          <Muted numberOfLines={2}>{o.pickup_address} → {o.delivery_address}</Muted>
          <Row label="Vehicle picked" value={o.offered_vehicle_plate || '-'} />
          <Row label="Goods" value={`${o.cargo_description || '-'} ${o.cargo_weight_kg ? `(${o.cargo_weight_kg} kg)` : ''}`} />
          <Row label="Distance" value={o.total_distance_km ? `${o.total_distance_km} km` : '-'} />
          <Row label="Your price" value={money(o.agreed_fare_npr)} strong />
          <Row label="You keep" value={money(o.net_fleet_earnings_npr)} />
          {o.accept_stopped ? <Banner kind="warn">Pay the commission to accept rides.</Banner> : null}
          <View style={{ flexDirection: 'row', gap: 8 }}>
            {o.accept_stopped ? null : <Button small kind="green" title="Accept" onPress={() => start(o, 'accept')} style={{ flex: 1 }} />}
            <Button small kind="light" title="Decline" onPress={() => decline(o)} style={{ flex: 1 }} />
          </View>
        </Card>
      ))}
      {mine.length ? <H2>My trips</H2> : null}
      {mine.map((o) => (
        <Card key={o.id}>
          <View style={{ flexDirection: 'row', justifyContent: 'space-between' }}>
            <P style={{ fontWeight: '800' }}>{o.order_number}</P>
            <Badge text={o.status} />
          </View>
          <Muted numberOfLines={2}>{o.pickup_address} → {o.delivery_address}</Muted>
          <Row label="Driver / vehicle" value={`${o.driver_name || '-'} · ${o.vehicle_plate || '-'}`} />
          <Row label="Payment" value={{ PAID: 'Paid to KTM-WDC', SUBMITTED: 'Payment being checked', CASH_COLLECTED: 'Cash received' }[String(o.client_payment_status).toUpperCase()] || 'Not paid yet'} />
          <Row label="Fare" value={money(o.agreed_fare_npr || o.gross_fare_npr)} strong />
          <Row label="You keep" value={money(o.net_fleet_earnings_npr)} />
          <View style={{ flexDirection: 'row', flexWrap: 'wrap', gap: 8 }}>
            {String(o.status).toUpperCase() === 'ASSIGNED' && <Button small kind="light" title="Change driver" onPress={() => start(o, 'assign')} />}
            {['PICKUP_IN_PROGRESS', 'IN_TRANSIT'].includes(String(o.status).toUpperCase()) && <Button small kind="danger" title="Breakdown — hand over" onPress={() => start(o, 'breakdown')} />}
             {o.can_mark_cash ? <Button small kind="light" title="Cash collected" onPress={() => cash(o)} /> : null}
          </View>
        </Card>
      ))}
      {open.length ? <H2 style={{ marginTop: 8 }}>New jobs for your vehicles</H2> : null}
      {open.map((o) => (
        <Card key={o.id}>
          <P style={{ fontWeight: '800' }}>{o.order_number} · {String(o.required_vehicle_category || '').replace(/_/g, ' ')}</P>
          <Muted numberOfLines={2}>{o.pickup_address} → {o.delivery_address}</Muted>
          <Row label="Goods" value={`${o.cargo_description || '-'} ${o.cargo_weight_kg ? `(${o.cargo_weight_kg} kg)` : ''}`} />
          <Row label="Distance" value={o.total_distance_km ? `${o.total_distance_km} km` : '-'} />
          <Row label="Fare" value={money(o.agreed_fare_npr)} strong />
          <Row label="You keep" value={money(o.net_fleet_earnings_npr)} />
          {o.accept_stopped ? <Banner kind="warn">Pay the commission to accept rides.</Banner> : (
            <View style={{ flexDirection: 'row', gap: 8 }}>
              <Button small kind="green" title="Accept" onPress={() => start(o, 'accept')} style={{ flex: 1 }} />
              <Button small kind="light" title="Skip" onPress={() => setSkipped((x) => [...x, o.id])} style={{ flex: 1 }} />
            </View>
          )}
        </Card>
      ))}
      {open.length < openAll.length ? <Button small kind="ghost" title={`Show ${openAll.length - open.length} skipped job${openAll.length - open.length > 1 ? 's' : ''} again`} onPress={() => setSkipped([])} /> : null}
    </Screen>
  );
}

/* ---------------- Fleet: vehicles + drivers ---------------- */
function FleetTab({ fleet }) {
  const { push } = useApp();
  const [pinFor, setPinFor] = useState(null);
  useLive(fleet.reload, 30);
  const d = fleet.data || {};
  const vehicles = d.vehicles || [];
  const drivers = d.drivers || [];
  const [text, setText] = useState('');
  const [open, setOpen] = useState({});            // which list shows everything
  const key = (x) => String(x || '').toLowerCase().replace(/[\s.\-_]+/g, '');
  const words = text.trim().split(/\s+/).map(key).filter(Boolean);
  const hit = (parts) => { const all = parts.map(key).join('|'); return all.includes(key(text)) || words.every((w) => all.includes(w)); };
  const foundV = vehicles.filter((v) => hit([v.license_plate, v.model_name, v.category]));
  const foundD = drivers.filter((x) => hit([x.full_name, x.phone_number, x.license_number, ...[x.assigned_vehicle_id, ...(x.more_vehicle_ids || [])].map((id) => (vehicles.find((v) => v.id === id) || {}).license_plate)]));
  const short = (name, list) => (words.length || open[name] ? list : list.slice(0, 3));
  const more = (name, list) => (!words.length && list.length > 3
    ? <Button small kind="light" title={open[name] ? 'Show less' : `Show all (${list.length})`} onPress={() => setOpen((o) => ({ ...o, [name]: !o[name] }))} style={{ marginBottom: 12 }} /> : null);
  const plate = (id) => (vehicles.find((v) => v.id === id) || {}).license_plate || 'No vehicle';
  async function remove(path, title, text) {
    if (!(await confirm(title, text))) return;
    try { const r = await del(path); Alert.alert('Removed', r.message); fleet.reload(); } catch (e) { Alert.alert('Could not remove', e.message); }
  }
  return (
    <Screen onRefresh={fleet.reload} refreshing={fleet.loading}>
      <View style={{ flexDirection: 'row', gap: 8, marginBottom: 12 }}>
        <Button kind="amber" title="+ Vehicle" onPress={() => push('NewVehicle', { title: 'Add vehicle', onCreated: fleet.reload })} style={{ flex: 1 }} />
        <Button kind="amber" title="+ Driver" onPress={() => push('NewDriver', { title: 'Add driver', vehicles, licenceTypes: d.licence_types, onCreated: fleet.reload })} style={{ flex: 1 }} />
      </View>
      <LoadState q={fleet} empty={!vehicles.length && !drivers.length} emptyText="Add your vehicles and drivers." />
      {vehicles.length + drivers.length > 3 ? <Field placeholder="Search number plate, driver or phone" value={text} onChangeText={setText} returnKeyType="search" autoCorrect={false} clearButtonMode="while-editing" accessibilityLabel="Search vehicles and drivers" /> : null}
      {words.length && !foundV.length && !foundD.length ? <Muted>Nothing found. Try a shorter word.</Muted> : null}
      {foundV.length ? <H2>{`Vehicles (${foundV.length})`}</H2> : null}
      {short('v', foundV).map((v) => (
        <Card key={`v${v.id}`}>
          <View style={{ flexDirection: 'row', justifyContent: 'space-between' }}>
            <P style={{ fontWeight: '800' }}>{v.license_plate}</P>
            <Badge text={v.is_available === false ? 'IN_PROGRESS' : 'AVAILABLE'} />
          </View>
          <Muted>{v.model_name} · {String(v.category || '').replace(/_/g, ' ')} · {v.payload_capacity_kg} kg</Muted>
          <Row label="Bluebook photos" value={(v.bluebook_photo_urls || []).length || 'Not added'} />
          <Row label="Insurance" value={(v.insurance_photo_urls || []).length ? 'Added' : 'Not added (optional)'} />
          {v.on_trip ? <Banner kind="info">On a trip now. You can change or remove it after the trip.</Banner> : <View style={{ flexDirection: 'row', gap: 8, marginTop: 4 }}>
            <Button small kind="light" title="Edit" onPress={() => push('NewVehicle', { title: 'Edit vehicle', vehicle: v, onCreated: fleet.reload })} style={{ flex: 1 }} />
            <Button small kind="light" title="Remove" onPress={() => remove(`/api/fleet/vehicles/${v.id}`, `Remove ${v.license_plate}?`, 'It gets no more bookings. Old trips and bills stay.')} style={{ flex: 1 }} />
          </View>}
        </Card>
      ))}
      {more('v', foundV)}
      {foundD.length ? <H2 style={{ marginTop: 6 }}>{`Drivers (${foundD.length})`}</H2> : null}
      {short('d', foundD).map((dr) => (
        <Card key={`d${dr.id}`}>
          <View style={{ flexDirection: 'row', justifyContent: 'space-between' }}>
            <P style={{ fontWeight: '800' }}>{dr.full_name}</P>
            <Badge text={dr.kyc_status} />
          </View>
          <Row label="Mobile" value={dr.phone_number} />
          <Row label="Licence" value={dr.license_number} />
          <Row label="Licence for" value={(dr.license_categories || []).map((x) => x.replace(/^Category (\w+) .*$/, '$1')).join(', ')} />
          <Row label="Vehicles" value={[dr.assigned_vehicle_id, ...(dr.more_vehicle_ids || [])].map(plate).join(', ')} />
          {dr.on_trip ? <Banner kind="info">On a trip now. You can change or remove the driver after the trip.</Banner> : <View style={{ flexDirection: 'row', gap: 8, marginTop: 4 }}>
            <Button small kind="light" title="Edit" onPress={() => push('NewDriver', { title: 'Edit driver', driver: dr, vehicles, licenceTypes: d.licence_types, onCreated: fleet.reload })} style={{ flex: 1 }} />
            <Button small kind="light" title="New PIN" onPress={() => setPinFor(dr)} style={{ flex: 1 }} />
            <Button small kind="light" title="Remove" onPress={() => remove(`/api/fleet/drivers/${dr.id}`, `Remove ${dr.full_name}?`, 'They are signed out of the Ops app at once. Old trips stay.')} style={{ flex: 1 }} />
          </View>}
        </Card>
      ))}
      {more('d', foundD)}
      <FormModal
        visible={!!pinFor}
        title={`New PIN for ${pinFor ? pinFor.full_name : ''}`}
        fields={[{ key: 'pin', label: 'New PIN (4-6 digits)', keyboardType: 'number-pad' }]}
        submitLabel="Save"
        onClose={() => setPinFor(null)}
        onSubmit={async (v) => {
          const r = await post(`/api/fleet/drivers/${pinFor.id}/reset-pin`, { new_pin: v.pin.trim() });
          Alert.alert('Saved', r.message || 'PIN changed. Tell the driver.');
          setPinFor(null);
        }}
      />
    </Screen>
  );
}

/* ---------------- Earnings & commission ---------------- */
function EarningsTab() {
  const q = useLoad(() => get('/api/fleet/earnings'));
  const [settleFor, setSettleFor] = useState(null);
  const d = q.data || {};
  const trips = d.settlements || [];
  return (
    <Screen onRefresh={q.reload} refreshing={q.loading}>
      <LoadState q={q} />
      <Card>
        <Row label="Completed trips" value={d.completed_trips_count} />
        <Row label="Total fares" value={money(d.total_gross_npr)} />
        <Row label="Your earnings" value={money(d.net_fleet_earnings_npr)} strong />
        <Row label="Paid out to you by KTM-WDC" value={money(d.disbursed_payout_npr)} />
      </Card>
      <CommissionCard c={d.commission_limit} who="fleet" onPaid={q.reload} />
      <Muted style={{ marginBottom: 8 }}>For cash (COD) trips you owe KTM-WDC its commission. Pay by bank and enter the reference on each trip.</Muted>
      {trips.map((tr) => (
        <Card key={tr.id}>
          <View style={{ flexDirection: 'row', justifyContent: 'space-between' }}>
            <P style={{ fontWeight: '800' }}>{tr.order_number}</P>
            <Badge text={tr.commission_settled ? 'PAID' : String(tr.status || '').split(' —')[0]} />
          </View>
          <Row label="Fare" value={money(tr.gross_fare)} />
          <Row label="KTM-WDC fee" value={money(tr.platform_fee)} />
          <Row label="Net" value={money(tr.net_payout)} strong />
          {!tr.commission_settled && Number(tr.platform_fee) > 0 && String(tr.status).startsWith('DUE TO') && (
            <Button small kind="amber" title="I paid the commission" onPress={() => setSettleFor(tr)} />
          )}
        </Card>
      ))}
      <FormModal
        visible={!!settleFor}
        title={`Commission for ${settleFor ? settleFor.order_number : ''}`}
        note={settleFor ? `Pay ${money(settleFor.platform_fee)} to KTM-WDC's bank, then type the bank reference.` : ''}
        fields={[{ key: 'ref', label: 'Bank transfer reference', autoCapitalize: 'characters' }]}
        submitLabel="Submit"
        onClose={() => setSettleFor(null)}
        onSubmit={async (v) => {
          if (String(v.ref || '').trim().length < 4) throw new Error('Enter the bank reference.');
          const r = await post('/api/fleet/commission/settle', undefined, { order_id: settleFor.id, payment_ref: v.ref.trim(), payment_method: 'BANK_TRANSFER' });
          Alert.alert('Submitted', r.message);
          setSettleFor(null);
          q.reload();
        }}
      />
    </Screen>
  );
}

function FleetMore() {
  const { push } = useApp();
  return (
    <Menu rows={[
      { icon: 'tag', title: 'My prices', text: 'Your fares for each vehicle', onPress: () => push('RateCards', { title: 'My prices' }) },
      { icon: 'map', title: 'Fleet map', text: 'Where your trucks are now', onPress: () => push('FleetMap', { title: 'Fleet map' }) },
      { icon: 'users', title: 'Business type', text: 'Independent or company', onPress: () => push('FleetMode', { title: 'Business type' }) },
      { icon: 'info', title: 'App for your drivers', text: 'Drivers use the KTM-WDC Ops app with their mobile number and PIN.' },
    ]} />
  );
}

/* ---------------- Add or edit a vehicle ---------------- */
export function NewVehicle({ vehicle, onCreated }) {
  const { pop } = useApp();
  const v = vehicle || {};
  const [f, setF] = useState({
    category: String(v.category || 'MINI_TRUCK').toUpperCase(), model_name: v.model_name || '', license_plate: v.license_plate || '',
    bluebook_number: v.bluebook_number || '', payload_capacity_kg: v.payload_capacity_kg ? String(v.payload_capacity_kg) : '',
    bluebook_photo_urls: v.bluebook_photo_urls || [], insurance_photo_urls: v.insurance_photo_urls || [],
  });
  const [busy, setBusy] = useState(false);
  const set = (k) => (v) => setF((c) => ({ ...c, [k]: v }));
  async function submit() {
    if (!f.model_name.trim() || !f.license_plate.trim() || !f.bluebook_number.trim() || !parseFloat(f.payload_capacity_kg)) {
      return Alert.alert('Missing details', 'Fill in model, number plate, bluebook number and load capacity.');
    }
    setBusy(true);
    try {
      const body = { ...f, payload_capacity_kg: parseFloat(f.payload_capacity_kg) };
      const r = vehicle ? await put(`/api/fleet/vehicles/${vehicle.id}`, body) : await post('/api/fleet/vehicles', body);
      Alert.alert(vehicle ? 'Saved' : 'Added', r.message || 'Vehicle added.');
      if (onCreated) onCreated();
      pop();
    } catch (e) { Alert.alert(vehicle ? 'Could not save' : 'Could not add', e.message); } finally { setBusy(false); }
  }
  return (
    <Screen>
      <Card>
        <Choice label="Vehicle type" value={f.category} onChange={set('category')} options={VEHICLES} />
        <Field label="Model *" value={f.model_name} onChangeText={set('model_name')} placeholder="e.g. Tata Ace" />
        <Field label="Number plate *" value={f.license_plate} onChangeText={set('license_plate')} autoCapitalize="characters" placeholder="e.g. Ba 2 Kha 1234" />
        <Field label="Bluebook number *" value={f.bluebook_number} onChangeText={set('bluebook_number')} autoCapitalize="characters" />
        <Field label="Load capacity (kg) *" value={f.payload_capacity_kg} onChangeText={set('payload_capacity_kg')} keyboardType="numeric" />
        <VehiclePapers f={f} set={set} />
        <Button title={vehicle ? 'Save changes' : 'Add vehicle'} onPress={submit} loading={busy} />
      </Card>
    </Screen>
  );
}

/* ---------------- Add or edit a driver ---------------- */
export function NewDriver({ driver, vehicles = [], licenceTypes, onCreated, selfDriver }) {
  const { pop, session } = useApp();
  const me = session.user || {};
  const [f, setF] = useState({
    full_name: selfDriver ? (me.full_name || '') : '', phone_number: selfDriver ? (me.phone_number || '') : '', license_number: '', citizenship_no: '', login_pin: '', assigned_vehicle_id: undefined, more_vehicle_ids: [], license_categories: [],
    license_photo_front_url: '', id_doc_front_url: '', profile_photo_url: '',
    ...(driver ? {
      full_name: driver.full_name || '', phone_number: driver.phone_number || '', license_number: driver.license_number || '', citizenship_no: driver.citizenship_no || '',
      assigned_vehicle_id: driver.assigned_vehicle_id || null, more_vehicle_ids: driver.more_vehicle_ids || [], license_categories: driver.license_categories || [], license_photo_front_url: driver.license_photo_front_url || '',
      id_doc_front_url: driver.id_doc_front_url || '', profile_photo_url: driver.profile_photo_url || '',
    } : {}),
  });
  const [busy, setBusy] = useState(false);
  const set = (k) => (v) => setF((c) => ({ ...c, [k]: v }));
  async function submit() {
    if (!f.full_name.trim() || !f.phone_number.trim() || !f.license_number.trim() || !f.citizenship_no.trim()) {
      return Alert.alert('Missing details', 'Fill in name, mobile, licence number and citizenship number.');
    }
    if (!f.license_categories.length) return Alert.alert('Licence', 'Choose what the licence is for.');
    if (f.more_vehicle_ids.length > 2) return Alert.alert('Vehicles', 'One driver can have 3 vehicles at most.');
    if (!driver && !/^\d{4,6}$/.test(f.login_pin.trim())) return Alert.alert('PIN', 'Choose a 4-6 digit PIN for the driver.');
    if (!f.license_photo_front_url || !f.id_doc_front_url) return Alert.alert('Photos needed', 'Add a photo of the licence and the citizenship.');
    setBusy(true);
    try {
      if (driver) {
        const { login_pin: unused, ...body } = f;       // the PIN has its own button
        const saved = await put(`/api/fleet/drivers/${driver.id}`, body);
        Alert.alert('Saved', saved.message);
        if (onCreated) onCreated();
        pop();
        return;
      }
      const r = await post('/api/fleet/drivers', {
        ...f,
        is_self_driver: !!selfDriver,
        login_pin: f.login_pin.trim(),
        citizenship_photo_url: f.id_doc_front_url,
        license_photo_url: f.license_photo_front_url,
        profile_photo_url: f.profile_photo_url || undefined,
      });
      Alert.alert('Driver added', `${r.message || 'Saved.'}\n\nThe driver signs in to KTM-WDC Ops with ${f.phone_number.trim()} and PIN ${f.login_pin.trim()}.`);
      if (onCreated) onCreated();
      pop();
    } catch (e) { Alert.alert(driver ? 'Could not save' : 'Could not add', e.message); } finally { setBusy(false); }
  }
  return (
    <Screen>
      <Card>
        <Field label="Full name *" value={f.full_name} onChangeText={set('full_name')} autoCapitalize="words" />
        <Field label="Mobile number *" value={f.phone_number} onChangeText={set('phone_number')} keyboardType="phone-pad" />
        <Field label="Driving licence number *" value={f.license_number} onChangeText={set('license_number')} autoCapitalize="characters" />
        <MultiChoice label="What is the licence for? *" value={f.license_categories} onChange={set('license_categories')} options={licenceTypes || LICENCES} />
        <Field label="Citizenship number *" value={f.citizenship_no} onChangeText={set('citizenship_no')} />
        {driver ? null : <Field label="App PIN for the driver (4-6 digits) *" value={f.login_pin} onChangeText={set('login_pin')} keyboardType="number-pad" maxLength={6} />}
        {vehicles.length ? <Choice label="Vehicle (optional)" value={f.assigned_vehicle_id} onChange={(v) => setF((c) => ({ ...c, assigned_vehicle_id: v, more_vehicle_ids: v ? c.more_vehicle_ids.filter((x) => x !== v) : [] }))} options={[...(driver ? [{ value: null, label: 'No vehicle' }] : []), ...vehicles.map((v) => ({ value: v.id, label: v.license_plate }))]} /> : null}
        {f.assigned_vehicle_id && vehicles.length > 1 ? <MultiChoice label="May also drive (up to 2 more)" value={f.more_vehicle_ids} onChange={set('more_vehicle_ids')} options={vehicles.filter((v) => v.id !== f.assigned_vehicle_id).map((v) => ({ value: v.id, label: v.license_plate }))} /> : null}
      </Card>
      <Card>
        <PhotoField label="Driver photo (optional)" value={f.profile_photo_url} onChange={set('profile_photo_url')} category="PROFILE_PHOTO" round />
        <PhotoField label="Licence photo *" value={f.license_photo_front_url} onChange={set('license_photo_front_url')} category="KYC_DOCUMENT" />
        <PhotoField label="Citizenship photo *" value={f.id_doc_front_url} onChange={set('id_doc_front_url')} category="KYC_DOCUMENT" />
      </Card>
      <Button title={driver ? 'Save changes' : 'Add driver'} onPress={submit} loading={busy} />
    </Screen>
  );
}
