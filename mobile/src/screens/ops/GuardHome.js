// Security guard home (KTM-WDC Ops app): scan at the gate, let goods in / out, hold-to-send SOS.
import React, { useEffect, useState } from 'react';
import { Alert, Linking, Pressable, View } from 'react-native';
import { Text } from '../../ui/text';
import { get, post } from '../../api/client';
import { useApp } from '../../context';
import { Badge, Banner, Button, C, Card, Field, FormModal, H2, LoadState, Muted, P, Row, Screen, Section, Tabs, money, useLoad } from '../../ui/kit';
import QrScanner from '../../ui/QrScanner';
import { Icon } from '../../ui/icons';
import { SlideToConfirm, Stat, buzz } from '../../ui/fx';
import SosHold from './SosHold';

export default function GuardHome() {
  const { t } = useApp();
  const me = useLoad(() => get('/api/guard/me'));
  const g = me.data;
  const sos = (
    <SosHold
      disabled={!g || !g.warehouse}
      sendPath="/api/guard/sos"
      detailsPath={(id) => `/api/guard/sos/${id}/details`}
      calls={helpCalls(g)}
    />
  );
  return (
    <View style={{ flex: 1 }}>
      <Tabs dark tabs={[
        { key: 'gate', label: t('gate'), render: () => <GateTab me={me} /> },
        { key: 'history', label: t('history'), render: () => <HistoryTab /> },
        { key: 'help', label: t('help'), render: () => <HelpTab me={me} /> },
      ]} />
      {sos}
    </View>
  );
}

function helpCalls(g) {
  if (!g) return [];
  return [
    ...(g.incharges || []).map((i) => ({ label: `In-charge ${i.name}`, number: i.phone })),
    { label: 'Warehouse owner', number: g.owner_phone },
    { label: g.agency_name, number: g.agency_phone },
  ];
}

/* ---------------- Gate ---------------- */
function GateTab({ me }) {
  const { t } = useApp();
  const q = useLoad(() => get('/api/guard/gate'));
  const [scan, setScan] = useState(false);
  const [code, setCode] = useState('');
  const [hit, setHit] = useState(null);
  const [looking, setLooking] = useState(false);
  const [refuse, setRefuse] = useState(null);
  const d = q.data || {};
  const g = me.data;

  useEffect(() => { const id = setInterval(() => q.reload(), 30000); return () => clearInterval(id); }, []); // eslint-disable-line react-hooks/exhaustive-deps
  const reload = () => { q.reload(); me.reload(); };

  async function lookup(text) {
    setScan(false);
    const c = String(text || '').trim();
    if (!c) return;
    setLooking(true);
    try {
      const r = await get(`/api/guard/scan?code=${encodeURIComponent(c)}`);
      buzz(40);
      setHit(r);
      setCode('');
    } catch (e) {
      buzz(300);
      Alert.alert('Not found', e.message);
    } finally { setLooking(false); }
  }

  // Guards don't count boxes: the in-charge loads the truck and taps Finish loading; then the guard lets it out.
  async function decide(p, decision, note) {
    try {
      const r = await post(`/api/guard/passes/${p.id}/decide`, { decision, note: note || undefined });
      buzz(80);
      Alert.alert('Done', r.message);
      setHit(null);
      reload();
    } catch (e) { buzz(300); Alert.alert('Not yet', e.message); }
  }

  async function stickerOk(h) {
    try {
      const r = await post('/api/guard/sticker-check', { code: h.code });
      buzz(60);
      Alert.alert('Saved', r.message);
      setHit(null);
      reload();
    } catch (e) { Alert.alert('Could not save', e.message); }
  }

  if (g && !g.warehouse) {
    return <Screen><Banner kind="warn">You are not posted at a warehouse yet. Ask your supervisor.</Banner></Screen>;
  }
  const today = (g && g.today) || {};
  return (
    <Screen onRefresh={reload} refreshing={q.loading}>
      {g ? (
        <Card>
          <H2>{g.warehouse.title}</H2>
          <Muted>{g.shift_type} shift · {g.agency_name}</Muted>
          <View style={{ flexDirection: 'row', gap: 8, marginTop: 10 }}>
            <Stat value={`${today.let_in || 0}`} label="let in" />
            <Stat value={`${today.let_out || 0}`} label="let out" />
            <Stat value={`${today.refused || 0}`} label="refused" />
            <Stat value={`${today.stickers || 0}`} label="stickers" />
          </View>
        </Card>
      ) : null}

      <Pressable onPress={() => setScan(true)} style={({ pressed }) => [{ height: 98, borderRadius: 28, backgroundColor: C.amber, alignItems: 'center', justifyContent: 'center', marginBottom: 10 }, pressed && { opacity: 0.85 }]}>
        <View style={{ flexDirection: 'row', alignItems: 'center', gap: 10 }}>
          <Icon name="scan" size={28} width={2} color="#0f172a" />
          <Text style={{ fontSize: 23, fontWeight: '500', color: '#0f172a' }}>{t('scan')}</Text>
        </View>
        <Text style={{ fontSize: 12, color: '#0f172a', marginTop: 2 }}>{t('scanHint')}</Text>
      </Pressable>
      <View style={{ flexDirection: 'row', gap: 8, alignItems: 'flex-start' }}>
        <View style={{ flex: 1 }}>
          <Field value={code} onChangeText={setCode} placeholder="Or type truck number / pass number" autoCapitalize="characters" />
        </View>
        <Button small title="Check" loading={looking} onPress={() => lookup(code)} style={{ marginTop: 2 }} />
      </View>

      {hit ? <ScanResult hit={hit} onClose={() => setHit(null)} onDecide={decide} onRefuse={setRefuse} onSticker={stickerOk} calls={helpCalls(g)} /> : null}

      <LoadState q={q} />
      {(d.hold || []).length ? (
        <Card style={{ borderColor: C.red, borderWidth: 2 }}>
          <P style={{ fontWeight: '900', color: C.red }}>✋ Do not let these trucks leave</P>
          <Muted>The unloading is not paid yet. Send the driver to the in-charge.</Muted>
          {d.hold.map((h) => <Row key={h.pass_token} label={h.vehicle_plate || h.pass_token} value={money(h.amount_npr)} strong />)}
        </Card>
      ) : null}
      <Section title={`Coming in (${(d.coming_in || []).length})`}>
        {(d.coming_in || []).length ? d.coming_in.map((p) => <PassCard key={p.id} p={p} onDecide={decide} onRefuse={setRefuse} />)
          : <Muted>No trucks expected right now.</Muted>}
      </Section>
      <Section title={`Going out (${(d.going_out || []).length})`}>
        {(d.going_out || []).length ? d.going_out.map((p) => <PassCard key={p.id} p={p} onDecide={decide} onRefuse={setRefuse} />)
          : <Muted>Nothing waiting to go out.</Muted>}
      </Section>
      <Section title="Done today">
        {(d.done_today || []).length ? d.done_today.map((r) => <LogRow key={r.id} r={r} />) : <Muted>Nothing yet today.</Muted>}
      </Section>
      <View style={{ height: 80 }} />

      <QrScanner visible={scan} onScanned={lookup} onClose={() => setScan(false)} />
      <FormModal
        visible={!!refuse}
        title={`Refuse ${refuse ? refuse.pass_token : ''}`}
        note="The client and the in-charge will see your reason."
        fields={[{ key: 'note', label: 'Why are you refusing?', placeholder: 'e.g. truck number does not match', multiline: true }]}
        submitLabel="Refuse"
        onClose={() => setRefuse(null)}
        onSubmit={async (v) => {
          if (!v.note || v.note.trim().length < 3) throw new Error('Write the reason.');
          const p = refuse;
          setRefuse(null);
          await decide(p, 'REFUSE', v.note.trim());
        }}
      />
    </Screen>
  );
}

function Direction({ dir }) {
  const inward = dir === 'IN';
  return (
    <Text style={{ fontWeight: '900', fontSize: 12, color: '#fff', backgroundColor: inward ? '#16a34a' : '#2563eb', paddingHorizontal: 8, paddingVertical: 3, borderRadius: 8, overflow: 'hidden' }}>
      {inward ? '⬇ COMING IN' : '⬆ GOING OUT'}
    </Text>
  );
}

function PassCard({ p, onDecide, onRefuse }) {
  const { t } = useApp();
  return (
    <Card>
      <View style={{ flexDirection: 'row', justifyContent: 'space-between', alignItems: 'center', marginBottom: 6 }}>
        <P style={{ fontWeight: '900' }}>{p.vehicle_plate || p.pass_token}</P>
        <Direction dir={p.direction} />
      </View>
      <Row label="Pass" value={p.pass_token} />
      <Row label="Client" value={p.client_name} />
      <Row label="Goods" value={`${p.goods || '-'}${p.quantity ? ` · ${p.quantity} ${String(p.unit_type || '').toLowerCase()}` : ''}`} />
      <Row label="Driver" value={`${p.driver_name || '-'} ${p.driver_phone || ''}`} />
      {p.direction === 'OUT' && !p.loaded && p.status === 'PENDING' ? (
        <View style={{ backgroundColor: C.amberBg, borderRadius: 12, padding: 12, marginVertical: 6 }}>
          <Text style={{ color: C.amberDark, fontWeight: '900', fontSize: 15 }}>{p.unpaid ? '✋ Not paid - do not let out' : '⏳ Still loading - do not let out yet'}</Text>
          <Text style={{ color: C.amberDark, marginTop: 2 }}>{p.wait_reason || 'The in-charge has not finished loading.'}</Text>
        </View>
      ) : null}
      {p.direction === 'OUT' && p.loaded && p.action ? (
        <Text style={{ color: '#16a34a', fontWeight: '900', marginVertical: 4 }}>✓ Loading finished by the in-charge</Text>
      ) : null}
      {p.action ? (
        <>
          <SlideToConfirm label={p.direction === 'IN' ? t('letIn') : t('letOut')} onConfirm={() => onDecide(p, 'ALLOW')} />
          <View style={{ flexDirection: 'row', gap: 8 }}>
            <Button small kind="light" title={t('reject')} onPress={() => onRefuse(p)} style={{ flex: 1 }} />
            {p.driver_phone ? <Button small kind="light" title="📞 Driver" onPress={() => Linking.openURL(`tel:${p.driver_phone}`)} style={{ flex: 1 }} /> : null}
          </View>
        </>
      ) : <Badge text={p.status} />}
    </Card>
  );
}

function ScanResult({ hit, onClose, onDecide, onRefuse, onSticker, calls }) {
  const { t } = useApp();
  if (hit.kind === 'GATE_PASS') {
    return (
      <View style={{ borderWidth: 2, borderColor: C.amber, borderRadius: 18, marginBottom: 12 }}>
        <PassCard p={hit} onDecide={onDecide} onRefuse={onRefuse} />
        <Button small kind="ghost" title={t('scanAnother')} onPress={onClose} />
      </View>
    );
  }
  if (hit.kind === 'STOCK_UNIT') {
    return (
      <Card style={{ borderWidth: 2, borderColor: hit.warning ? '#dc2626' : '#16a34a' }}>
        <View style={{ flexDirection: 'row', justifyContent: 'space-between', alignItems: 'center' }}>
          <H2>Stock sticker</H2>
          <Badge text="STOCK STICKER" />
        </View>
        <Row label="Goods" value={hit.item_name} />
        <Row label="Client" value={hit.client_name} />
        <Row label="Bay" value={hit.bay} />
        <Row label="Going-out pass" value={hit.outward_pass || '-'} />
        {hit.insurance && hit.insurance.label && hit.insurance.label !== '-' ? <Row label="Insurance" value={hit.insurance.label} /> : null}
        {hit.warning ? <Banner kind="error">{hit.warning}</Banner> : <Banner kind="ok">This box has a going-out pass.</Banner>}
        <SlideToConfirm label={t('stickerOk')} onConfirm={() => onSticker(hit)} />
        <Button small kind="ghost" title={t('scanAnother')} onPress={onClose} />
      </Card>
    );
  }
  return (
    <Card style={{ borderWidth: 2, borderColor: '#dc2626' }}>
      <H2>{hit.vehicle_plate}</H2>
      <Banner kind="error">{hit.message}</Banner>
      {calls.filter((c) => c.number).slice(0, 2).map((c) => (
        <Button key={c.number} small kind="light" title={`📞 ${c.label}`} onPress={() => Linking.openURL(`tel:${c.number}`)} />
      ))}
      <Button small kind="ghost" title={t('scanAnother')} onPress={onClose} />
    </Card>
  );
}

const ACTION_TEXT = {
  LET_IN: '⬇ Let in', LET_OUT: '⬆ Let out', REFUSED: '✋ Refused', STICKER_OK: '✓ Sticker checked',
  STICKER_WRONG_SITE: '⚠ Sticker from another warehouse', NO_PASS: '⚠ Truck without pass', SOS: '🚨 SOS',
  BOX_OK: '✓ Box loaded', BOX_STOPPED: '✋ Wrong box stopped',
};

function LogRow({ r }) {
  return (
    <View style={{ flexDirection: 'row', justifyContent: 'space-between', paddingVertical: 8, borderBottomWidth: 1, borderBottomColor: C.border }}>
      <View style={{ flex: 1 }}>
        <P style={{ fontWeight: '700' }}>{ACTION_TEXT[r.action] || r.action}</P>
        <Muted numberOfLines={2}>{[r.pass_token, r.vehicle_plate, r.note].filter(Boolean).join(' · ')}</Muted>
      </View>
      <Muted>{r.time}</Muted>
    </View>
  );
}

/* ---------------- History ---------------- */
function HistoryTab() {
  const q = useLoad(() => get('/api/guard/log'));
  const items = (q.data && q.data.items) || [];
  const byDay = {};
  items.forEach((r) => { (byDay[r.date] = byDay[r.date] || []).push(r); });
  return (
    <Screen onRefresh={q.reload} refreshing={q.loading}>
      <LoadState q={q} empty={!items.length} emptyText="Nothing in the last 7 days." />
      {Object.keys(byDay).map((day) => (
        <Section key={day} title={day}>
          <Card>{byDay[day].map((r) => <LogRow key={r.id} r={r} />)}</Card>
        </Section>
      ))}
      <View style={{ height: 80 }} />
    </Screen>
  );
}

/* ---------------- Help ---------------- */
function HelpTab({ me }) {
  const g = me.data;
  return (
    <Screen onRefresh={me.reload} refreshing={me.loading}>
      <Card style={{ alignItems: 'center' }}>
        <H2 style={{ color: '#dc2626' }}>Emergency (SOS)</H2>
        <Muted style={{ textAlign: 'center', marginBottom: 14 }}>
          Press and HOLD the red SOS button (bottom right, on every screen) for 3 seconds. A short tap does nothing.
          The in-charge, warehouse owner and KTM-WDC admin then get an alert with your location.
        </Muted>
      </Card>
      <Section title="Call for help:">
        {[{ label: 'Police', number: '100' }, { label: 'Fire brigade', number: '101' }, { label: 'Ambulance', number: '102' }, ...helpCalls(g)]
          .filter((c) => c.number)
          .map((c) => <Button key={`${c.label}${c.number}`} kind="light" title={`📞 ${c.label} (${c.number})`} onPress={() => Linking.openURL(`tel:${c.number}`)} style={{ marginBottom: 8 }} />)}
      </Section>
      {g && g.warehouse && g.warehouse.address ? <Muted>Warehouse address: {g.warehouse.address}</Muted> : null}
      <View style={{ height: 80 }} />
    </Screen>
  );
}
