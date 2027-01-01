import React, { useState } from 'react';
import { Alert, Pressable, View } from 'react-native';
import { Text } from '../../ui/text';
import { del, get, post } from '../../api/client';
import {
  Badge, Banner, Button, C, Card, Choice, Field, FormModal, H2, LoadState, Muted, P, Row, Screen, confirm, useLoad,
} from '../../ui/kit';
import StockStatement from '../common/StockStatement';
import { siteId } from './inchargeUtil';
import { CountSheet, PutAway, RackCount, RackMap } from './InchargeRacks';

const RACKED = 'RACKED_WAREHOUSE'; // the only type with bays and racks

export default function InchargeStock({ site, picker }) {
  const [mode, setMode] = useState('dock');
  const [how, setHow] = useState('number');      // a stock count: by number, or by scanning stickers
  const wid = siteId(site);
  const racked = !!site && site.space_type === RACKED;
  const lay = useLoad(() => (racked ? get(`/api/incharge/warehouses/${wid}/layout`) : Promise.resolve(null)), [wid, racked]);
  const laidOut = !!(racked && lay.data && lay.data.has_layout);
  const waitLayout = racked && !lay.data && (mode === 'put' || mode === 'map' || mode === 'count');
  const m = (mode === 'put' && !laidOut && !waitLayout) || (mode === 'map' && !racked) ? 'dock' : mode;
  const props = { wid, picker };
  return (
    <View style={{ flex: 1 }}>
      <View style={{ paddingHorizontal: 16, paddingTop: 12 }}>
        <Choice value={m} onChange={setMode} options={[
          { value: 'dock', label: 'Check arrivals' },
          ...(laidOut ? [{ value: 'put', label: 'Put away' }] : []),
          { value: 'count', label: 'Stock count' },
          ...(racked ? [{ value: 'map', label: laidOut ? 'Map' : 'Bay map' }] : []),
          { value: 'statement', label: 'Stock statement' },
        ]} />
        {m === 'count' ? <Choice label="How do you count?" value={how} onChange={setHow} options={[{ value: 'number', label: 'Write the numbers' }, { value: 'scan', label: 'Scan stickers' }]} /> : null}
      </View>
      {m === 'statement' ? <StockStatement /> : m === 'dock' ? <DockCheck />
        : waitLayout ? <Screen onRefresh={lay.reload}>{picker}<LoadState q={lay} /></Screen>
          : m === 'put' ? <PutAway key={wid} {...props} />
            : m === 'map' ? (laidOut ? <RackMap key={wid} {...props} /> : <BayMap site={site} picker={picker} />)
              : how === 'number' ? <NumberCount key={wid} {...props} site={site} />
                : laidOut ? <RackCount key={wid} {...props} /> : <BayCount key={wid} {...props} site={site} racked={racked} />}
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
      <Muted style={{ marginBottom: 10 }}>Stock to check: goods clients wrote down that are not checked in yet. The client cannot send them out until you count and confirm them. If a truck has a gate pass, count them under Gate.</Muted>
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
          ...(item && item.uses_bays ? [{ key: 'bay', label: 'Bay / rack (you can also use Put away later)', default: item.bay_rack_location || '', autoCapitalize: 'characters' }] : []),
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

/* ---------------- Stock count without scanning: write the number of each kind of goods ---------------- */
function NumberCount({ wid, site, picker }) {
  const q = useLoad(() => (wid ? get('/api/incharge/stock-count/by-number', { warehouse_id: wid }) : Promise.resolve([])), [wid]);
  const [f, setF] = useState({});
  const [r, setR] = useState(null);
  const [busy, setBusy] = useState(false);
  const list = q.data || [];
  const counted = list.filter((i) => f[i.stock_item_id] !== undefined && f[i.stock_item_id] !== '');
  if (!site) return <Screen><Muted>You are not assigned to a warehouse yet.</Muted></Screen>;
  async function save() {
    if (!counted.length) return Alert.alert('Count first', 'Write how many you counted of at least one kind of goods.');
    setBusy(true);
    try {
      const d = await post('/api/incharge/stock-count/by-number', { warehouse_id: wid, counts: counted.map((i) => ({ stock_item_id: i.stock_item_id, counted: parseInt(f[i.stock_item_id], 10) })) });
      setR(d);
      Alert.alert('Saved', d.message);
      setF({});
      q.reload();
    } catch (e) { Alert.alert('Could not save', e.message); } finally { setBusy(false); }
  }
  return (
    <Screen onRefresh={q.reload} refreshing={q.loading}>
      {picker}
      {r ? (
        <Card style={{ borderColor: r.different ? C.red : C.green, borderWidth: 2 }}>
          <Banner kind={r.different ? 'warn' : 'ok'}>{r.message}</Banner>
          {r.rows.map((x) => <Row key={x.item_name} label={x.item_name} value={`${x.counted} counted, ${x.records} in the records`} strong={x.counted !== x.records} />)}
        </Card>
      ) : null}
      <Muted style={{ marginBottom: 10 }}>Count the goods and write the number. You can leave out what you did not count.</Muted>
      <LoadState q={q} empty={!list.length} emptyText="No goods in this warehouse now." />
      {list.map((i) => (
        <Card key={i.stock_item_id} style={{ flexDirection: 'row', alignItems: 'center', gap: 12 }}>
          <View style={{ flex: 1 }}>
            <P style={{ fontWeight: '800' }}>{i.item_name}</P>
            <Muted>{[i.client_name, i.place].filter(Boolean).join(' · ')}</Muted>
            <Muted>{`${i.on_hand} in the records`}</Muted>
            {i.on_hold ? <Muted>{`${i.on_hold} of them wait for a truck`}</Muted> : null}
          </View>
          <Field style={{ width: 120, marginBottom: 0 }} accessibilityLabel={i.item_name} placeholder="Counted" keyboardType="number-pad" value={f[i.stock_item_id] || ''}
            onChangeText={(v) => setF((c) => ({ ...c, [i.stock_item_id]: v.replace(/[^0-9]/g, '') }))} />
        </Card>
      ))}
      {list.length ? <Button title="Save the count" onPress={save} loading={busy} /> : null}
      <View style={{ height: 70 }} />
    </Screen>
  );
}

/* ---------------- 5. Stock count by scanning every sticker (warehouses without numbered places) ---------------- */
function BayCount({ wid, site, racked, picker }) {
  const hist = useLoad(() => (wid ? get('/api/incharge/stock-count', { warehouse_id: wid }) : Promise.resolve([])), [wid]);
  const [bay, setBay] = useState('');
  if (!site) return <Screen><Muted>You are not assigned to a warehouse yet.</Muted></Screen>;
  return (
    <Screen onRefresh={hist.reload} refreshing={hist.loading}>
      {picker}
      {racked ? <Field label="Bay / rack" value={bay} onChangeText={setBay} autoCapitalize="characters" placeholder="e.g. BAY-A" /> : null}
      {racked && !bay.trim() ? <Muted style={{ marginBottom: 12 }}>Type the bay you want to count first.</Muted> : (
        <CountSheet wid={wid} bay={racked ? bay.trim() : 'WHOLE SPACE'} exact={racked} emptyOk={racked} onDone={hist.reload}
          title={racked ? `Count bay ${bay.trim().toUpperCase()}` : 'Count one client’s goods'}
          note={racked ? undefined : 'Scan every box in the space of one client. The app tells you what is missing or should not be there.'} />
      )}
      <H2>Past counts</H2>
      <LoadState q={hist} empty={!(hist.data || []).length} emptyText="Nothing counted yet." />
      {(hist.data || []).map((h) => (
        <Card key={h.id}>
          <View style={{ flexDirection: 'row', justifyContent: 'space-between' }}>
            <P style={{ fontWeight: '800' }}>{h.bay}</P>
            <Badge text={h.missing ? `${h.missing} MISSING` : 'OK'} />
          </View>
          <Muted>{h.found}/{h.expected} found · {h.extra} from elsewhere · {h.unknown} unknown · {h.created_at}</Muted>
        </Card>
      ))}
      <View style={{ height: 70 }} />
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
