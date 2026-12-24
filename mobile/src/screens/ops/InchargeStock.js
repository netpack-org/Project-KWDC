import React, { useState } from 'react';
import { Alert, Pressable, Text, View } from 'react-native';
import { del, get, post } from '../../api/client';
import {
  Badge, Banner, Button, C, Card, Choice, Field, FormModal, H2, LoadState, Muted, P, Row, Screen, confirm, useLoad,
} from '../../ui/kit';
import QrScanner from '../../ui/QrScanner';
import StockStatement from '../common/StockStatement';
import { siteId } from './inchargeUtil';

export default function InchargeStock({ site, picker }) {
  const [mode, setMode] = useState('dock');
  return (
    <View style={{ flex: 1 }}>
      <View style={{ paddingHorizontal: 16, paddingTop: 12 }}>
        <Choice value={mode} onChange={setMode} options={[
          { value: 'dock', label: 'Check arrivals' }, { value: 'count', label: 'Count a bay' }, { value: 'map', label: 'Bay map' }, { value: 'statement', label: 'Stock statement' },
        ]} />
      </View>
      {mode === 'statement' ? <StockStatement /> : mode === 'dock' ? <DockCheck /> : mode === 'count' ? <BayCount site={site} picker={picker} /> : <BayMap site={site} picker={picker} />}
    </View>
  );
}

/* ---------------- Stock check at the dock ---------------- */
function DockCheck() {
  const q = useLoad(() => get('/api/incharge/stock-to-check'));
  const [item, setItem] = useState(null);
  const list = q.data || [];
  return (
    <Screen onRefresh={q.reload} refreshing={q.loading}>
      <Muted style={{ marginBottom: 10 }}>Stock to check: goods clients wrote down that are not checked in yet. The client cannot send them out until you scan or count them. If a truck has a gate pass, use Gate → Check goods in to scan each box.</Muted>
      <LoadState q={q} empty={!list.length} emptyText="Nothing waiting to be checked." />
      {list.map((s) => (
        <Card key={s.id}>
          <View style={{ flexDirection: 'row', justifyContent: 'space-between' }}>
            <P style={{ fontWeight: '800', flex: 1 }}>{s.item_name}</P>
            <Badge text={s.open_pass || 'NOT CHECKED'} />
          </View>
          <Muted>{s.sku_code} · {s.warehouse_title}{s.client_name ? ` · ${s.client_name}` : ''}</Muted>
          <Row label="Client says" value={`${s.expected_quantity} ${String(s.unit_type || '').toLowerCase()}`} strong />
          {s.in_storage_quantity ? <Row label="Already checked in" value={s.in_storage_quantity} /> : null}
          <Row label="Location" value={s.bay_rack_location} />
          <Button small title="Count & confirm" onPress={() => setItem(s)} />
        </Card>
      ))}
      <View style={{ height: 70 }} />
      <FormModal
        visible={!!item}
        title={item ? `Check ${item.item_name}` : ''}
        fields={[
          { key: 'qty', label: 'Quantity you counted', keyboardType: 'numeric', default: item ? String(item.expected_quantity) : '' },
          { key: 'bay', label: 'Bay / rack', default: item ? item.bay_rack_location || '' : '', autoCapitalize: 'characters' },
          { key: 'notes', label: 'Notes (damage, shortage...)', multiline: true },
        ]}
        submitLabel="Confirm"
        onClose={() => setItem(null)}
        onSubmit={async (v) => {
          const r = await post(`/api/incharge/stock/${item.id}/verify`, {
            verified_quantity: parseFloat(v.qty), bay_rack_location: v.bay || undefined, notes: v.notes || undefined,
          });
          Alert.alert('Saved', r.message || 'Stock checked.');
          setItem(null);
          q.reload();
        }}
      />
    </Screen>
  );
}

/* ---------------- 5. Count one bay by scanning every sticker ---------------- */
function BayCount({ site, picker }) {
  const wid = siteId(site);
  const hist = useLoad(() => (wid ? get('/api/incharge/stock-count', { warehouse_id: wid }) : Promise.resolve([])), [wid]);
  const [bay, setBay] = useState('');
  const [codes, setCodes] = useState([]);
  const [scan, setScan] = useState(false);
  const [expected, setExpected] = useState(null);
  const [move, setMove] = useState(true);
  const [busy, setBusy] = useState(false);
  const [result, setResult] = useState(null);

  async function showExpected() {
    if (!bay.trim()) return Alert.alert('Bay', 'Type the bay / rack name first, e.g. BAY-A.');
    try { setExpected(await get(`/api/incharge/warehouses/${wid}/bay-units`, { bay: bay.trim() })); } catch (e) { Alert.alert('Could not load', e.message); }
  }
  function onScan(code) {
    setCodes((cur) => (cur.includes(code) ? cur : [...cur, code]));
  }
  async function finish() {
    if (!bay.trim()) return Alert.alert('Bay', 'Type the bay / rack name first.');
    if (!codes.length && !(await confirm('Nothing scanned', 'Record that this bay is empty?'))) return;
    setBusy(true);
    try {
      const r = await post('/api/incharge/stock-count', { warehouse_id: wid, bay: bay.trim(), codes, apply_moves: move });
      setResult(r);
      setCodes([]);
      hist.reload();
    } catch (e) { Alert.alert('Could not check', e.message); } finally { setBusy(false); }
  }

  if (!site) return <Screen><Muted>You are not assigned to a warehouse yet.</Muted></Screen>;
  return (
    <Screen onRefresh={hist.reload} refreshing={hist.loading}>
      {picker}
      <Card>
        <H2>Count a bay</H2>
        <Muted style={{ marginBottom: 10 }}>Stand in one bay and scan every box sticker. The app tells you what is missing or should not be there.</Muted>
        <Field label="Bay / rack" value={bay} onChangeText={(v) => { setBay(v); setExpected(null); setResult(null); }} autoCapitalize="characters" placeholder="e.g. BAY-A" />
        <Button small kind="ghost" title="What should be in this bay?" onPress={showExpected} />
        {expected ? <Muted style={{ marginBottom: 8 }}>{expected.length} sticker(s) are recorded in {bay.toUpperCase()}.</Muted> : null}
        <Row label="Scanned so far" value={codes.length} strong />
        <View style={{ flexDirection: 'row', gap: 8 }}>
          <Button kind="amber" title={codes.length ? 'Scan more' : 'Start scanning'} onPress={() => setScan(true)} style={{ flex: 1 }} />
          {codes.length ? <Button kind="light" title="Clear" onPress={() => setCodes([])} style={{ flex: 1 }} /> : null}
        </View>
        <Choice label="Boxes from another bay found here" value={move} onChange={setMove} options={[
          { value: true, label: 'Update their bay to this one' }, { value: false, label: 'Only report' },
        ]} />
        <Button title="Check count" onPress={finish} loading={busy} />
      </Card>
      {result ? (
        <Card style={{ borderColor: result.missing.length || result.extra.length || result.unknown.length ? '#dc2626' : '#059669', borderWidth: 2 }}>
          <H2>{result.bay}: {result.found} of {result.expected} found</H2>
          <Banner kind={result.missing.length ? 'error' : 'ok'}>{result.message}</Banner>
          {result.missing.length ? <P style={{ fontWeight: '800' }}>Missing ({result.missing.length})</P> : null}
          {result.missing.slice(0, 30).map((u) => <Muted key={u.qr}>• {u.serial} – {u.item_name}</Muted>)}
          {result.extra.length ? <P style={{ fontWeight: '800', marginTop: 8 }}>From another bay ({result.extra.length}){result.moved ? ' – moved here' : ''}</P> : null}
          {result.extra.slice(0, 30).map((u) => <Muted key={u.qr}>• {u.serial} – recorded in {u.bay}</Muted>)}
          {result.unknown.length ? <P style={{ fontWeight: '800', marginTop: 8 }}>Unknown codes ({result.unknown.length})</P> : null}
          {result.unknown.slice(0, 20).map((c) => <Muted key={c}>• {c}</Muted>)}
        </Card>
      ) : null}
      <H2>Past counts</H2>
      <LoadState q={hist} empty={!(hist.data || []).length} emptyText="No bay counted yet." />
      {(hist.data || []).map((h) => (
        <Card key={h.id}>
          <View style={{ flexDirection: 'row', justifyContent: 'space-between' }}>
            <P style={{ fontWeight: '800' }}>{h.bay}</P>
            <Badge text={h.missing ? `${h.missing} MISSING` : 'OK'} />
          </View>
          <Muted>{h.found}/{h.expected} found · {h.extra} other bay · {h.unknown} unknown · {h.created_at}</Muted>
        </Card>
      ))}
      <View style={{ height: 70 }} />
      <QrScanner visible={scan} continuous count={codes.length} onScanned={onScan} onClose={() => setScan(false)} />
    </Screen>
  );
}

/* ---------------- 7. Bay map ---------------- */
const TILE = { EMPTY: ['#dcfce7', '#047857'], PARTLY_FULL: ['#dbeafe', '#1d4ed8'], ALMOST_FULL: ['#fef3c7', '#b45309'], FULL: ['#fee2e2', '#b91c1c'], IN_USE: ['#e2e8f0', '#334155'] };

function BayMap({ site, picker }) {
  const wid = siteId(site);
  const q = useLoad(() => (wid ? get(`/api/incharge/warehouses/${wid}/bay-map`) : Promise.resolve(null)), [wid]);
  const [edit, setEdit] = useState(null); // {} for new, bay for existing
  const d = q.data || {};
  const bays = d.bays || [];
  const sum = d.summary || {};
  if (!site) return <Screen><Muted>You are not assigned to a warehouse yet.</Muted></Screen>;
  return (
    <Screen onRefresh={q.reload} refreshing={q.loading}>
      {picker}
      <Muted style={{ marginBottom: 8 }}>Green = empty, blue = partly full, yellow = almost full, red = full. Grey = in use but no size set. Tap a bay to set how many units it holds.</Muted>
      <View style={{ flexDirection: 'row', flexWrap: 'wrap', gap: 6, marginBottom: 10 }}>
        <Badge text={`${sum.EMPTY || 0} EMPTY`} /><Badge text={`${sum.PARTLY_FULL || 0} PARTLY_FULL`} />
        <Badge text={`${sum.ALMOST_FULL || 0} ALMOST FULL`} /><Badge text={`${sum.FULL || 0} FULL`} />
      </View>
      <LoadState q={q} empty={!bays.length} emptyText="No bays yet. Add your bays below." />
      <View style={{ flexDirection: 'row', flexWrap: 'wrap', gap: 10 }}>
        {bays.map((b) => {
          const [bg, fg] = TILE[b.status] || TILE.IN_USE;
          return (
            <Pressable key={b.code} onPress={() => setEdit(b)} style={{ width: '47%', backgroundColor: bg, borderRadius: 12, padding: 12, borderWidth: 1, borderColor: fg }}>
              <Text style={{ color: fg, fontWeight: '900', fontSize: 16 }}>{b.code}</Text>
              {b.label ? <Text style={{ color: fg, fontSize: 12 }}>{b.label}</Text> : null}
              <Text style={{ color: fg, marginTop: 4 }}>{b.used_units}{b.capacity_units ? ` / ${b.capacity_units}` : ''} units</Text>
              {b.fill_percent != null ? (
                <View style={{ height: 6, backgroundColor: '#ffffff99', borderRadius: 3, marginTop: 6 }}>
                  <View style={{ width: `${Math.min(100, b.fill_percent)}%`, height: 6, backgroundColor: fg, borderRadius: 3 }} />
                </View>
              ) : null}
              <Text style={{ color: fg, fontSize: 11, marginTop: 4 }}>{b.items} stock entr{b.items === 1 ? 'y' : 'ies'}</Text>
            </Pressable>
          );
        })}
      </View>
      {d.whole_space_units ? <Banner kind="info">{d.whole_space_units} units are stored as "whole leased space" (not in a bay).</Banner> : null}
      <Button kind="light" title="+ Add a bay" onPress={() => setEdit({})} style={{ marginTop: 12 }} />
      <View style={{ height: 70 }} />
      <FormModal
        visible={!!edit}
        title={edit && edit.code ? `Bay ${edit.code}` : 'New bay'}
        note={edit && edit.code && !edit.defined ? 'This bay comes from stock records. Set its size to see how full it is.' : null}
        fields={[
          { key: 'code', label: 'Bay / rack name', default: edit ? edit.code || '' : '', autoCapitalize: 'characters', placeholder: 'e.g. BAY-A' },
          { key: 'label', label: 'Description (optional)', default: edit ? edit.label || '' : '', autoCapitalize: 'sentences', placeholder: 'e.g. Near the shutter' },
          { key: 'cap', label: 'How many units fit (pallets / cartons)', keyboardType: 'number-pad', default: edit && edit.capacity_units ? edit.capacity_units : '' },
        ]}
        submitLabel="Save"
        extra={edit && edit.id ? (
          <Button small kind="ghost" title="Remove this bay from the map" onPress={async () => {
            if (!(await confirm('Remove bay', 'Stock records are not changed. Remove?'))) return;
            try { await del(`/api/incharge/warehouses/${wid}/bays/${edit.id}`); setEdit(null); q.reload(); } catch (e) { Alert.alert('Could not remove', e.message); }
          }} />
        ) : null}
        onClose={() => setEdit(null)}
        onSubmit={async (v) => {
          if (!String(v.code || '').trim()) throw new Error('Enter the bay name.');
          const cap = parseInt(v.cap, 10);
          await post(`/api/incharge/warehouses/${wid}/bays`, { code: v.code.trim().toUpperCase(), label: v.label || undefined, capacity_units: cap > 0 ? cap : undefined });
          setEdit(null);
          q.reload();
        }}
      />
    </Screen>
  );
}
