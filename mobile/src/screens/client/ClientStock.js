import React, { useState } from 'react';
import { Alert, Image, Linking, Modal, Pressable, Share, View } from 'react-native';
import { Text } from '../../ui/text';
import { absoluteUrl, del, get, post } from '../../api/client';
import { useApp } from '../../context';
import { PhotoField, PhotoPages } from '../../ui/photo';
import { DateField, dateProblem, today } from '../../ui/dates';
import { MapPick } from '../../ui/mappick';
import { LoadPicker, loadKg } from '../../ui/load';
import { estimateItems } from '../../load';
import { ChargeLine, WhoLoads, useWhoLoads } from '../../ui/handling';
import {
  Badge, Banner, Button, C, Card, Choice, Field, H2, LoadState, Muted, P, Row, Screen, Section, confirm, money, useLive, useLoad, tr,
} from '../../ui/kit';

const UNIT_TYPES = [{ value: 'CARTOON', label: 'Box' }, { value: 'PALLET', label: 'Pallet' }, { value: 'CONTAINER', label: 'Container' }];
const PACK_WORDS = {
  CARTOON: { many: 'How many boxes? *', one: 'Value of one box (Rs.) *', qr: 'Sticker on every box' },
  PALLET: { many: 'How many pallets? *', one: 'Value of one pallet (Rs.) *', qr: 'Sticker on every pallet' },
  CONTAINER: { many: 'How many containers? *', one: 'Value of one container (Rs.) *', qr: 'Sticker on every container' },
};
const TRUCKS = [
  { value: 'TWO_WHEELER', label: 'Bike' }, { value: 'THREE_WHEELER', label: 'Tempo' }, { value: 'MINI_TRUCK', label: 'Mini truck' },
  { value: 'MEDIUM_PICKUP', label: 'Pickup' }, { value: 'SIX_WHEELER', label: '6-wheeler' }, { value: 'TEN_WHEELER', label: '10-wheeler' },
];
const STEPS = [['EXPECTED', 'Registered'], ['ON_TRUCK', 'On truck'], ['IN_STORAGE', 'In storage'], ['ON_HOLD', 'On hold'], ['GONE_OUT', 'Gone out']];
const INS_COLOR = { INSURED: 'green', PARTLY: 'amber', NOT_INSURED: 'red', LAPSED: 'red', AFTER_CHECKIN: 'blue', NO_VALUE: 'amber' };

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
  async function ack() {
    try {
      const r = await post(`/api/incharge/discrepancies/${d.id}/acknowledge`, { note: note.trim() || undefined });
      Alert.alert('Sent', r.message);
      onDone();
    } catch (e) { Alert.alert('Could not send', e.message); }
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
      <Button small title="I have seen this" onPress={ack} />
      <Muted style={{ marginTop: 6 }}>If goods are insured, you can also file an insurance claim.</Muted>
    </Card>
  );
}

/* ---------------- small pieces ---------------- */
function stageOf(it) {
  if (it.reserved_quantity) return 'ON_HOLD';
  if (it.available_quantity) return 'IN_STORAGE';
  if (it.expected_quantity && it.has_active_lock) return 'ON_TRUCK';
  if (it.expected_quantity) return 'EXPECTED';
  return it.dispatched_quantity ? 'GONE_OUT' : 'EXPECTED';
}

/** Where the goods are: Expected > On truck > In storage > On hold > Gone out */
function Journey({ at }) {
  const idx = STEPS.findIndex(([k]) => k === at);
  return (
    <View style={{ flexDirection: 'row', gap: 3, marginVertical: 6 }}>
      {STEPS.map(([k, label], i) => (
        <View key={k} style={{ flex: 1 }}>
          <View style={{ height: 5, borderRadius: 3, backgroundColor: i <= idx ? (i === idx ? C.primary : C.green) : C.border }} />
          <Text style={{ fontSize: 9, marginTop: 2, color: i === idx ? C.text : C.muted, fontWeight: i === idx ? '800' : '500' }} numberOfLines={1}>{tr(label)}</Text>
        </View>
      ))}
    </View>
  );
}

function InsuranceBadge({ ins }) {
  if (!ins || !ins.label || ins.label === '-') return null;
  const col = { green: [C.greenBg, C.green], amber: [C.amberBg, C.amberDark], red: [C.redBg, C.red], blue: [C.blueBg, C.blue] }[INS_COLOR[ins.state] || 'amber'];
  return (
    <Text style={{ alignSelf: 'flex-start', fontSize: 11, fontWeight: '800', paddingHorizontal: 8, paddingVertical: 2, borderRadius: 10, overflow: 'hidden', backgroundColor: col[0], color: col[1] }}>
      {ins.label}
    </Text>
  );
}

/* ---------------- Bringing goods in: 1 Register stock > 2 Insurance > 3 Send goods in ---------------- */

/** Opens Insurance with the amount already filled in; after the request it leads on to Send goods in. */
function openInsurance(push, w, warehouseId, onDone) {
  push('Insurance', { title: 'Insurance', prefillWarehouseId: (w && w.warehouse_id) || warehouseId, nextSendIn: !!w, onDone });
}

function StepButton({ n, title, note, state, onPress }) {
  const col = state === 'todo' ? [C.amberBg, C.amber] : state === 'done' ? [C.greenBg, C.green] : [C.card, C.border];
  return (
    <Pressable onPress={onPress} accessibilityRole="button" accessibilityLabel={tr(title)}
      style={({ pressed }) => ({ flexDirection: 'row', alignItems: 'center', gap: 14, padding: 16, borderRadius: 22, borderWidth: 1, borderColor: col[1], backgroundColor: col[0], opacity: pressed ? 0.8 : 1 })}>
      <View style={{ width: 30, height: 30, borderRadius: 15, alignItems: 'center', justifyContent: 'center', backgroundColor: state === 'done' ? C.green : C.primary }}>
        <Text style={{ color: state === 'done' ? '#ffffff' : C.primaryFg, fontWeight: '900' }}>{state === 'done' ? '✓' : n}</Text>
      </View>
      <View style={{ flex: 1 }}>
        <P style={{ fontWeight: '800' }}>{title}</P>
        {note ? <Muted>{note}</Muted> : null}
      </View>
      <Text style={{ color: C.muted, fontSize: 18, fontWeight: '800' }}>›</Text>
    </Pressable>
  );
}

function InboundSteps({ waiting, bookings, reload }) {
  const { push } = useApp();
  const list = waiting || [];
  const count = list.reduce((a, w) => a + w.items.length, 0);
  const value = list.reduce((a, w) => a + w.registered_value_npr, 0);
  const short = list.find((w) => w.insurance.needs_first_insurance_request) || list.find((w) => w.suggested_cover.needed);
  const must = !!(short && short.insurance.needs_first_insurance_request);
  return (
    <View style={{ gap: 8, marginBottom: 12 }}>
      <StepButton n="1" title="Register stock" state={count ? 'done' : 'todo'} note={count ? `${count} registered · ${money(value)}` : 'Write what you want to store. Stickers are made at once.'}
        onPress={() => push('RegisterStock', { title: 'Register stock', onDone: reload })} />
      <StepButton n="2" title="Insurance" state={!count ? 'idle' : short ? 'todo' : 'done'}
        note={!count ? 'The amount is worked out from your registered stock.' : must ? 'Needed before your first goods come in.' : short ? 'Your cover is lower than your stock.' : 'Your stock is covered.'}
        onPress={() => openInsurance(push, short || list[0], bookings[0] && bookings[0].warehouse_id, reload)} />
      <StepButton n="3" title="Send goods in" state={count && !must ? 'todo' : 'idle'} note={count ? 'Choose the registered goods and the truck.' : 'Register stock first.'}
        onPress={() => push('Inbound', { title: 'Send goods in', warehouseId: list[0] && list[0].warehouse_id, onDone: reload })} />
    </View>
  );
}

/* ---------------- Stock tab (home) ---------------- */
const FILTERS = [{ value: 'all', label: 'All' }, { value: 'IN_STORAGE', label: 'In storage' }, { value: 'COMING', label: 'Coming in' }, { value: 'ON_HOLD', label: 'Going out' }];

export function StockTab() {
  const { push } = useApp();
  const inv = useInventory();
  const passes = useLoad(() => get('/api/incharge/my-gate-passes'));
  const problems = useLoad(() => get('/api/incharge/discrepancies'));
  const waiting = useLoad(() => get('/api/warehouses/stock/registered'));
  const [qr, setQr] = useState(null);
  const [filter, setFilter] = useState('all');
  useLive(() => { inv.reload(); passes.reload(); problems.reload(); waiting.reload(); });
  const items = (inv.data && inv.data.items) || [];
  const sum = (inv.data && inv.data.summary) || {};
  const bookings = (inv.data && inv.data.active_bookings) || [];
  const openPasses = (passes.data || []).filter((g) => g.status === 'PENDING');
  const toPay = (passes.data || []).filter((g) => g.handling && g.handling.status === 'DUE');
  const reload = () => Promise.all([inv.reload(), passes.reload(), problems.reload(), waiting.reload()]);
  const openProblems = (problems.data || []).filter((d) => d.status === 'OPEN');
  const insByWh = {};
  items.forEach((it) => { if (it.warehouse_insurance) insByWh[it.warehouse_title] = it.warehouse_insurance; });
  const shown = items.filter((it) => {
    const st = stageOf(it);
    if (filter === 'all') return true;
    if (filter === 'COMING') return st === 'EXPECTED' || st === 'ON_TRUCK';
    return st === filter;
  });

  return (
    <Screen onRefresh={reload} refreshing={inv.loading}>
      {!bookings.length && !inv.loading ? <Banner kind="info">Book warehouse space first. Then you can store stock here.</Banner> : null}
      <InboundSteps waiting={waiting.data && waiting.data.warehouses} bookings={bookings} reload={reload} />
      <View style={{ flexDirection: 'row', gap: 8, marginBottom: 12 }}>
        <Button style={{ flex: 1 }} title="⬆ Send out" onPress={() => push('Dispatch', { title: 'Send goods out', onDone: reload })} />
        <Button style={{ flex: 1 }} kind="light" title="Stock statement" onPress={() => push('StockStatement', { title: 'Stock statement' })} />
      </View>

      {Object.keys(insByWh).map((w) => {
        const x = insByWh[w];
        return (
          <Card key={w} style={x.state === 'INSURED' ? undefined : { borderColor: x.state === 'PARTLY' ? C.amber : C.red, borderWidth: 1.5 }}>
            <View style={{ flexDirection: 'row', justifyContent: 'space-between', alignItems: 'center' }}>
              <P style={{ fontWeight: '800', flex: 1 }}>{w}</P>
              <InsuranceBadge ins={x} />
            </View>
            <Muted>{`Cover ${money(x.cover_npr)} · goods in storage ${money(x.stored_value_npr)}${x.ends_on ? ` · ends ${x.ends_on}` : ''}`}</Muted>
            {x.state !== 'INSURED' ? (
              <Button small kind="light" title={x.state === 'LAPSED' ? 'Renew insurance' : 'Increase cover'} onPress={() => push('Insurance', { title: 'Insurance' })} />
            ) : null}
          </Card>
        );
      })}

      <Card>
        <Row label="Free to send out" value={sum.total_stored_units || 0} strong />
        {sum.total_expected_units ? <Row label="Coming in" value={sum.total_expected_units} /> : null}
        <Row label="On hold (going out)" value={sum.total_reserved_units || 0} />
        <Row label="Space used" value={sum.utilization_percent !== undefined ? `${sum.utilization_percent}%` : '-'} />
      </Card>

      {openProblems.length ? (
        <Section title="⚠ Problems with goods arriving">
          {openProblems.map((d) => <ArrivalProblem key={d.id} d={d} onDone={reload} />)}
        </Section>
      ) : null}

      {toPay.length ? (
        <Section title="Pay the in-charge">
          {toPay.map((g) => (
            <Card key={g.id} style={{ borderColor: C.amber, borderWidth: 1.5 }}>
              <ChargeLine g={g} />
              <Muted>{`${g.warehouse_title} · ${g.pass_token} · ${g.vehicle_plate}`}</Muted>
              <Muted>Pay at the warehouse (cash, eSewa, Khalti or bank). The truck cannot leave before that.</Muted>
            </Card>
          ))}
        </Section>
      ) : null}

      {openPasses.length ? (
        <Section title="Open gate passes">
          {openPasses.map((g) => (
            <Card key={g.id} onPress={() => g.qr_image && setQr(g)}>
              <View style={{ flexDirection: 'row', justifyContent: 'space-between' }}>
                <P style={{ fontWeight: '800' }}>{g.pass_token}</P>
                <Badge text={g.pass_type === 'INWARD' ? 'COMING IN' : 'GOING OUT'} />
              </View>
              <Muted>{`${g.warehouse_title} · ${g.vehicle_plate} · ${g.driver_name}`}</Muted>
              {(g.linked_stock_entries || []).length ? <Muted>{g.linked_stock_entries.map((l) => `${l.linked_quantity} ${l.item_name}`).join(', ')}</Muted> : null}
              {g.qr_image ? <Muted style={{ color: C.blue, marginTop: 4 }}>Tap to show the QR (your driver shows it at the gate)</Muted> : null}
              {g.pass_type === 'INWARD' && g.arrived_at ? <Muted style={{ color: C.amber }}>Truck is inside. The in-charge is checking the goods in.</Muted> : null}
              <View style={{ flexDirection: 'row', gap: 8, marginTop: 6 }}>
                <Button small kind="light" style={{ flex: 1 }} title="Send to driver" onPress={() => gatePassAction(g, 'share')} />
                <Button small kind="light" style={{ flex: 1 }} title="⬇ Download" onPress={() => gatePassAction(g, 'open')} />
              </View>
            </Card>
          ))}
        </Section>
      ) : null}

      <Section title="My stock">
        <Choice value={filter} onChange={setFilter} options={FILTERS} />
        <LoadState q={inv} empty={!shown.length} emptyText={items.length ? 'Nothing in this list.' : 'No stock yet. Tap “Register stock”.'} />
        {shown.map((it) => (
          <Card key={it.id} onPress={() => push('StockLabels', { title: it.item_name, item: it, onDone: reload })}>
            <View style={{ flexDirection: 'row', justifyContent: 'space-between', gap: 8, alignItems: 'center' }}>
              <P style={{ fontWeight: '800', flex: 1 }}>{it.item_name}</P>
              <InsuranceBadge ins={it.insurance} />
            </View>
            <Muted>{`${it.sku_code} · ${it.warehouse_title}${it.qr_mode === 'LOT' ? ' · one QR per lot' : ''}`}</Muted>
            <Journey at={stageOf(it)} />
            <Row label="Free to send out" value={`${it.available_quantity} ${String(it.unit_type).toLowerCase()}`} strong />
            {it.expected_quantity ? <Row label="Coming in" value={it.expected_quantity} /> : null}
            {it.reserved_quantity ? <Row label="On hold (going out)" value={it.reserved_quantity} /> : null}
            {it.can_delete ? <Muted style={{ color: C.blue }}>Wrong entry? Open it to delete (until the truck arrives).</Muted> : null}
          </Card>
        ))}
      </Section>

      <Modal visible={!!qr} transparent animationType="fade" onRequestClose={() => setQr(null)}>
        <Pressable onPress={() => setQr(null)} style={{ flex: 1, backgroundColor: 'rgba(0,0,0,0.75)', alignItems: 'center', justifyContent: 'center', padding: 24 }}>
          {qr ? (
            <View style={{ backgroundColor: '#fff', borderRadius: 18, padding: 20, alignItems: 'center' }}>
              <Text style={{ fontWeight: '900', fontSize: 20, color: '#0f172a' }}>{qr.pass_token}</Text>
              <Text style={{ color: '#475569', marginBottom: 10 }}>{`${qr.pass_type} · ${qr.warehouse_title}`}</Text>
              <Image source={{ uri: qr.qr_image }} style={{ width: 240, height: 240 }} />
              <Text style={{ color: '#475569', marginTop: 10, textAlign: 'center' }}>{tr('Show this at the warehouse gate. Tap anywhere to close.')}</Text>
            </View>
          ) : null}
        </Pressable>
      </Modal>
    </Screen>
  );
}

export function AddStock(props) { return <RegisterStock {...props} />; }

/* ---------------- Report a problem (damaged / missing / extra) ---------------- */
export function ReportProblem({ stockItemId, code, onDone }) {
  const { pop } = useApp();
  const [f, setF] = useState({ kind: 'DAMAGED', quantity: '1', note: '', photo: '' });
  const set = (k) => (v) => setF((cur) => ({ ...cur, [k]: v }));
  async function send() {
    if (!int(f.quantity)) return Alert.alert('How many?', 'Enter how many units.');
    try {
      const r = await post('/api/stock-problems', {
        stock_item_id: stockItemId || undefined, code: code || undefined, kind: f.kind,
        quantity: int(f.quantity), note: f.note.trim() || undefined, photo_url: f.photo || undefined,
      });
      Alert.alert('Sent', r.message);
      if (onDone) onDone();
      pop();
    } catch (e) { Alert.alert('Could not send', e.message); }
  }
  return (
    <Screen>
      <Card>
        <Choice label="What is wrong?" value={f.kind} onChange={set('kind')} options={[
          { value: 'DAMAGED', label: 'Damaged' }, { value: 'MISSING', label: 'Missing' }, { value: 'EXTRA', label: 'Extra' }]} />
        {code ? <Muted style={{ marginBottom: 8 }}>For the sticker you scanned.</Muted> : null}
        <Field label="How many?" value={f.quantity} onChangeText={set('quantity')} keyboardType="number-pad" />
        <PhotoField label="Photo" value={f.photo} onChange={set('photo')} category="STOCK_PROBLEM" />
        <Field label="Note" value={f.note} onChangeText={set('note')} multiline autoCapitalize="sentences" placeholder="e.g. Box wet from roof leak" />
        <Banner kind="info">The client, in-charge and admin are told. Stock changes only after admin approves.</Banner>
        <Button kind="danger" title="Send report" onPress={send} />
      </Card>
    </Screen>
  );
}

/* ---------------- One stock entry: journey, insurance, stickers ---------------- */
export function StockLabels({ item, onDone }) {
  const { pop, push } = useApp();
  const j = useLoad(() => get(`/api/stock/${item.id}/journey`));
  const [page, setPage] = useState(1);
  const q = useLoad(() => get(`/api/warehouses/my-inventory/${item.id}/qr-labels`, { page, per_page: 12 }), [page]);
  const stickers = (q.data && q.data.stickers) || [];
  const pg = (q.data && q.data.pagination) || {};
  const [opt, setOpt] = useState({ which: 'all', size: 'a4', frm: '', to: '', pallet: '', box: '' });
  const setO = (k) => (v) => setOpt((cur) => ({ ...cur, [k]: v }));
  const d = j.data || {};
  const ins = d.insurance || item.insurance || {};
  const lot = (d.qr_mode || item.qr_mode) === 'LOT';
  const reloadAll = () => Promise.all([j.reload(), q.reload()]);

  async function download() {
    try {
      const r = await post(`/api/labels/stock/${item.id}/link`, {
        which: lot ? 'all' : opt.which, size: opt.size, pallet_size: lot ? 0 : (int(opt.pallet) || 0),
        frm: opt.which === 'range' ? int(opt.frm) : undefined, to: opt.which === 'range' ? int(opt.to) : undefined,
      });
      await openLink(r.url);
    } catch (e) { Alert.alert('Could not make the PDF', e.message); }
  }

  async function reprint() {
    const n = int(opt.box);
    if (!n) return Alert.alert('Box number', 'Type the number of the box with the torn sticker (e.g. 7).');
    try {
      const r = await post(`/api/labels/stock/${item.id}/boxes/${n}/reprint`);
      Alert.alert('New sticker made', r.message, [{ text: 'Later' }, { text: 'Print it now', onPress: async () => {
        try { const l = await post(`/api/labels/stock/${item.id}/link`, { which: 'one', box: n, size: opt.size }); await openLink(l.url); }
        catch (e) { Alert.alert('Could not open', e.message); }
      } }]);
      q.reload();
    } catch (e) { Alert.alert('Could not reprint', e.message); }
  }

  async function remove() {
    if (!(await confirm('Delete this entry?', 'It comes off its gate pass too. If nothing else is on that pass, the pass is cancelled.'))) return;
    try {
      const r = await del(`/api/warehouses/my-inventory/${item.id}`);
      Alert.alert('Deleted', r.message || 'Stock entry removed.');
      if (onDone) onDone();
      pop();
    } catch (e) { Alert.alert('Could not delete', e.message); }
  }

  return (
    <Screen onRefresh={reloadAll} refreshing={j.loading}>
      <Card>
        <View style={{ flexDirection: 'row', justifyContent: 'space-between', alignItems: 'center' }}>
          <H2 style={{ flex: 1 }}>{item.item_name}</H2>
          <InsuranceBadge ins={ins} />
        </View>
        <Muted>{`${item.sku_code || ''} · ${d.warehouse_title || item.warehouse_title || ''}${lot ? ' · one QR per lot' : ' · sticker on every box'}`}</Muted>
        <Journey at={d.at || stageOf(item)} />
        <LoadState q={j} />
        {(d.steps || []).filter((st) => st.quantity).map((st) => <Row key={st.key} label={st.label} value={st.quantity} strong={st.key === 'IN_STORAGE'} />)}
        {d.missing ? <Row label="Missing" value={d.missing} /> : null}
        {d.damaged ? <Row label="Damaged" value={d.damaged} /> : null}
        {d.unit_value_npr ? <Row label="Value of one unit" value={money(d.unit_value_npr)} /> : null}
        <Button small kind="light" title="Stock statement" onPress={() => push('StockStatement', { title: 'Stock statement', stockItemId: item.id })} />
      </Card>

      <Card>
        <H2>Insurance</H2>
        {ins.state === 'INSURED' ? <Banner kind="ok">These goods are fully insured.</Banner> : null}
        {ins.state === 'PARTLY' ? <Banner kind="warn">Only part of these goods is insured. Increase your cover.</Banner> : null}
        {ins.state === 'NOT_INSURED' ? <Banner kind="error">These goods are not insured. Your cover is used by older stock.</Banner> : null}
        {ins.state === 'AFTER_CHECKIN' ? <Banner kind="info">Insurance starts when these goods are checked in.</Banner> : null}
        {ins.value_npr ? <Row label="Value in storage" value={money(ins.value_npr)} /> : null}
        {ins.covered_npr ? <Row label="Covered" value={money(ins.covered_npr)} /> : null}
        {ins.policy_numbers && ins.policy_numbers.length ? <Row label="Policy" value={ins.policy_numbers.join(', ')} /> : null}
        {ins.ends_on ? <Row label="Cover ends" value={ins.ends_on} /> : null}
        {ins.state && ins.state !== 'INSURED' ? <Button small kind="light" title="Increase cover" onPress={() => push('Insurance', { title: 'Insurance' })} /> : null}
      </Card>

      {j.data ? (
        <Card>
          {d.can_delete ? (
            <Button small kind="danger" title="Delete this entry" onPress={remove} />
          ) : (
            <View>
              <Muted style={{ marginBottom: 6 }}>{`🔒 ${d.delete_reason || 'These goods are checked in.'}`}</Muted>
              <Button small kind="light" title="⚠ Report a problem" onPress={() => push('ReportProblem', { title: 'Report a problem', stockItemId: item.id, onDone: reloadAll })} />
            </View>
          )}
        </Card>
      ) : null}

      {(d.problems || []).length ? (
        <Section title="Reported problems">
          {d.problems.map((p) => (
            <Card key={p.id}>
              <View style={{ flexDirection: 'row', justifyContent: 'space-between' }}>
                <P style={{ fontWeight: '800' }}>{`${p.kind} · ${p.quantity}`}</P>
                <Badge text={p.status} />
              </View>
              <Muted>{`${p.created}${p.note ? ` · ${p.note}` : ''}`}</Muted>
            </Card>
          ))}
        </Section>
      ) : null}

      {(d.events || []).length ? (
        <Section title="History">
          {d.events.slice(0, 15).map((e, i) => (
            <View key={i} style={{ flexDirection: 'row', gap: 8, marginBottom: 8 }}>
              <View style={{ width: 8, height: 8, borderRadius: 4, marginTop: 6, backgroundColor: C.primary }} />
              <View style={{ flex: 1 }}>
                <P style={{ fontWeight: '700' }}>{`${e.label}${e.quantity ? ` (${e.quantity > 0 ? '+' : ''}${e.quantity})` : ''}`}</P>
                <Muted>{`${e.time}${e.pass_token ? ` · ${e.pass_token}` : ''}${e.by ? ` · ${e.by}` : ''}`}</Muted>
              </View>
            </View>
          ))}
        </Section>
      ) : null}

      <Card>
        <H2>Print stickers</H2>
        <Muted style={{ marginBottom: 8 }}>{lot ? 'One QR for the whole lot. The in-charge scans it and types the count.' : 'One QR sticker for each box. Stick them before the truck leaves, so the warehouse can scan each box in.'}</Muted>
        {!lot ? <Choice label="Which stickers?" value={opt.which} onChange={setO('which')} options={[
          { value: 'all', label: 'All' }, { value: 'new', label: 'Not printed yet' }, { value: 'range', label: 'Box numbers…' }]} /> : null}
        {opt.which === 'range' && !lot ? (
          <View style={{ flexDirection: 'row', gap: 8 }}>
            <Field style={{ flex: 1 }} label="From box" value={opt.frm} onChangeText={setO('frm')} keyboardType="number-pad" />
            <Field style={{ flex: 1 }} label="To box" value={opt.to} onChangeText={setO('to')} keyboardType="number-pad" />
          </View>
        ) : null}
        <Choice label="Paper" value={opt.size} onChange={setO('size')} options={[
          { value: 'a4', label: 'A4 sheet (24)' }, { value: 'r50', label: 'Label roll 50×25' }, { value: 'r100', label: 'Label roll 100×50' }]} />
        {!lot ? <Field label="Boxes per pallet (optional)" value={opt.pallet} onChangeText={setO('pallet')} keyboardType="number-pad"
          hint="Adds one pallet QR for every this many boxes. Scanning it checks in all its boxes." /> : null}
        <Button title="⬇ Download sticker PDF" onPress={download} />
        {!lot ? (
          <View style={{ flexDirection: 'row', gap: 8, alignItems: 'flex-end', marginTop: 10 }}>
            <Field style={{ flex: 1 }} label="Sticker torn? Box number" value={opt.box} onChangeText={setO('box')} keyboardType="number-pad" />
            <Button small kind="light" title="New sticker" onPress={reprint} style={{ marginBottom: 12 }} />
          </View>
        ) : null}
      </Card>
      <Section title={`QR stickers ${pg.total_stickers ? `(${pg.total_stickers})` : ''}`}>
        <LoadState q={q} empty={!stickers.length} emptyText="No stickers." />
        <View style={{ flexDirection: 'row', flexWrap: 'wrap', gap: 10 }}>
          {stickers.map((st) => (
            <View key={st.unit_id || st.serial} style={{ width: '47%', backgroundColor: '#fff', borderRadius: 12, padding: 8, alignItems: 'center', borderWidth: 1, borderColor: C.border }}>
              {st.qr_data_uri ? <Image source={{ uri: st.qr_data_uri }} style={{ width: 120, height: 120 }} /> : null}
              <Text style={{ fontSize: 11, fontWeight: '800', color: '#0f172a' }} numberOfLines={1}>{st.serial}</Text>
              <Text style={{ fontSize: 10, color: '#475569' }}>{st.label_badge || `${st.unit_index}/${st.unit_total}`}</Text>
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

/* ---------------- Saved address picker (used by send in / send out) ---------------- */
function AddressPicker({ onPick }) {
  const q = useLoad(() => get('/api/warehouses/saved-addresses'));
  const list = q.data || [];
  if (!list.length) return null;
  return (
    <Choice label="Saved addresses" value={null} onChange={(id) => { const a = list.find((x) => x.id === id); if (a) onPick(a); }}
      options={list.map((a) => ({ value: a.id, label: a.label }))} />
  );
}

/* ---------------- Step 1: Register stock (no truck yet) ---------------- */
const newLine = () => ({ key: String(Math.random()), item_name: '', quantity: '', unit_value_npr: '', unit_type: null, qr_mode: 'BOX' });

export function RegisterStock({ warehouseId, onDone }) {
  const { pop, push } = useApp();
  const inv = useInventory();
  const bookings = (inv.data && inv.data.active_bookings) || [];
  const [bid, setBid] = useState(null);
  const b = bookings.find((x) => x.booking_id === bid) || bookings.find((x) => x.warehouse_id === warehouseId) || bookings[0];
  const [lines, setLines] = useState([newLine()]);
  const setLine = (key, k) => (v) => setLines((ls) => ls.map((l) => (l.key === key ? { ...l, [k]: v } : l)));
  const total = lines.reduce((a, l) => a + (int(l.quantity) || 0) * (num(l.unit_value_npr) || 0), 0);

  async function save() {
    const items = lines.filter((l) => l.item_name.trim() || l.quantity);
    if (!items.length) return Alert.alert('Add goods', 'Add at least one item.');
    if (items.some((l) => !l.unit_type)) return Alert.alert('How is it packed?', 'Choose box, pallet or container for every item.');
    if (items.some((l) => !l.item_name.trim() || !int(l.quantity) || !num(l.unit_value_npr))) {
      return Alert.alert('Missing', 'Every item needs a name, a quantity and the value of one unit (for insurance).');
    }
    try {
      const r = await post('/api/warehouses/stock/register', {
        warehouse_id: b.warehouse_id, booking_id: b.booking_id,
        items: items.map((l) => ({ item_name: l.item_name.trim(), quantity: int(l.quantity), unit_value_npr: num(l.unit_value_npr), unit_type: l.unit_type, qr_mode: l.qr_mode })),
      });
      if (onDone) onDone();
      pop();
      const sendIn = { text: 'Next: send goods in', onPress: () => push('Inbound', { title: 'Send goods in', warehouseId: b.warehouse_id, onDone }) };
      const insure = { text: 'Next: insurance', onPress: () => openInsurance(push, { ...r, items: r.items }, b.warehouse_id, onDone) };
      Alert.alert('Registered', r.message, r.next === 'INSURANCE' ? [{ text: 'Later' }, ...(r.insurance_required ? [] : [sendIn]), insure] : [{ text: 'Later' }, sendIn]);
    } catch (e) { Alert.alert('Could not save', e.message); }
  }

  if (!bookings.length) {
    return <Screen><LoadState q={inv} />{!inv.loading && <Banner kind="warn">You need an active warehouse booking first.</Banner>}</Screen>;
  }
  return (
    <Screen onRefresh={inv.reload} refreshing={inv.loading}>
      <Card>
        <Choice label="Into which warehouse?" value={b.booking_id} onChange={setBid} options={bookings.map((x) => ({ value: x.booking_id, label: x.warehouse_title }))} />
        <Muted>No truck needed yet. You can delete an entry until its truck arrives.</Muted>
      </Card>
      <Section title="What will you store?">
        {lines.map((l, i) => (
          <Card key={l.key}>
            <View style={{ flexDirection: 'row', justifyContent: 'space-between', alignItems: 'center' }}>
              <P style={{ fontWeight: '800' }}>{`Item ${i + 1}`}</P>
              {lines.length > 1 ? <Button small kind="ghost" title="Remove" onPress={() => setLines((ls) => ls.filter((x) => x.key !== l.key))} /> : null}
            </View>
            <Field label="Item name *" value={l.item_name} onChangeText={setLine(l.key, 'item_name')} autoCapitalize="sentences" placeholder="e.g. Wai Wai noodles" />
            <Choice label="How is it packed? *" value={l.unit_type} onChange={setLine(l.key, 'unit_type')} options={UNIT_TYPES} />
            {l.unit_type ? (
              <View>
                <Field label={PACK_WORDS[l.unit_type].many} value={l.quantity} onChangeText={setLine(l.key, 'quantity')} keyboardType="number-pad" />
                <Field label={PACK_WORDS[l.unit_type].one} value={l.unit_value_npr} onChangeText={setLine(l.key, 'unit_value_npr')} keyboardType="numeric" />
                <Choice label="QR stickers" value={l.qr_mode} onChange={setLine(l.key, 'qr_mode')}
                  options={[{ value: 'BOX', label: PACK_WORDS[l.unit_type].qr }, { value: 'LOT', label: 'One QR for the lot' }]} />
              </View>
            ) : null}
            {l.qr_mode === 'LOT' ? <Muted>Good for sacks and bags: one QR, the in-charge counts them.</Muted> : null}
          </Card>
        ))}
        <Button kind="light" title="+ Add another item" onPress={() => setLines((ls) => [...ls, newLine()])} />
        {total ? <Muted style={{ marginTop: 6 }}>{`Total value ${money(total)}`}</Muted> : null}
      </Section>
      <Button kind="amber" title="Register stock" onPress={save} />
    </Screen>
  );
}

/* ---------------- Step 3: Send goods in: registered goods + a truck = the gate pass ---------------- */
export function Inbound({ warehouseId, onDone }) {
  const { pop, push, session } = useApp();
  const inv = useInventory();
  const bookings = (inv.data && inv.data.active_bookings) || [];
  const [bid, setBid] = useState(null);
  const b = bookings.find((x) => x.booking_id === bid) || bookings.find((x) => x.warehouse_id === warehouseId) || bookings[0];
  const cover = useLoad(() => (b ? get('/api/insurance/cover-status', { warehouse_id: b.warehouse_id }) : Promise.resolve(null)), [b && b.warehouse_id]);
  const waiting = useLoad(() => get('/api/warehouses/stock/registered'));
  const w = ((waiting.data && waiting.data.warehouses) || []).find((x) => b && x.warehouse_id === b.warehouse_id);
  const ready = (w && w.items) || [];
  const [off, setOff] = useState({});   // everything registered goes, unless it is unticked
  const picked = ready.filter((i) => !off[i.stock_item_id]);
  const [mode, setMode] = useState('OWN');
  const [t, setT] = useState({ vehicle_plate: '', driver_name: '', driver_phone: '', arriving: '', pickup_address: '', pickup_contact_phone: '',
    truck: 'MINI_TRUCK', weight: '', distance: '', expected_date: '', supplier_name: '', supplier_phone: '', supplier_address: '', notes: '', bills: [], pin: null, doc2: '' });
  const setTk = (k) => (v) => setT((cur) => ({ ...cur, [k]: v }));
  const cs = cover.data;
  const total = picked.reduce((a, i) => a + i.value_npr, 0);
  const guess = estimateItems(picked.map((i) => ({ name: i.item_name, quantity: i.quantity, unit_type: i.unit_type })));
  const user = (session && session.user) || {};
  const who = useWhoLoads(b && b.warehouse_id, 'in');

  async function submit() {
    if (!b) return;
    if (!picked.length) return Alert.alert('Add goods', 'Tick at least one registered item.');
    if (mode === 'OWN' && (!t.vehicle_plate.trim() || !t.driver_phone.trim())) return Alert.alert('Truck', 'Enter the truck number and the driver\'s mobile number.');
    if (mode === 'KTM' && !t.pickup_address.trim()) return Alert.alert('Pickup', 'Where should the truck pick up the goods?');
    if (!t.bills.length) return Alert.alert('Invoice needed', 'Add a photo of the invoice (bill). Goods cannot come in without it.');
    const wrong = mode === 'ASSIST' ? dateProblem(t.expected_date, { min: today() }) : '';
    if (wrong) return Alert.alert('Expected date', wrong);
    try {
      const docs = [['Challan', t.doc2]].filter(([, u]) => u).map(([name, url]) => ({ name, url }));
      const r = await post('/api/warehouses/send-in', {
        warehouse_id: b.warehouse_id, booking_id: b.booking_id, handling_by: mode === 'ASSIST' ? undefined : who.value,
        items: picked.map((i) => ({ stock_item_id: i.stock_item_id, use_registered: true, quantity: i.quantity })),
        truck: {
          mode, vehicle_plate: t.vehicle_plate.trim() || undefined, driver_name: t.driver_name.trim() || undefined,
          driver_phone: t.driver_phone.trim() || undefined, arriving: t.arriving.trim() || undefined,
          expected_date: t.expected_date.trim() || undefined, supplier_name: t.supplier_name.trim() || undefined,
          supplier_phone: t.supplier_phone.trim() || undefined, supplier_address: t.supplier_address.trim() || undefined,
          notes: t.notes.trim() || undefined, documents: docs, invoice_urls: t.bills,
        },
      });
      if (onDone) onDone();
      pop();
      if (r.next && r.next.pick_vehicle) {
        const order = {
          movement_type: 'DIRECT_HAUL', warehouse_id: b.warehouse_id, cargo_description: r.next.cargo_description,
          required_vehicle_category: t.truck, pickup_address: t.pickup_address.trim(), pickup_lat: t.pin ? t.pin.lat : undefined, pickup_lng: t.pin ? t.pin.lng : undefined, pickup_contact_name: user.full_name || 'Client',
          pickup_contact_phone: t.pickup_contact_phone.trim() || user.phone_number || '-', destination_address: r.next.destination_address,
          dest_lat: r.next.dest_lat || undefined, dest_lng: r.next.dest_lng || undefined, consignee_name: 'Warehouse in-charge',
          consignee_phone: user.phone_number || '-', estimated_distance_km: num(t.distance), cargo_weight_kg: loadKg(t.weight, '', guess) || r.next.cargo_weight_kg,
        };
        push('FreightRequest', { title: 'Estimated fare', booking: { order, gate_pass_id: r.next.gate_pass_id, loading_help: false, night: false, full_day: false }, onDone });
      } else {
        const first = (r.items || [])[0];
        Alert.alert('Done', r.message, first ? [{ text: 'OK' }, { text: 'Print stickers', onPress: () => push('StockLabels', {
          title: first.item_name, item: { id: first.stock_item_id, item_name: first.item_name, sku_code: first.sku_code, qr_mode: first.qr_mode }, onDone,
        }) }] : undefined);
      }
      showInsuranceWarning(push, r.insurance_warning, b.warehouse_id);
    } catch (e) {
      Alert.alert('Could not continue', e.message);
    }
  }

  if (!bookings.length) {
    return <Screen><LoadState q={inv} />{!inv.loading && <Banner kind="warn">You need an active warehouse booking first.</Banner>}</Screen>;
  }
  return (
    <Screen onRefresh={() => Promise.all([inv.reload(), cover.reload(), waiting.reload()])} refreshing={inv.loading}>
      <Card>
        <Choice label="Into which warehouse?" value={b.booking_id} onChange={setBid} options={bookings.map((x) => ({ value: x.booking_id, label: x.warehouse_title }))} />
        {cs && cs.needs_first_insurance_request ? (
          <View>
            <Banner kind="error">Stock insurance is needed before your first goods come into this warehouse. Send a request first — you can pay for it later.</Banner>
            <Button kind="amber" title="Request insurance" onPress={() => { pop(); openInsurance(push, w, b.warehouse_id, onDone); }} />
          </View>
        ) : null}
        {cs && cs.has_insurance_request ? <Muted>{`Insured: ${money(cs.covered_value_npr)} — stored now: ${money(cs.stored_value_npr)}`}</Muted> : null}
      </Card>

      {cs && !cs.needs_first_insurance_request ? (
        <View>
          <Section title="What is coming?">
            <LoadState q={waiting} empty={!ready.length} emptyText="Nothing registered for this warehouse yet. Register stock first." />
            {ready.map((i) => {
              const on = !off[i.stock_item_id];
              return (
                <Card key={i.stock_item_id} onPress={() => setOff((o) => ({ ...o, [i.stock_item_id]: on }))} style={on ? { borderColor: C.green, borderWidth: 1.5 } : { opacity: 0.6 }}>
                  <View style={{ flexDirection: 'row', justifyContent: 'space-between', gap: 8 }}>
                    <P style={{ fontWeight: '800', flex: 1 }}>{`${on ? '☑' : '☐'}  ${i.item_name}`}</P>
                    <P style={{ fontWeight: '800' }}>{i.quantity}</P>
                  </View>
                  <Muted>{`${i.sku_code} · ${money(i.value_npr)}`}</Muted>
                </Card>
              );
            })}
            <Button kind="light" title="+ Register more stock" onPress={() => { pop(); push('RegisterStock', { title: 'Register stock', warehouseId: b.warehouse_id, onDone }); }} />
            {total ? <Muted style={{ marginTop: 6 }}>{`Total value ${money(total)}${cs && cs.covered_value_npr ? ` · your cover ${money(cs.covered_value_npr)}` : ''}`}</Muted> : null}
          </Section>

          {ready.length ? (
          <Card>
            <Choice label="Which truck?" value={mode} onChange={setMode} options={[{ value: 'OWN', label: 'My own truck' }, { value: 'KTM', label: 'KTM-WDC truck' }, { value: 'ASSIST', label: 'Ask the in-charge' }]} />
            {mode === 'OWN' ? (
              <View>
                <Field label="Truck number *" value={t.vehicle_plate} onChangeText={setTk('vehicle_plate')} autoCapitalize="characters" placeholder="BA 2 KHA 1234" />
                <Field label="Driver name (optional)" value={t.driver_name} onChangeText={setTk('driver_name')} autoCapitalize="words" />
                <Field label="Driver mobile *" value={t.driver_phone} onChangeText={setTk('driver_phone')} keyboardType="phone-pad" />
                <Field label="Arriving" value={t.arriving} onChangeText={setTk('arriving')} placeholder="e.g. Today 2-4 pm" />
              </View>
            ) : mode === 'KTM' ? (
              <View>
                <AddressPicker onPick={(a) => setT((cur) => ({ ...cur, pickup_address: a.address, pickup_contact_phone: a.contact_phone || cur.pickup_contact_phone }))} />
                <Field label="Pick up from *" value={t.pickup_address} onChangeText={setTk('pickup_address')} autoCapitalize="sentences" />
                <MapPick pickup point={t.pin} near={t.pickup_address} onChange={setTk('pin')} />
                <Field label="Contact phone at pickup" value={t.pickup_contact_phone} onChangeText={setTk('pickup_contact_phone')} keyboardType="phone-pad" />
                <LoadPicker label="Truck size" guess={guess} weight={t.weight} onWeight={setTk('weight')} value={t.truck} onChange={setTk('truck')} options={TRUCKS} />
                <Field label="Distance (km, approx.)" value={t.distance} onChangeText={setTk('distance')} keyboardType="numeric" />
                <Muted style={{ marginBottom: 8 }}>Next you see the estimated fare. Then owners and drivers with a matching vehicle can accept your job.</Muted>
              </View>
            ) : (
              <View>
                <Muted style={{ marginBottom: 8 }}>No time? The in-charge arranges it with your supplier and makes the gate pass. Stickers are ready now.</Muted>
                <DateField label="Expected date" value={t.expected_date} onChange={setTk('expected_date')} min="today" />
                <Field label="Supplier name" value={t.supplier_name} onChangeText={setTk('supplier_name')} autoCapitalize="words" />
                <Field label="Supplier phone" value={t.supplier_phone} onChangeText={setTk('supplier_phone')} keyboardType="phone-pad" />
                <Field label="Supplier address" value={t.supplier_address} onChangeText={setTk('supplier_address')} autoCapitalize="sentences" />
                <PhotoField label="Challan / packing list" value={t.doc2} onChange={setTk('doc2')} category="INBOUND_DOCUMENT" />
                <Field label="Note for the in-charge" value={t.notes} onChangeText={setTk('notes')} multiline />
              </View>
            )}
            <PhotoPages label="Invoice (bill) of the goods *" hint="Goods cannot come in without it." names={['Invoice']} value={t.bills} onChange={setTk('bills')} category="INBOUND_DOCUMENT" />
            {mode !== 'ASSIST' ? <WhoLoads who={who} goods={picked} /> : null}
            <Button kind="amber" title={mode === 'OWN' ? 'Make gate pass + stickers' : mode === 'KTM' ? 'Next: estimated fare' : 'Send to the in-charge'} onPress={submit} />
          </Card>
          ) : null}
        </View>
      ) : null}
    </Screen>
  );
}

/* ---------------- Send goods out: several items, one pass ---------------- */
export function Dispatch({ onDone }) {
  const { pop, push, session } = useApp();
  const inv = useInventory();
  const all = ((inv.data && inv.data.items) || []).filter((i) => Number(i.available_quantity) > 0);
  const whs = [...new Map(all.map((i) => [i.warehouse_id, i.warehouse_title])).entries()];
  const [wid, setWid] = useState(null);
  const w = wid || (whs[0] && whs[0][0]);
  const items = all.filter((i) => i.warehouse_id === w);
  const [qty, setQty] = useState({});
  const [mode, setMode] = useState('OWN');
  const [f, setF] = useState({ vehicle_plate: '', driver_name: '', driver_phone: '', destination_address: '', consignee_name: '', consignee_phone: '', truck: 'MINI_TRUCK', weight: '', distance: '' });
  const set = (k) => (v) => setF((cur) => ({ ...cur, [k]: v }));
  const chosen = items.map((i) => ({ i, q: int(qty[i.id]) || 0 })).filter((x) => x.q > 0);
  const guess = estimateItems(chosen.map((x) => ({ name: x.i.item_name, quantity: x.q, unit_type: x.i.unit_type })));
  const user = (session && session.user) || {};
  const who = useWhoLoads(w, 'out');
  const bump = (i, by) => setQty((c) => ({ ...c, [i.id]: String(Math.max(0, Math.min(Number(i.available_quantity), (int(c[i.id]) || 0) + by))) }));

  async function submit() {
    if (!chosen.length) return Alert.alert('How many?', 'Enter how many of each item should go out.');
    const over = chosen.find((x) => x.q > Number(x.i.available_quantity));
    if (over) return Alert.alert('Too many', `Only ${over.i.available_quantity} ${over.i.item_name} are free to send out.`);
    if (mode === 'OWN' && (!f.vehicle_plate.trim() || !f.driver_phone.trim())) return Alert.alert('Truck', 'Enter the truck number and the driver\'s mobile number.');
    if (mode === 'KTM' && (!f.destination_address.trim() || !f.consignee_name.trim() || !f.consignee_phone.trim())) return Alert.alert('Delivery', 'Enter where to deliver and the receiver.');
    try {
      const r = await post('/api/warehouses/send-out', {
        warehouse_id: w, items: chosen.map((x) => ({ stock_item_id: x.i.id, quantity: x.q })), handling_by: who.value,
        truck: { mode, vehicle_plate: f.vehicle_plate.trim() || undefined, driver_name: f.driver_name.trim() || undefined, driver_phone: f.driver_phone.trim() || undefined },
        destination_address: f.destination_address.trim() || undefined, consignee_name: f.consignee_name.trim() || undefined, consignee_phone: f.consignee_phone.trim() || undefined,
      });
      if (onDone) onDone();
      pop();
      if (r.next && r.next.pick_vehicle) {
        const order = {
          movement_type: 'WAREHOUSE_DISPATCH', warehouse_id: w, cargo_description: r.next.cargo_description, required_vehicle_category: f.truck,
          pickup_address: r.next.pickup_address, pickup_lat: r.next.pickup_lat || undefined, pickup_lng: r.next.pickup_lng || undefined,
          pickup_contact_name: 'Warehouse in-charge', pickup_contact_phone: user.phone_number || '-',
          destination_address: f.destination_address.trim(), consignee_name: f.consignee_name.trim(), consignee_phone: f.consignee_phone.trim(),
          estimated_distance_km: num(f.distance), cargo_weight_kg: loadKg(f.weight, '', guess) || r.next.cargo_weight_kg,
        };
        push('FreightRequest', { title: 'Estimated fare', booking: { order, gate_pass_id: r.next.gate_pass_id, loading_help: false, night: false, full_day: false }, onDone });
      } else {
        Alert.alert('Done', r.message);
      }
    } catch (e) {
      Alert.alert('Could not send out', e.message);
    }
  }

  return (
    <Screen onRefresh={inv.reload} refreshing={inv.loading}>
      <LoadState q={inv} empty={!all.length} emptyText="Nothing is free to send out yet. Goods can go out only after the warehouse in-charge checks them in." />
      {whs.length > 1 ? <Choice label="From which warehouse?" value={w} onChange={(v) => { setWid(v); setQty({}); }} options={whs.map(([id, title]) => ({ value: id, label: title }))} /> : null}
      {items.length ? (
        <Section title="How many of each?">
          {items.map((i) => (
            <Card key={i.id}>
              <View style={{ flexDirection: 'row', alignItems: 'center', gap: 8 }}>
                <View style={{ flex: 1 }}>
                  <P style={{ fontWeight: '800' }}>{i.item_name}</P>
                  <Muted>{`${i.available_quantity} free${i.reserved_quantity ? ` · ${i.reserved_quantity} on hold` : ''}`}</Muted>
                </View>
                <Button small kind="light" title="−" repeat onPress={() => bump(i, -1)} />
                <Field style={{ width: 70, marginBottom: 0 }} value={qty[i.id] || ''} onChangeText={(v) => setQty((c) => ({ ...c, [i.id]: v }))} keyboardType="number-pad" placeholder="0" />
                <Button small kind="light" title="+" repeat onPress={() => bump(i, 1)} />
              </View>
              <Button small kind="ghost" title={`All ${i.available_quantity}`} onPress={() => setQty((c) => ({ ...c, [i.id]: String(i.available_quantity) }))} />
            </Card>
          ))}
        </Section>
      ) : null}
      {items.length ? (
        <Card>
          <Choice label="Which truck?" value={mode} onChange={setMode} options={[{ value: 'OWN', label: 'My own truck' }, { value: 'KTM', label: 'KTM-WDC truck delivers' }]} />
          {mode === 'OWN' ? (
            <View>
              <Field label="Truck number *" value={f.vehicle_plate} onChangeText={set('vehicle_plate')} autoCapitalize="characters" />
              <Field label="Driver name (optional)" value={f.driver_name} onChangeText={set('driver_name')} autoCapitalize="words" />
              <Field label="Driver mobile *" value={f.driver_phone} onChangeText={set('driver_phone')} keyboardType="phone-pad" />
            </View>
          ) : (
            <View>
              <AddressPicker onPick={(a) => setF((cur) => ({ ...cur, destination_address: a.address, consignee_name: a.contact_name, consignee_phone: a.contact_phone }))} />
              <Field label="Deliver to *" value={f.destination_address} onChangeText={set('destination_address')} autoCapitalize="sentences" />
              <Field label="Receiver name *" value={f.consignee_name} onChangeText={set('consignee_name')} autoCapitalize="words" />
              <Field label="Receiver phone *" value={f.consignee_phone} onChangeText={set('consignee_phone')} keyboardType="phone-pad" />
              <LoadPicker label="Truck size" guess={guess} weight={f.weight} onWeight={set('weight')} value={f.truck} onChange={set('truck')} options={TRUCKS} />
              <Field label="Distance (km, approx.)" value={f.distance} onChangeText={set('distance')} keyboardType="numeric" />
            </View>
          )}
          <WhoLoads who={who} goods={chosen.map((x) => ({ unit_type: x.i.unit_type, quantity: x.q }))} />
          <Banner kind="info">The goods go on hold now. They leave when the in-charge has loaded them and the guard lets the truck out.</Banner>
          <Button title={mode === 'OWN' ? `Make gate pass (${chosen.reduce((a, x) => a + x.q, 0)} units)` : 'Next: estimated fare'} onPress={submit} />
        </Card>
      ) : null}
    </Screen>
  );
}
