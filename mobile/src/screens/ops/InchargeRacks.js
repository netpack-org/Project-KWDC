import React, { useCallback, useRef, useState } from 'react';
import { Alert, Pressable, View } from 'react-native';
import { Text } from '../../ui/text';
import { get, post } from '../../api/client';
import { Banner, Button, C, Card, Choice, Field, FormModal, H2, LoadState, Muted, P, Row, Screen, confirm, isDark, useLoad } from '../../ui/kit';
import { buzz } from '../../ui/fx';
import QrScanner from '../../ui/QrScanner';
import { n } from '../../ui/space';

// Daily work in a Racked Warehouse with numbered places: put goods away, see what is where, count bay by bay.
const base = (wid) => `/api/incharge/warehouses/${wid}/layout`;
const units = (x) => `${n(x)} unit${x === 1 ? '' : 's'}`;

/** Text box + scan button: for a sticker the camera cannot read, the code can be typed. */
function ScanRow({ label, placeholder, scanTitle, onScan, onTyped, big }) {
  const [v, setV] = useState('');
  const take = () => { const code = v.trim(); if (code) { setV(''); return onTyped(code); } return undefined; };
  return (
    <View>
      <Button kind={big ? 'amber' : 'light'} title={scanTitle} onPress={onScan} style={{ height: 56, marginBottom: 10 }} />
      <View style={{ flexDirection: 'row', gap: 8, alignItems: 'flex-end' }}>
        <Field style={{ flex: 1 }} label={label} value={v} onChangeText={setV} placeholder={placeholder} autoCapitalize="characters" autoCorrect={false} onSubmitEditing={take} />
        <Button small kind="light" title="OK" onPress={take} style={{ marginBottom: 12, height: 44, minWidth: 56 }} />
      </View>
    </View>
  );
}

/* ---------------- Put goods away: scan the goods, scan the place ---------------- */
export function PutAway({ wid, picker }) {
  const q = useLoad(() => get(`${base(wid)}/waiting`), [wid]);
  const [load, setLoad] = useState(null); // what the scanned stickers are, with the best free places
  const [scan, setScan] = useState(null); // 'goods' | 'place'
  const [count, setCount] = useState(0);
  const [refused, setRefused] = useState([]);
  const [heavy, setHeavy] = useState(null); // {to, message}: the place refused the weight
  const [done, setDone] = useState('');
  const codes = useRef([]);
  const line = useRef(Promise.resolve()); // stickers are checked one after another, none is lost when scanning fast
  const seen = useRef(new Set());
  const w = q.data || {};
  const rows = w.rows || [];

  function restart() {
    codes.current = [];
    seen.current = new Set();
    setCount(0);
    setLoad(null);
    setRefused([]);
  }

  async function check(next) {
    const d = await post(`${base(wid)}/scan`, { codes: next });
    codes.current = next;
    setCount(next.length);
    setLoad(d);
  }

  function addGoods(code) {
    if (seen.current.has(code)) return line.current;
    seen.current.add(code);
    setDone('');
    line.current = line.current.then(async () => {
      try {
        await check([...codes.current, code]);
        buzz(30);
      } catch (e) {
        buzz(500);
        if (e.network) seen.current.delete(code); // no internet: the same sticker can be scanned again
        setRefused((r) => [...r, e.message]);
      }
    });
    return line.current;
  }

  async function place(to, weight) {
    if (!codes.current.length) return;
    try {
      const r = await post(`${base(wid)}/scan-put`, { codes: codes.current, to, weight_kg: weight });
      buzz(60);
      setHeavy(null);
      restart();
      setDone(r.message);
      q.reload();
    } catch (e) {
      buzz(500);
      // The recorded weight may only be a default: the in-charge can type the real one.
      if (/^Too heavy/.test(e.message)) setHeavy({ to, message: e.message });
      else Alert.alert('Not put there', e.message);
    }
  }

  async function take(r) {
    restart();
    setDone('');
    try { await check(r.codes.slice(0, 500)); r.codes.forEach((c) => seen.current.add(c)); } catch (e) { Alert.alert('Could not open', e.message); }
  }

  const scanGoods = () => { setRefused([]); setScan('goods'); };
  const names = load ? [...new Set(load.lines.map((l) => l.item_name))].join(', ') : '';
  return (
    <Screen onRefresh={q.reload} refreshing={q.loading}>
      {picker}
      {done ? <Banner kind="ok">✓ {done}</Banner> : null}
      <Card style={load ? { borderColor: C.amber, borderWidth: 2 } : null}>
        {!load ? (
          <View>
            <H2>1. Scan the goods</H2>
            <Muted style={{ marginBottom: 10 }}>Scan the pallet sticker, or each box. To move everything out of a place, scan the sticker of that place.</Muted>
            <ScanRow big scanTitle="📷 Scan goods" onScan={scanGoods} label="Or type the sticker number" placeholder="Pallet, box or lot" onTyped={(c) => { setRefused([]); return addGoods(c); }} />
          </View>
        ) : (
          <View>
            <H2>{names}</H2>
            <Muted>{units(load.units)}{load.pallets.length ? ` · pallet ${load.pallets.join(', ')}` : ''}{load.weight_kg ? ` · ${n(load.weight_kg)} kg` : ''}</Muted>
            <Muted>{load.client_name} · now: {[...new Set(load.lines.map((l) => l.place))].join(', ')}</Muted>
            <View style={{ flexDirection: 'row', gap: 8, marginBottom: 14 }}>
              <Button small kind="light" title="+ Scan more" onPress={scanGoods} style={{ flex: 1 }} />
              <Button small kind="light" title="Start again" onPress={restart} style={{ flex: 1 }} />
            </View>
            <H2>2. Scan the place where you put it</H2>
            {load.suggestions.length ? (
              <View style={{ marginBottom: 10 }}>
                <Muted style={{ marginBottom: 6 }}>Best free places. Tap one if you put it there.</Muted>
                {load.suggestions.map((x, i) => (
                  <Pressable key={x.code} accessibilityRole="button"
                    onPress={async () => { if (await confirm(`Put in ${x.code}?`, `${names}, ${units(load.units)}`)) place(x.code); }}
                    style={{ flexDirection: 'row', alignItems: 'center', gap: 10, borderWidth: i ? 1 : 2, borderColor: C.green, backgroundColor: C.greenBg, borderRadius: 12, padding: 12, marginBottom: 8 }}>
                    <Text style={{ color: C.green, fontWeight: '900', fontSize: 17 }}>{x.code}</Text>
                    <Text style={{ color: C.green, fontSize: 13, flex: 1 }}>{x.why}</Text>
                  </Pressable>
                ))}
              </View>
            ) : <Banner kind="warn">No free place fits all of it. Scan fewer boxes, or make room.</Banner>}
            <ScanRow big scanTitle="📷 Scan the place" onScan={() => setScan('place')} label="Or type the place" placeholder="e.g. A-01-02-1-1" onTyped={(c) => place(c)} />
          </View>
        )}
        {refused.length ? <Banner kind="error">{refused.slice(-3).join('\n')}</Banner> : null}
      </Card>

      {load ? null : (
        <View>
          <H2>Waiting for a place ({rows.length + (w.more || 0)})</H2>
          <LoadState q={q} empty={!rows.length} emptyText="Everything has a place." />
      {rows.map((r, i) => (
        <Card key={`${r.item_id}-${r.pallet || i}`}>
          <P style={{ fontWeight: '800' }}>{r.item_name}</P>
          <Muted>{r.pallet ? `Pallet ${r.pallet} · ` : ''}{units(r.units)}{r.weight_kg ? ` · ${n(r.weight_kg)} kg` : ''} · {r.client_name}</Muted>
          {r.suggestion ? <Row label="Best place" value={r.suggestion.code} strong /> : <Muted style={{ color: C.red }}>No free place fits all of it.</Muted>}
          <Button small title="Put this away" onPress={() => take(r)} />
        </Card>
      ))}
      {w.more ? <Muted>and {n(w.more)} more</Muted> : null}
        </View>
      )}
      <View style={{ height: 70 }} />
      <QrScanner visible={scan === 'goods'} continuous count={count} onScanned={addGoods} onClose={() => setScan(null)} />
      <QrScanner visible={scan === 'place'} onScanned={(c) => { setScan(null); place(c); }} onClose={() => setScan(null)} />
      <FormModal
        visible={!!heavy}
        title="Too heavy for this place"
        note={heavy ? `${heavy.message}\n\nChoose a stronger place. Or, if you weighed the goods, type the real total weight.` : ''}
        fields={[{ key: 'kg', label: 'Real total weight (kg)', keyboardType: 'numeric' }]}
        submitLabel="Put it there"
        onClose={() => setHeavy(null)}
        onSubmit={async (v) => {
          const kg = parseFloat(v.kg);
          if (!(kg > 0)) throw new Error('Type the weight in kg.');
          await place(heavy.to, kg);
        }}
      />
    </Screen>
  );
}

/* ---------------- Map of the zones and bays (also used by the partner who owns the building) ---------------- */
const LOOK = {
  EMPTY: [['#dcfce7', '#047857'], ['#064e3b', '#6ee7b7']], SOME: [['#dbeafe', '#1d4ed8'], ['#1e3a8a', '#bfdbfe']],
  NEARLY: [['#fef3c7', '#92400e'], ['#78350f', '#fde68a']], FULL: [['#fee2e2', '#b91c1c'], ['#7f1d1d', '#fecaca']],
  BLOCKED: [['#e2e8f0', '#475569'], ['#334155', '#cbd5e1']],
};
const look = (k) => LOOK[k][isDark() ? 1 : 0];
function bayState(b) {
  const usable = b.places - b.blocked;
  if (!usable) return 'BLOCKED';
  if (b.filled >= usable) return 'FULL';
  if (b.filled / usable >= 0.85) return 'NEARLY';
  return b.units ? 'SOME' : 'EMPTY';
}

function Tile({ code, text, state, onPress }) {
  const [bg, fg] = look(state);
  return (
    <Pressable onPress={onPress} accessibilityRole="button" style={{ width: '31.5%', backgroundColor: bg, borderRadius: 10, padding: 9, borderWidth: 1, borderColor: fg }}>
      <Text style={{ color: fg, fontWeight: '900', fontSize: 14 }}>{code}</Text>
      <Text style={{ color: fg, fontSize: 11, marginTop: 2 }}>{text}</Text>
    </Pressable>
  );
}
const Grid = ({ children }) => <View style={{ flexDirection: 'row', flexWrap: 'wrap', gap: 7, marginBottom: 10 }}>{children}</View>;

export function RackMap({ wid, picker }) {
  const q = useLoad(() => get(base(wid)), [wid]);
  const [bay, setBay] = useState(null);
  const d = q.data;
  if (bay) return <BayInside wid={wid} code={bay} onBack={() => setBay(null)} />;
  const u = d && d.utilization;
  return (
    <Screen onRefresh={q.reload} refreshing={q.loading}>
      {picker}
      <LoadState q={q} empty={d && !d.has_layout} emptyText="This warehouse has no layout yet. Ask KTM-WDC or the owner to draw it on the website." />
      {d && d.has_layout ? (
        <View>
          <Card>
            <H2>{u.percent}% full</H2>
            <View style={{ height: 10, borderRadius: 5, backgroundColor: C.border, overflow: 'hidden', marginBottom: 8 }}>
              <View style={{ width: `${Math.min(100, u.percent)}%`, height: 10, backgroundColor: u.warn ? C.red : C.green }} />
            </View>
            <Row label="Places filled" value={`${n(u.filled)} of ${n(u.places - u.blocked)}`} />
            <Row label="Free places" value={n(u.free)} strong />
            <Row label="Places leased" value={n(u.leased)} />
            {d.units_without_place ? <Row label="Goods without a place" value={units(d.units_without_place)} /> : null}
          </Card>
          {u.warn ? <Banner kind="error">Almost no room left to move goods. Send goods out before taking more.</Banner> : null}
          {d.too_heavy.length ? <Banner kind="error">Too heavy for the rack: {d.too_heavy.join(', ')}. Move some goods.</Banner> : null}
          <Muted style={{ marginBottom: 10 }}>Green = empty, blue = some goods, yellow = nearly full, red = full, grey = blocked. Tap a bay to see inside.</Muted>
          {d.zones.map((z) => (
            <View key={z.id}>
              <H2>Zone {z.code}{z.name ? ` · ${z.name}` : ''}</H2>
              <Muted style={{ marginBottom: 8 }}>{d.run_by_partner ? `${z.is_private ? 'Private' : 'Shared'} · ` : ''}{n(z.filled)} of {n(z.places)} places filled</Muted>
              {[...new Set(z.bays.map((b) => b.aisle || 0))].map((a) => (
                <View key={a}>
                  {a ? <Muted style={{ marginBottom: 4 }}>Aisle {a}</Muted> : null}
                  <Grid>
                    {z.bays.filter((b) => (b.aisle || 0) === a).map((b) => (
                      <Tile key={b.code} code={b.code} state={bayState(b)} text={bayState(b) === 'BLOCKED' ? 'blocked' : `${b.filled}/${b.places - b.blocked} filled`} onPress={() => setBay(b.code)} />
                    ))}
                  </Grid>
                </View>
              ))}
            </View>
          ))}
        </View>
      ) : null}
      <View style={{ height: 70 }} />
    </Screen>
  );
}

function BayInside({ wid, code, onBack }) {
  const q = useLoad(() => get(`${base(wid)}/bay`, { code }), [wid, code]);
  const d = q.data || { places: [], loose: [] };
  const goods = (list) => list.map((g, i) => (
    <Muted key={`${g.item_id}-${i}`} style={{ color: C.text }}>{g.item_name} · {units(g.units)}{g.client_name ? ` · ${g.client_name}` : ''}</Muted>
  ));
  return (
    <Screen onRefresh={q.reload} refreshing={q.loading}>
      <Button small kind="light" title="‹ Back to the map" onPress={onBack} style={{ alignSelf: 'flex-start', marginBottom: 10 }} />
      <H2>Bay {code}</H2>
      <LoadState q={q} />
      {d.loose.length ? <Card><P style={{ fontWeight: '800' }}>Exact place not known</P>{goods(d.loose)}</Card> : null}
      {d.places.map((p) => (
        <Card key={p.id} style={p.too_heavy ? { borderColor: C.red, borderWidth: 2 } : null}>
          <View style={{ flexDirection: 'row', justifyContent: 'space-between' }}>
            <P style={{ fontWeight: '900' }}>{p.code}</P>
            <Muted>Level {p.level}{p.level === 1 ? ' (ground)' : ''}</Muted>
          </View>
          {p.is_blocked ? <Muted style={{ color: C.red }}>Blocked{p.note ? `: ${p.note}` : ''}</Muted> : p.goods.length ? goods(p.goods) : <Muted>Empty</Muted>}
          {p.weight_kg || p.max_weight_kg ? <Muted>{p.weight_kg ? `${n(p.weight_kg)} kg` : ''}{p.weight_kg && p.max_weight_kg ? ' · ' : ''}{p.max_weight_kg ? `holds up to ${n(p.max_weight_kg)} kg` : ''}{p.too_heavy ? ' · TOO HEAVY' : ''}</Muted> : null}
          {p.leased_to ? <Muted>Leased to {p.leased_to}</Muted> : null}
        </Card>
      ))}
      <View style={{ height: 70 }} />
    </Screen>
  );
}

/* ---------------- Stock count, bay by bay ---------------- */
export function RackCount({ wid, picker }) {
  const q = useLoad(() => get(`${base(wid)}/count-plan`), [wid]);
  const [bay, setBay] = useState(null);
  const back = useCallback(() => { setBay(null); q.reload(); }, [q]);
  if (bay) return <CountOne wid={wid} bay={bay} onBack={back} />;
  const list = q.data || [];
  return (
    <Screen onRefresh={q.reload} refreshing={q.loading}>
      {picker}
      <H2>Which bay to count next</H2>
      <Muted style={{ marginBottom: 10 }}>Bays never counted, or counted longest ago, come first. Green = equal last time, yellow = not equal.</Muted>
      <LoadState q={q} empty={!list.length} emptyText="No bays yet." />
      <Grid>
        {list.map((b) => (
          <Tile key={b.bay} code={b.bay} state={!b.last_counted ? 'BLOCKED' : b.last_ok ? 'EMPTY' : 'NEARLY'} text={b.last_counted || 'never counted'} onPress={() => setBay(b.bay)} />
        ))}
      </Grid>
      <View style={{ height: 70 }} />
    </Screen>
  );
}

function CountOne({ wid, bay, onBack }) {
  const q = useLoad(() => get(`${base(wid)}/bay`, { code: bay }), [wid, bay]);
  const places = ((q.data && q.data.places) || []).filter((p) => p.code !== bay);
  const [what, setWhat] = useState(bay);
  return (
    <Screen>
      <Button small kind="light" title="‹ All bays" onPress={onBack} style={{ alignSelf: 'flex-start', marginBottom: 10 }} />
      {places.length ? <Choice label="What do you count?" value={what} onChange={setWhat} options={[{ value: bay, label: `Whole bay ${bay}` }, ...places.map((p) => ({ value: p.code, label: p.code }))]} /> : null}
      <CountSheet key={what} wid={wid} bay={what} title={what === bay ? `Count bay ${bay}` : `Count place ${what}`} exact={what !== bay || !places.length} />
      <View style={{ height: 70 }} />
    </Screen>
  );
}

/** Scan every sticker, then compare with the records. exact: one place, so boxes found there can be written to it. */
export function CountSheet({ wid, bay, title, exact, note, emptyOk = true, onDone }) {
  const [codes, setCodes] = useState([]);
  const [scan, setScan] = useState(false);
  const [move, setMove] = useState(false);
  const [r, setR] = useState(null);
  const add = (c) => { setR(null); setCodes((cur) => (cur.includes(c) ? cur : [...cur, c])); };

  async function finish() {
    if (!codes.length) {
      if (!emptyOk) return Alert.alert('Nothing scanned', 'Scan the boxes first.');
      if (!(await confirm('Nothing scanned', `Record that ${bay} is empty?`))) return;
    }
    try {
      setR(await post('/api/incharge/stock-count', { warehouse_id: wid, bay, codes, apply_moves: !!exact && move }));
      setCodes([]);
      if (onDone) onDone();
    } catch (e) { Alert.alert('Could not check', e.message); }
  }

  const ok = r && !r.missing.length && !r.extra.length && !r.unknown.length;
  const list = (head, rows, f) => (rows.length ? (
    <View style={{ marginTop: 8 }}>
      <P style={{ fontWeight: '800' }}>{head} ({rows.length})</P>
      {rows.slice(0, 30).map((x, i) => <Muted key={i}>• {f(x)}</Muted>)}
      {rows.length > 30 ? <Muted>and {rows.length - 30} more</Muted> : null}
    </View>
  ) : null);
  return (
    <View>
      <Card>
        <H2>{title}</H2>
        <Muted style={{ marginBottom: 10 }}>{note || 'Scan every pallet and box there. A pallet sticker counts all its boxes.'}</Muted>
        <ScanRow big scanTitle={codes.length ? '📷 Scan more' : '📷 Start scanning'} onScan={() => setScan(true)} label="Or type a sticker number" onTyped={add} />
        <Row label="Stickers scanned" value={codes.length} strong />
        {codes.length ? <Button small kind="ghost" title="Clear" onPress={() => setCodes([])} /> : null}
        {exact ? (
          <Choice label="Boxes that belong in another place" value={move} onChange={setMove} options={[{ value: false, label: 'Only tell me' }, { value: true, label: 'Write that they are here now' }]} />
        ) : null}
        <Button title="Finish the count" onPress={finish} />
      </Card>
      {r ? (
        <Card style={{ borderColor: ok ? C.green : C.red, borderWidth: 2 }}>
          <H2>{r.bay}: {n(r.found)} of {n(r.expected)} found</H2>
          <Banner kind={ok ? 'ok' : r.missing.length ? 'error' : 'warn'}>{ok ? 'Everything is there.' : r.message}</Banner>
          {list('Missing', r.missing, (x) => `${x.serial} – ${x.item_name}`)}
          {r.missing.length ? <Muted>The admin has been told. Look in the bays next to it, then count again.</Muted> : null}
          {list(r.moved ? 'Were somewhere else, now written here' : 'Belong somewhere else', r.extra, (x) => `${x.serial} – ${x.bay}`)}
          {list('Not known here', r.unknown, (x) => x)}
        </Card>
      ) : null}
      <QrScanner visible={scan} continuous count={codes.length} onScanned={add} onClose={() => setScan(false)} />
    </View>
  );
}
