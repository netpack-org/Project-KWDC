import React, { useEffect, useState } from 'react';
import { Alert, Linking, Pressable, View } from 'react-native';
import { Text } from '../../ui/text';
import { absoluteUrl, get, post } from '../../api/client';
import { cachedGet, doOrQueue, flushQueue, useQueueCount } from '../../api/offline';
import { useApp } from '../../context';
import {
  Badge, Banner, Button, C, Card, Choice, Field, H2, LoadState, Muted, P, Row, Screen, Tabs, confirm, tr, useLoad,
} from '../../ui/kit';
import { PhotoField } from '../../ui/photo';
import QrScanner from '../../ui/QrScanner';
import { Icon } from '../../ui/icons';
import { ChargeLine, TakePayment, WhoDidIt, asksWho } from '../../ui/handling';
import { SlideToConfirm, buzz } from '../../ui/fx';
import InchargeReports from './InchargeReports';
import InchargeShift, { ShiftStrip } from './InchargeShift';
import InchargeStock from './InchargeStock';
import { siteId } from './inchargeUtil';
import SosHold from './SosHold';

const CLOSED = ['COMPLETED', 'REJECTED', 'CANCELLED', 'EXPIRED'];

export default function InchargeHome() {
  const { t } = useApp();
  const sites = useLoad(() => cachedGet(() => get('/api/incharge/assigned-warehouses'), 'sites'));
  const [pick, setPick] = useState(null);
  const list = sites.data || [];
  const site = list.find((w) => siteId(w) === pick) || list[0] || null;
  const picker = list.length > 1
    ? <Choice label="Warehouse" value={siteId(site)} onChange={setPick} options={list.map((w) => ({ value: siteId(w), label: w.title }))} />
    : null;
  const common = { sites, site, picker };
  return (
    <View style={{ flex: 1 }}>
      <Tabs dark tabs={[
        { key: 'gate', label: t('gate'), render: () => <GateTab {...common} /> },
        { key: 'stock', label: t('stock'), render: () => <InchargeStock {...common} /> },
        { key: 'log', label: 'Reports', render: () => <InchargeReports {...common} /> },
        { key: 'shift', label: 'Shift', render: () => <InchargeShift {...common} /> },
        { key: 'sites', label: 'Sites', render: () => <SitesTab sites={sites} /> },
      ]} />
      <SosButton site={site} />
    </View>
  );
}

/* ---------------- 9. SOS (hold 3 seconds) ---------------- */
function SosButton({ site }) {
  return (
    <SosHold
      cannot={site ? null : 'No warehouse is chosen, so no alert was sent. Call now:'}
      sendPath="/api/incharge/sos"
      body={() => ({ warehouse_id: siteId(site) })}
      detailsPath={(id) => `/api/incharge/sos/${id}/details`}
      calls={[{ label: 'Owner', number: site && site.owner_phone }]}
    />
  );
}

/* ---------------- Gate passes (1 offline, 2 problems, 3 arrivals, 4 call, 6 pick list) ---------------- */
function useAutoSend(onSent) {
  const waiting = useQueueCount();
  useEffect(() => {
    if (!waiting) return undefined;
    const tick = async () => {
      try {
        const r = await flushQueue();
        if (r && r.sent) {
          onSent();
          if (r.failed.length) Alert.alert('Some offline actions failed', r.failed.map((f) => `${f.label}: ${f.message}`).join('\n\n'));
        }
      } catch (e) { /* server error: try again next time */ }
    };
    tick();
    const id = setInterval(tick, 30000);
    return () => clearInterval(id);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [waiting]);
  return waiting;
}

const needsMoney = (g) => !!g.handling && ['DUE', 'RETURN_DUE'].includes(g.handling.status);

function GateTab({ sites, site, picker }) {
  const { t } = useApp();
  const [hit, setHit] = useState(null); // what the last scan turned out to be (sticker / unknown truck)
  const q = useLoad(() => cachedGet(() => get('/api/incharge/gate-passes'), 'gate_passes'));
  const arrivals = useLoad(() => get('/api/incharge/arrivals-today'));
  const assist = useLoad(() => get('/api/inbound-assist/site'));
  const [scan, setScan] = useState(false);
  const [found, setFound] = useState(null);
  const [view, setView] = useState('arriving');
  const [walkIn, setWalkIn] = useState(false);
  const [problem, setProblem] = useState(null);
  const [pickFor, setPickFor] = useState(null);
  const [checkIn, setCheckIn] = useState(null); // inbound pass whose goods are being received
  const [loading, setLoading] = useState(null); // outbound pass whose goods are being loaded
  const [payFor, setPayFor] = useState(null); // gate pass id whose loading / unloading is being paid
  const reload = () => { q.reload(); arrivals.reload(); assist.reload(); };
  const waiting = useAutoSend(reload);
  const assistList = (assist.data || []).filter((r) => ['REQUESTED', 'ACCEPTED', 'PASS_ISSUED'].includes(r.status)).slice(0, 30);
  const assistOpen = assistList.filter((r) => r.status !== 'PASS_ISSUED').length;
  const list = q.data || [];
  const offlineAt = q.data && q.data._offlineAt;
  const open = list.filter((g) => !CLOSED.includes(String(g.status).toUpperCase()));
  const done = list.filter((g) => CLOSED.includes(String(g.status).toUpperCase()));
  const arr = arrivals.data || [];
  const money = list.filter((g) => needsMoney(g));
  const goodsDone = (close) => (id, due) => { close(null); setFound(null); reload(); if (due) setPayFor(id); };

  function markLocal(id, status) {
    q.setData((cur) => (cur || []).map((g) => (g.id === id ? { ...g, status, remarks: `${g.remarks || ''} (saved offline)` } : g)));
  }

  async function decide(g, status, slid = false) {
    const label = status === 'COMPLETED' ? 'approve (vehicle may pass)' : 'reject';
    // A slide is already a deliberate confirmation; a tap still asks.
    if (!slid && !(await confirm(`${g.pass_token}`, `Do you want to ${label} this gate pass?`))) return;
    const remarks = status === 'COMPLETED' ? 'Checked at gate (mobile)' : 'Rejected at gate (mobile)';
    try {
      const r = await doOrQueue(() => post(`/api/incharge/gate-passes/${g.id}/process`, { status, remarks }),
        'gate_decision', { pass_id: g.id, status, remarks }, `${g.pass_token} ${status.toLowerCase()}`);
      setFound(null);
      buzz(60);
      if (r.online) { Alert.alert('Done', r.result.message); reload(); }
      else { markLocal(g.id, status); Alert.alert('Saved on phone', 'No internet. This will be sent automatically when the signal comes back.'); }
    } catch (e) { Alert.alert('Could not update', e.message); }
  }

  async function onScanned(text) {
    setScan(false);
    setHit(null);
    // 1. Ask the server what this code is (gate pass, sticker or truck number) before changing anything.
    try {
      const r = await get('/api/app/scan-lookup', { code: text });
      buzz(25);
      if (r.kind === 'GATE_PASS') {
        setFound(list.find((x) => x.id === r.id) || { ...r, id: r.id, item_name: r.goods, expected_quantity: r.quantity });
        return;
      }
      setFound(null);
      setHit({ ...r, raw: text });
      return;
    } catch (e) {
      if (!e.network) { Alert.alert('Not found', e.message); return; }
      // 2. No internet: use the list saved on the phone, as before.
    }
    const m = text.match(/GP-2083-(\d+)/i);
    if (m) {
      const id = parseInt(m[1], 10);
      const g = list.find((x) => x.id === id);
      if (g) setFound(g);
      else Alert.alert('Not found', `${m[0]} is not a gate pass for your warehouse.${offlineAt ? ' (You are offline - the list may be old.)' : ''}`);
      return;
    }
    if (/^GP-FRT/i.test(text)) { Alert.alert('Freight driver pass', text); return; }
    try {
      const r = await doOrQueue(() => post(`/api/incharge/units/${encodeURIComponent(text)}/verify`, { status: 'VERIFIED_IN_STORAGE' }),
        'unit_scan', { code: text }, `Sticker ${text.slice(-12)}`);
      Alert.alert(r.online ? 'Stock unit checked' : 'Saved on phone', r.online ? (r.result.message || 'Verified.') : 'Will be sent when internet is back.');
    } catch (e) { Alert.alert('Unknown QR code', `${text}\n\n${e.message}`); }
  }

  const call = (n) => Linking.openURL(`tel:${n}`);

  // Inbound: letting the truck in does not check the goods in. Count or scan them next.
  async function letIn(g) {
    try {
      if (!g.arrived_at) await post(`/api/incharge/gate-passes/${g.id}/arrived`);
      buzz(60);
      setFound(null);
      setCheckIn(g);
      reload();
    } catch (e) {
      Alert.alert(e.network ? 'No internet' : 'Could not let in', e.network
        ? 'Let the truck in, then check the goods in when the signal is back.' : e.message);
    }
  }

  const renderPass = (g, big) => {
    const isOpen = !CLOSED.includes(String(g.status).toUpperCase());
    return (
      <Card key={g.id} style={big ? { borderColor: C.amber, borderWidth: 2 } : null}>
        <View style={{ flexDirection: 'row', justifyContent: 'space-between' }}>
          <P style={{ fontWeight: '900' }}>{g.pass_token}</P>
          <Badge text={g.status} />
        </View>
        <Muted>{g.warehouse_title} · {g.pass_type === 'INWARD' ? 'Goods coming in' : 'Goods going out'}{g.dispatch_order_id ? ' · KTM truck' : ''}</Muted>
        <Row label="Vehicle" value={g.vehicle_plate} strong />
        <Row label="Driver" value={g.driver_name} />
        {g.client_name ? <Row label="Client" value={g.client_name} /> : null}
        <Row label="Goods" value={`${g.item_name || g.remarks || '-'} ${g.sku_code ? `(${g.sku_code})` : ''}`} />
        <ChargeLine g={g} />
        {needsMoney(g) ? <Button kind="amber" title={g.handling.status === 'DUE' ? 'Take payment' : 'Give money back'} onPress={() => setPayFor(g.id)} /> : null}
        <Row label="Quantity" value={`${g.expected_quantity || g.linked_quantity || g.scanned_units_count || '-'} ${g.unit_type || ''}`} />
        {g.discrepancy ? (
          <Banner kind="error">
            Problem reported: {String(g.discrepancy.kind).replace(/_/g, ' ').toLowerCase()} (received {g.discrepancy.received_qty}, damaged {g.discrepancy.damaged_qty}).
            {g.discrepancy.client_note ? `\nClient: ${g.discrepancy.client_note}` : g.discrepancy.status === 'OPEN' ? '\nWaiting for the client to reply.' : ''}
          </Banner>
        ) : null}
        <View style={{ flexDirection: 'row', gap: 8, flexWrap: 'wrap', marginBottom: 6 }}>
          {(g.invoice_urls || []).map((u, i) => <Button key={u} small kind="light" title={`📄 ${g.invoice_urls.length > 1 ? `Invoice ${i + 1}` : 'Invoice'}`} onPress={() => Linking.openURL(absoluteUrl(u))} style={{ flex: 1 }} />)}
          {g.driver_phone ? <Button small kind="light" title="📞 Driver" onPress={() => call(g.driver_phone)} style={{ flex: 1 }} /> : null}
          {g.client_phone ? <Button small kind="light" title="📞 Client" onPress={() => call(g.client_phone)} style={{ flex: 1 }} /> : null}
          {g.pass_type === 'OUTWARD' && isOpen ? <Button small kind="light" title="Pick list" onPress={() => setPickFor(g)} style={{ flex: 1 }} /> : null}
        </View>
        {isOpen && (
          <>
            {g.pass_type === 'INWARD' && !g.discrepancy ? (
              <Button small kind="ghost" title="⚠ Goods short or damaged?" onPress={() => setProblem(g)} />
            ) : null}
            {g.pass_type === 'INWARD' ? (
              g.arrived_at ? (
                <>
                  <Banner kind="warn">Truck is inside. Count the goods and approve them, so the client can use them.</Banner>
                  <Button kind="amber" title="Receive goods" onPress={() => setCheckIn(g)} />
                </>
              ) : <SlideToConfirm label={t('letIn')} onConfirm={() => letIn(g)} />
            ) : needsMoney(g) ? (
              <Banner kind="warn">Loading finished. Take the payment, then the truck can leave.</Banner>
            ) : g.loaded ? (
              <>
                <Banner kind="ok">Loading finished. The guard can let it out (or you can).</Banner>
                <SlideToConfirm label={t('letOut')} onConfirm={() => decide(g, 'COMPLETED', true)} />
              </>
            ) : (
              <>
                <Banner kind="warn">Load the goods, count them, then tap Finish loading.</Banner>
                <Button kind="amber" title="Load the truck" onPress={() => setLoading(g)} />
              </>
            )}
            <Button small kind="danger" title={t('reject')} onPress={() => decide(g, 'REJECTED')} />
          </>
        )}
      </Card>
    );
  };

  const renderArrival = (a) => {
    const g = list.find((x) => x.id === a.id);
    return (
      <Card key={a.id} onPress={g ? () => setFound(g) : undefined}>
        <View style={{ flexDirection: 'row', justifyContent: 'space-between' }}>
          <P style={{ fontWeight: '900', flex: 1 }}>{a.vehicle_plate}</P>
          {a.eta_minutes != null ? <Badge text={`~${a.eta_minutes} MIN`} /> : <Badge text={a.pass_type === 'INWARD' ? 'COMING IN' : 'GOING OUT'} />}
        </View>
        <Muted>{a.pass_token} · {a.client_name || ''} · {a.quantity} pcs</Muted>
        {a.ktm_truck ? (
          <Muted>KTM truck · {String(a.truck_status || '').replace(/_/g, ' ').toLowerCase()}
            {a.distance_km != null ? ` · ${a.distance_km} km away (seen ${a.last_seen})` : ' · location not shared yet'}</Muted>
        ) : <Muted>Client's own vehicle · valid until {a.expires_at || '-'}</Muted>}
        <View style={{ flexDirection: 'row', gap: 8, marginTop: 6 }}>
          {a.driver_phone ? <Button small kind="light" title="📞 Driver" onPress={() => call(a.driver_phone)} style={{ flex: 1 }} /> : null}
          {a.client_phone ? <Button small kind="light" title="📞 Client" onPress={() => call(a.client_phone)} style={{ flex: 1 }} /> : null}
        </View>
      </Card>
    );
  };

  // Counting a truck gets the page to itself; as a card at the top it opened out of sight of someone further down.
  if (checkIn || loading) {
    const close = checkIn ? setCheckIn : setLoading;
    return (
      <Screen>
        <PassGoods dir={checkIn ? 'IN' : 'OUT'} pass={checkIn || loading} onClose={() => close(null)} onDone={goodsDone(close)} />
        <View style={{ height: 70 }} />
      </Screen>
    );
  }

  return (
    <Screen onRefresh={reload} refreshing={q.loading}>
      <ShiftStrip />
      {offlineAt ? <Banner kind="warn">No internet. Showing the list saved at {offlineAt}. You can still approve, reject and scan - it is sent later.</Banner> : null}
      {waiting ? (
        <Card style={{ borderColor: C.amber, borderWidth: 1 }}>
          <P style={{ fontWeight: '800' }}>{waiting} action(s) saved on the phone</P>
          <Muted>They are sent automatically when internet comes back.</Muted>
          <Button small kind="light" title="Send now" onPress={async () => {
            try {
              const r = await flushQueue();
              if (!r) return Alert.alert('Still offline', 'No internet yet. Try again later.');
              Alert.alert('Sent', `${r.sent} sent.${r.failed.length ? `\n\nNot accepted:\n${r.failed.map((f) => `${f.label}: ${f.message}`).join('\n')}` : ''}`);
              reload();
            } catch (e) { Alert.alert('Could not send', e.message); }
          }} />
        </Card>
      ) : null}
      <Pressable onPress={() => setScan(true)} style={({ pressed }) => [{ height: 98, borderRadius: 28, backgroundColor: C.amber, alignItems: 'center', justifyContent: 'center', marginBottom: 10 }, pressed && { opacity: 0.85 }]}>
        <View style={{ flexDirection: 'row', alignItems: 'center', gap: 10 }}>
          <Icon name="scan" size={28} width={2} color="#0f172a" />
          <Text style={{ fontSize: 23, fontWeight: '500', color: '#0f172a' }}>{t('scan')}</Text>
        </View>
        <Text style={{ fontSize: 13, color: C.navy, marginTop: 2 }}>{t('scanHint')}</Text>
      </Pressable>
      <Button kind="light" title={t('walkIn')} onPress={() => setWalkIn(true)} style={{ marginBottom: 12 }} />
      {hit ? <ScanHit hit={hit} onClose={() => setHit(null)} onWalkIn={() => { setHit(null); setWalkIn(true); }} onDone={() => { setHit(null); reload(); }} /> : null}
      {walkIn ? <WalkInPass sites={sites} onClose={() => setWalkIn(false)} onDone={() => { setWalkIn(false); reload(); }} /> : null}
      {problem ? <ProblemForm pass={problem} onClose={() => setProblem(null)} onDone={() => { setProblem(null); setFound(null); reload(); }} /> : null}
      {pickFor ? <PickList pass={pickFor} onClose={() => setPickFor(null)} onLoad={pickFor.loaded ? undefined : () => { setLoading(pickFor); setPickFor(null); }} /> : null}
      {payFor ? <TakePayment passId={payFor} onClose={() => setPayFor(null)} onDone={() => { setPayFor(null); setFound(null); reload(); }} /> : null}
      {found ? renderPass(found, true) : null}
      {money.length ? (
        <Card style={{ borderColor: C.amber, borderWidth: 2 }}>
          <P style={{ fontWeight: '900' }}>{`Loading money to settle (${money.length})`}</P>
          {money.map((g) => (
            <View key={g.id} style={{ borderTopWidth: 1, borderTopColor: C.border, paddingTop: 8, marginTop: 8 }}>
              <Muted>{`${g.pass_token} · ${g.vehicle_plate} · ${g.client_name || ''}`}</Muted>
              <ChargeLine g={g} />
              <Button small title={g.handling.status === 'DUE' ? 'Take payment' : 'Give money back'} onPress={() => setPayFor(g.id)} />
            </View>
          ))}
        </Card>
      ) : null}
      <Choice value={view} onChange={setView} options={[
        { value: 'arriving', label: `Expected (${arr.length})` },
        { value: 'waiting', label: `Waiting (${open.length})` },
        { value: 'history', label: `History (${done.length})` },
        { value: 'requests', label: `Client requests (${assistOpen})` },
      ]} />
      {view === 'requests' ? (
        <AssistRequests q={assist} list={assistList} onChanged={reload} />
      ) : view === 'arriving' ? (
        <>
          <Muted style={{ marginBottom: 8 }}>Trucks expected at your gate. KTM trucks show how far away they are.</Muted>
          <LoadState q={arrivals} empty={!arr.length} emptyText="No trucks expected right now." />
          {arr.map(renderArrival)}
        </>
      ) : (
        <>
          <LoadState q={q} empty={view === 'waiting' ? !open.length : !done.length} emptyText={view === 'waiting' ? 'No gate passes waiting.' : 'No finished gate passes yet.'} />
          {(view === 'waiting' ? open : done.slice(0, 60)).map((g) => renderPass(g))}
        </>
      )}
      <View style={{ height: 70 }} />
      <QrScanner visible={scan} onScanned={onScanned} onClose={() => setScan(false)} />
    </Screen>
  );
}

/* What a scanned code is, when it is not a gate pass: a stock sticker or a truck without a pass. */
function ScanHit({ hit, onClose, onWalkIn, onDone }) {
  const { t, push } = useApp();
  async function verify() {
    try {
      const r = await doOrQueue(() => post(`/api/incharge/units/${encodeURIComponent(hit.raw)}/verify`, { status: 'VERIFIED_IN_STORAGE' }),
        'unit_scan', { code: hit.raw }, `Sticker ${String(hit.raw).slice(-12)}`);
      buzz(60);
      Alert.alert(r.online ? 'Sticker checked' : 'Saved on phone', r.online ? (r.result.message || 'Verified.') : 'Will be sent when internet is back.');
      onDone();
    } catch (e) { Alert.alert('Could not update', e.message); }
  }
  return (
    <Card style={{ borderColor: C.amber, borderWidth: 2 }}>
      <View style={{ flexDirection: 'row', justifyContent: 'space-between', alignItems: 'center' }}>
        <Badge text={hit.kind === 'STOCK_UNIT' ? 'STOCK STICKER' : 'TRUCK'} />
        <Button small kind="ghost" title={t('scanAnother')} onPress={onClose} style={{ marginTop: 0 }} />
      </View>
      {hit.kind === 'STOCK_UNIT' ? (
        <>
          <H2 style={{ marginTop: 6 }}>{hit.item_name}</H2>
          <Row label="Owner" value={hit.client_name} />
          <Row label="Sticker" value={hit.serial} />
          <Row label="Bay" value={hit.bay} strong />
          <Row label="Status" value={String(hit.status || '').replace(/_/g, ' ').toLowerCase()} />
          {hit.is_lot ? <Row label="Lot of" value={hit.lot_quantity} /> : null}
          {hit.insurance && hit.insurance.label && hit.insurance.label !== '-' ? <Row label="Insurance" value={hit.insurance.label} /> : null}
          {hit.action ? <SlideToConfirm label={t('stickerOk')} onConfirm={verify} /> : <Banner kind="ok">Already checked. Nothing to do.</Banner>}
          <Button small kind="light" title="⚠ Report a problem" onPress={() => push('ReportProblem', { title: 'Report a problem', code: hit.code, onDone })} />
        </>
      ) : (
        <>
          <H2 style={{ marginTop: 6 }}>{hit.vehicle_plate}</H2>
          <Muted>{hit.message}</Muted>
          <Button kind="amber" title={t('walkIn')} onPress={onWalkIn} />
        </>
      )}
    </Card>
  );
}

/* Client asked the in-charge to arrange their inbound (with invoice / challan / packing list) */
function AssistRequests({ q, list, onChanged }) {
  const [issue, setIssue] = useState(null);
  const [reject, setReject] = useState(null);
  const [busy, setBusy] = useState(false);
  const call = (n) => Linking.openURL(`tel:${n}`);

  async function act(path, body, done) {
    setBusy(true);
    try {
      const d = await post(path, body || {});
      Alert.alert('Done', d.message);
      done();
      onChanged();
    } catch (e) { Alert.alert('Could not save', e.message); } finally { setBusy(false); }
  }

  return (
    <>
      <Muted style={{ marginBottom: 8 }}>Clients who asked you to arrange their goods coming in. Check the papers, call the supplier, then issue the gate pass.</Muted>
      <LoadState q={q} empty={!list.length} emptyText="No client requests right now." />
      {list.map((r) => (
        <Card key={r.id}>
          <View style={{ flexDirection: 'row', justifyContent: 'space-between' }}>
            <P style={{ fontWeight: '900', flex: 1 }}>{r.ref} · {r.client_name}</P>
            <Badge text={r.status} />
          </View>
          <Muted>{r.warehouse_title}{r.expected_date ? ` · expected ${r.expected_date}` : ''}</Muted>
          <Row label="Goods" value={r.goods_description} strong />
          <Row label="Quantity" value={`${r.quantity} ${r.unit_label || 'units'}`} />
          {r.supplier_name || r.supplier_address ? <Row label="Supplier" value={[r.supplier_name, r.supplier_address].filter(Boolean).join(', ')} /> : null}
          {r.vehicle_plate || r.driver_name ? <Row label="Truck / driver" value={`${r.vehicle_plate || '-'} · ${r.driver_name || '-'}`} /> : null}
          {r.notes ? <Muted>Client note: {r.notes}</Muted> : null}
          {r.pass_token ? <Row label="Gate pass" value={r.pass_token} strong /> : null}
          {r.documents && r.documents.length ? (
            <View style={{ flexDirection: 'row', flexWrap: 'wrap', gap: 6, marginVertical: 6 }}>
              {r.documents.map((d, i) => (
                <Button key={i} small kind="light" title={`📄 ${d.name || 'Paper'}`} onPress={() => Linking.openURL(absoluteUrl(d.url))} />
              ))}
            </View>
          ) : <Banner kind="warn">No papers attached.</Banner>}
          <View style={{ flexDirection: 'row', gap: 8, flexWrap: 'wrap', marginBottom: 6 }}>
            {r.client_phone ? <Button small kind="light" title="📞 Client" onPress={() => call(r.client_phone)} style={{ flex: 1 }} /> : null}
            {r.supplier_phone ? <Button small kind="light" title="📞 Supplier" onPress={() => call(r.supplier_phone)} style={{ flex: 1 }} /> : null}
          </View>
          {r.status !== 'PASS_ISSUED' ? (
            issue && issue.id === r.id ? (
              <View>
                <Field label="Truck number (if known)" value={issue.plate} onChangeText={(v) => setIssue({ ...issue, plate: v })} autoCapitalize="characters" />
                <Field label="Driver name" value={issue.driver} onChangeText={(v) => setIssue({ ...issue, driver: v })} autoCapitalize="words" />
                <Field label="Driver phone" value={issue.phone} onChangeText={(v) => setIssue({ ...issue, phone: v })} keyboardType="phone-pad" />
                <Field label="Units coming in" value={issue.qty} onChangeText={(v) => setIssue({ ...issue, qty: v })} keyboardType="number-pad" />
                <View style={{ flexDirection: 'row', gap: 8 }}>
                  <Button small kind="light" title="Cancel" onPress={() => setIssue(null)} style={{ flex: 1 }} />
                  <Button small kind="green" title="Issue gate pass" loading={busy} style={{ flex: 1 }} onPress={() => act(`/api/inbound-assist/${r.id}/issue-pass`, {
                    vehicle_plate: issue.plate.trim() || undefined, driver_name: issue.driver.trim() || undefined,
                    driver_phone: issue.phone.trim() || undefined, quantity: parseInt(issue.qty, 10) || undefined,
                  }, () => setIssue(null))} />
                </View>
              </View>
            ) : reject && reject.id === r.id ? (
              <View>
                <Field label="Why? (the client sees this)" value={reject.note} onChangeText={(v) => setReject({ ...reject, note: v })} multiline />
                <View style={{ flexDirection: 'row', gap: 8 }}>
                  <Button small kind="light" title="Cancel" onPress={() => setReject(null)} style={{ flex: 1 }} />
                  <Button small kind="danger" title="Return to client" loading={busy} style={{ flex: 1 }} onPress={() => {
                    if (!reject.note.trim()) return Alert.alert('Reason needed', 'Tell the client what is missing.');
                    act(`/api/inbound-assist/${r.id}/reject`, { note: reject.note.trim() }, () => setReject(null));
                  }} />
                </View>
              </View>
            ) : (
              <View style={{ flexDirection: 'row', gap: 8 }}>
                {r.status === 'REQUESTED' ? <Button small kind="light" title="Accept" onPress={() => act(`/api/inbound-assist/${r.id}/accept`, {}, () => {})} style={{ flex: 1 }} /> : null}
                <Button small kind="green" title="Issue pass" style={{ flex: 1 }} onPress={() => setIssue({ id: r.id, plate: r.vehicle_plate || '', driver: r.driver_name || '', phone: r.driver_phone || '', qty: String(r.quantity || 1) })} />
                <Button small kind="danger" title="Return" style={{ flex: 1 }} onPress={() => setReject({ id: r.id, note: '' })} />
              </View>
            )
          ) : null}
        </Card>
      ))}
    </>
  );
}

/* 2: goods short / extra / damaged when unloading */
function ProblemForm({ pass, onClose, onDone }) {
  const expected = pass.expected_quantity || pass.scanned_units_count || 0;
  const [f, setF] = useState({ received: String(expected), damaged: '0', notes: '', p1: '', p2: '', p3: '' });
  const [busy, setBusy] = useState(false);
  const set = (k) => (v) => setF((c) => ({ ...c, [k]: v }));
  async function save() {
    const received = parseInt(f.received, 10);
    const damaged = parseInt(f.damaged || '0', 10) || 0;
    if (!Number.isFinite(received)) return Alert.alert('Missing', 'Enter how many arrived.');
    const photos = [f.p1, f.p2, f.p3].filter(Boolean);
    if (damaged > 0 && !photos.length) return Alert.alert('Photo needed', 'Take at least one photo of the damaged goods.');
    setBusy(true);
    try {
      const r = await post(`/api/incharge/gate-passes/${pass.id}/discrepancy`, { received_qty: received, damaged_qty: damaged, notes: f.notes.trim() || undefined, photo_urls: photos });
      Alert.alert('Client told', `${r.message}\n\nWait for the client's reply before you approve, if you can.`);
      onDone();
    } catch (e) { Alert.alert('Could not send', e.message); } finally { setBusy(false); }
  }
  return (
    <Card style={{ borderColor: '#dc2626', borderWidth: 2 }}>
      <H2>Problem with {pass.pass_token}</H2>
      <Muted style={{ marginBottom: 10 }}>The pass says {expected}. Count what really arrived. The client gets an alert with your photos straight away.</Muted>
      <Field label="How many arrived?" value={f.received} onChangeText={set('received')} keyboardType="number-pad" />
      <Field label="How many are damaged?" value={f.damaged} onChangeText={set('damaged')} keyboardType="number-pad" />
      <Field label="What happened?" value={f.notes} onChangeText={set('notes')} multiline autoCapitalize="sentences" placeholder="e.g. 2 cartons missing, 1 wet from rain" />
      <PhotoField label="Photo 1" value={f.p1} onChange={set('p1')} category="ARRIVAL_PROBLEM" />
      {f.p1 ? <PhotoField label="Photo 2" value={f.p2} onChange={set('p2')} category="ARRIVAL_PROBLEM" /> : null}
      {f.p2 ? <PhotoField label="Photo 3" value={f.p3} onChange={set('p3')} category="ARRIVAL_PROBLEM" /> : null}
      <View style={{ flexDirection: 'row', gap: 8 }}>
        <Button kind="light" title="Cancel" onPress={onClose} style={{ flex: 1 }} />
        <Button kind="danger" title="Tell the client" onPress={save} loading={busy} style={{ flex: 1 }} />
      </View>
    </Card>
  );
}

/* Receive or load: count the goods, type the number and approve. Scanning stickers is a choice, never a must. */
function PassGoods({ dir, pass, onClose, onDone }) {
  const inward = dir === 'IN';
  const q = useLoad(() => get(`/api/incharge/gate-passes/${pass.id}/boxes`), [pass.id]);
  const hand = useLoad(() => get(`/api/handling/passes/${pass.id}`), [pass.id]);
  const [worker, setWorker] = useState(null); // what the in-charge tapped; empty = as the client chose
  const [scan, setScan] = useState(false);
  const [last, setLast] = useState(null);
  const [counts, setCounts] = useState({});
  const [reason, setReason] = useState('');
  const d = q.data || {};
  const items = d.items || [];
  const typed = (i) => { const v = counts[i.stock_item_id]; return v === undefined || v === '' ? undefined : parseInt(v, 10); };
  const have = (i) => (typed(i) !== undefined ? typed(i) || 0 : i.scanned);
  const done = items.reduce((a, i) => a + Math.min(have(i), i.quantity), 0);
  const more = items.reduce((a, i) => a + Math.max(0, have(i) - i.quantity), 0);
  const need = items.reduce((a, i) => a + i.quantity, 0);
  const stickers = items.some((i) => i.has_box_stickers || i.qr_mode === 'LOT');
  const all = () => setCounts(Object.fromEntries(items.map((i) => [i.stock_item_id, String(i.quantity)])));

  async function onScanned(code) {
    setScan(false);
    try {
      const r = await post(`/api/incharge/gate-passes/${pass.id}/scan-box`, { code });
      setLast(r);
      if (r.progress) q.setData(r.progress);
      if (r.ok && r.lot) { buzz(30); return; } // a lot: type the count below
      if (r.ok) {
        buzz(30);
        if (!(r.progress && r.progress.all_scanned)) setTimeout(() => setScan(true), 500); // keep scanning
      } else buzz(600);
    } catch (e) { Alert.alert('Could not scan', e.message); }
  }

  /** Every kind of goods needs a number (typed or scanned) before the in-charge can approve. */
  function uncounted() {
    const open = items.find((i) => typed(i) === undefined && !i.scanned);
    if (open) Alert.alert('Count first', `How many ${open.item_name}?`);
    return !!open;
  }
  async function saveCounts() {
    for (const i of items.filter((x) => typed(x) !== undefined)) {
      const r = await post(`/api/incharge/gate-passes/${pass.id}/lot-count`, { stock_item_id: i.stock_item_id, counted: typed(i) });
      if (r.progress) q.setData(r.progress);
    }
  }

  /** Who did the work, to send with Finish. false = the in-charge must choose first. */
  async function whoDidIt() {
    let h = hand.data;
    if (!h) { h = await get(`/api/handling/passes/${pass.id}`); hand.setData(h); }
    if (!asksWho(h)) return undefined;
    const by = worker || h.handling_by;
    if (!by) Alert.alert('Who did the work?', 'First choose who did the work: our workers or the client\'s own.');
    return by || false;
  }

  async function finishIn() {
    if (uncounted()) return;
    const left = need - done;
    const msg = (left > 0 ? `${done} of ${need} received. The other ${left} will be marked missing.` : `All ${need} received.`) + (more ? ` ${more} more than on the pass.` : '');
    try {
      const handling_by = await whoDidIt();
      if (handling_by === false || !(await confirm('Approve these goods?', msg))) return;
      await saveCounts();
      const r = await post(`/api/incharge/gate-passes/${pass.id}/process`, {
        status: 'COMPLETED', remarks: 'Goods received (mobile)', handling_by,
      });
      buzz(60);
      if (!r.handling_due_npr) Alert.alert('Received', r.message);
      onDone(pass.id, r.handling_due_npr);
    } catch (e) { Alert.alert('Could not finish', e.message); }
  }

  async function finishOut() {
    if (uncounted()) return;
    const left = need - done;
    if (left > 0 && reason.trim().length < 3) return Alert.alert('Not all loaded', `${left} still to load. Load them, or write why the truck leaves with fewer.`);
    try {
      const handling_by = await whoDidIt();
      if (handling_by === false) return;
      await saveCounts();
      const r = await post(`/api/incharge/gate-passes/${pass.id}/finish-loading`, { short_reason: left > 0 ? reason.trim() : undefined, handling_by });
      buzz(60);
      if (!r.handling_due_npr) Alert.alert('Loading finished', r.message);
      onDone(pass.id, r.handling_due_npr);
    } catch (e) { Alert.alert('Could not finish', e.message); }
  }

  const bad = last && !last.ok;
  return (
    <Card style={{ borderColor: bad ? '#dc2626' : C.amber, borderWidth: 2 }}>
      <H2>{inward ? 'Receive goods' : 'Load the truck'} · {pass.pass_token}</H2>
      <Muted>{pass.vehicle_plate} · {pass.client_name || ''}</Muted>
      <LoadState q={q} />
      {need ? (
        <View style={{ marginVertical: 8 }}>
          <Text style={{ fontSize: 30, fontWeight: '900', color: done >= need ? '#16a34a' : C.amber }}>{done} / {need}</Text>
          <Muted>{inward ? 'received' : 'loaded on the truck'}</Muted>
        </View>
      ) : null}
      {bad && !inward ? (
        <View style={{ backgroundColor: '#dc2626', borderRadius: 14, padding: 14, marginVertical: 6 }}>
          <Text style={{ color: '#fff', fontSize: 20, fontWeight: '900', textAlign: 'center' }}>✋ Take this box off</Text>
          <Text style={{ color: '#fff', textAlign: 'center', marginTop: 4 }}>{last.message}</Text>
        </View>
      ) : last ? (
        <Banner kind={last.ok ? 'ok' : 'error'}>{last.ok ? `✓ ${last.message || last.code}` : `✗ ${last.message}`}</Banner>
      ) : null}
      {items.length ? (
        <>
          <Muted style={{ marginBottom: 10 }}>{inward ? 'Count the goods and write the number. You do not have to scan.' : 'Count what is on the truck and write the number. You do not have to scan.'}</Muted>
          <Button kind="amber" title={inward ? `All ${need} are here` : `All ${need} are on the truck`} onPress={all} style={{ marginBottom: 6 }} />
        </>
      ) : null}
      {items.map((i) => (
        <View key={i.stock_item_id} style={{ flexDirection: 'row', alignItems: 'center', gap: 12, borderBottomWidth: 1, borderBottomColor: C.border, paddingTop: 10 }}>
          <View style={{ flex: 1, paddingBottom: 10 }}>
            <P style={{ fontWeight: '800' }}>{i.item_name}</P>
            <Muted>{`${i.quantity} on the pass`}</Muted>
          </View>
          <Field style={{ width: 120 }} accessibilityLabel={i.item_name} placeholder="How many?" keyboardType="number-pad"
            value={counts[i.stock_item_id] !== undefined ? counts[i.stock_item_id] : i.scanned ? String(i.scanned) : ''}
            onChangeText={(v) => setCounts((c) => ({ ...c, [i.stock_item_id]: v.replace(/[^0-9]/g, '') }))} />
        </View>
      ))}
      {stickers ? <Button small kind="ghost" title="Scan stickers instead (not needed)" onPress={() => { setCounts({}); setScan(true); }} /> : null}
      {!inward && need > done ? (
        <Field label="Truck leaves with fewer? Write why" value={reason} onChangeText={setReason} multiline placeholder="e.g. client asked to send the rest tomorrow" />
      ) : null}
      <WhoDidIt h={hand.data} inward={inward} value={worker || (hand.data && hand.data.handling_by)} onChange={setWorker} />
      <View style={{ flexDirection: 'row', gap: 8, marginTop: 8 }}>
        <Button kind="light" title="Later" onPress={onClose} style={{ flex: 1 }} />
        <Button kind="green" title={inward ? 'Approve' : 'Finish loading'} onPress={inward ? finishIn : finishOut} style={{ flex: 1 }} />
      </View>
      <QrScanner visible={scan} onScanned={onScanned} onClose={() => setScan(false)} />
    </Card>
  );
}

/* 6: what to take from where for an outgoing pass, in walking order, oldest goods first */
function PickList({ pass, onClose, onLoad }) {
  const q = useLoad(() => get(`/api/incharge/gate-passes/${pass.id}/pick-list`), [pass.id]);
  const d = q.data || {};
  const steps = d.steps || [];
  return (
    <Card style={{ borderColor: C.amber, borderWidth: 2 }}>
      <H2>Pick list · {pass.pass_token}</H2>
      <LoadState q={q} />
      {d.note ? <Banner kind="warn">{d.note}</Banner> : null}
      {d.total_units ? <Row label="Still to load" value={d.total_left ? `${d.total_left} of ${d.total_units}` : 'All loaded'} strong /> : null}
      {steps.length ? <Muted>Walk in this order. The oldest goods go out first.</Muted> : null}
      {steps.map((x, i) => (
        <View key={`${x.place}-${x.stock_item_id}-${i}`} style={{ flexDirection: 'row', gap: 10, borderBottomWidth: 1, borderBottomColor: C.border, paddingVertical: 10 }}>
          <View style={{ width: 28, height: 28, borderRadius: 14, backgroundColor: C.primary, alignItems: 'center', justifyContent: 'center' }}>
            <Text style={{ color: C.primaryFg, fontWeight: '900' }}>{i + 1}</Text>
          </View>
          <View style={{ flex: 1 }}>
            <P style={{ fontWeight: '900', fontSize: 16 }}>{x.place}</P>
            <P>Take {x.quantity} × {x.item_name}</P>
            <Muted>{x.pallets.length ? `Whole pallet ${x.pallets.join(', ')}` : x.stickers.length
              ? `Stickers: ${x.stickers.slice(0, 12).join(', ')}${x.stickers.length > 12 ? ` and ${x.stickers.length - 12} more` : ''}` : 'No sticker on each box'}</Muted>
          </View>
        </View>
      ))}
      {d.total_left && onLoad ? <Button kind="amber" title="Load the truck" onPress={onLoad} style={{ marginTop: 12 }} /> : null}
      <Button kind="light" title="Close" onPress={onClose} />
    </Card>
  );
}

/* I1: gate pass made by the in-charge for a vehicle that arrives without one. Works offline too. */
function WalkInPass({ sites, onClose, onDone }) {
  const whs = sites.data || [];
  const [whId, setWhId] = useState(whs[0] ? siteId(whs[0]) : null);
  const wh = whs.find((w) => siteId(w) === whId) || {};
  const tenants = wh.tenants || [];
  const [f, setF] = useState({ client_id: tenants[0] ? tenants[0].client_id : null, dir: 'INWARD', plate: '', driver: '', phone: '', count: '1', goods: '' });
  const [busy, setBusy] = useState(false);
  const set = (k) => (v) => setF((c) => ({ ...c, [k]: v }));
  async function save() {
    if (!whId || !f.client_id) return Alert.alert('Choose', 'Pick the warehouse and the client.');
    if (!f.plate.trim() || !f.driver.trim()) return Alert.alert('Missing', 'Enter the vehicle number and driver name.');
    setBusy(true);
    const body = {
      warehouse_id: whId, client_id: f.client_id, movement_type: f.dir, vehicle_plate: f.plate.trim().toUpperCase(),
      driver_name: f.driver.trim(), driver_phone: f.phone.trim() || undefined, pallet_count: parseInt(f.count, 10) || 1,
      cargo_manifest: f.goods.trim() || undefined,
    };
    try {
      const r = await doOrQueue(() => post('/api/incharge/gate-pass', body), 'walk_in', body, `Walk-in ${body.vehicle_plate}`);
      if (r.online) Alert.alert('Gate pass stamped', [r.result.message, r.result.insurance_warning].filter(Boolean).join('\n\n'));
      else Alert.alert('Saved on phone', 'No internet. The pass will be created when the signal comes back.');
      onDone();
    } catch (e) { Alert.alert('Could not create', e.message); } finally { setBusy(false); }
  }
  return (
    <Card style={{ borderColor: C.amber, borderWidth: 2 }}>
      <H2>Walk-in vehicle</H2>
      {whs.length > 1 ? <Choice label="Warehouse" value={whId} onChange={(v) => { setWhId(v); set('client_id')(null); }} options={whs.map((w) => ({ value: siteId(w), label: w.title }))} /> : null}
      {tenants.length ? (
        <Choice label="Whose goods?" value={f.client_id} onChange={set('client_id')} options={tenants.map((tn) => ({ value: tn.client_id, label: tn.name }))} />
      ) : <Banner kind="warn">No client is renting space here yet.</Banner>}
      <Choice label="Direction" value={f.dir} onChange={set('dir')} options={[{ value: 'INWARD', label: 'Goods coming in' }, { value: 'OUTWARD', label: 'Goods going out' }]} />
      <Field label="Vehicle number" value={f.plate} onChangeText={set('plate')} autoCapitalize="characters" />
      <Field label="Driver name" value={f.driver} onChangeText={set('driver')} autoCapitalize="words" />
      <Field label="Driver mobile (optional)" value={f.phone} onChangeText={set('phone')} keyboardType="phone-pad" />
      <Field label="Pallets / packages" value={f.count} onChangeText={set('count')} keyboardType="number-pad" />
      <Field label="Goods (short)" value={f.goods} onChangeText={set('goods')} autoCapitalize="sentences" />
      <View style={{ flexDirection: 'row', gap: 8 }}>
        <Button kind="light" title="Cancel" onPress={onClose} style={{ flex: 1 }} />
        <Button title="Stamp pass" onPress={save} loading={busy} style={{ flex: 1 }} disabled={!tenants.length} />
      </View>
    </Card>
  );
}

/* ---------------- My warehouses ---------------- */
function SitesTab({ sites }) {
  const { push, t } = useApp();
  const list = sites.data || [];
  const [photoFor, setPhotoFor] = useState(null);
  return (
    <Screen onRefresh={sites.reload} refreshing={sites.loading}>
      <LoadState q={sites} empty={!list.length} emptyText="You are not assigned to a warehouse yet." />
      {list.map((w) => (
        <Card key={siteId(w)}>
          <View style={{ flexDirection: 'row', justifyContent: 'space-between' }}>
            <P style={{ fontWeight: '800', flex: 1 }}>{w.title}</P>
            <Badge text={w.is_on_maintenance_hold ? 'ON_HOLD' : w.physical_audit_status || 'ACTIVE'} />
          </View>
          <Muted>{[w.municipality, w.district].filter(Boolean).join(', ')}</Muted>
          <Row label="Free space" value={`${Number(w.available_sqft || 0).toLocaleString('en-IN')} / ${Number(w.total_sqft || 0).toLocaleString('en-IN')} sq.ft`} />
          {w.has_cold_storage ? <Row label="Cold storage" value={`${w.temp_min_c != null ? w.temp_min_c : 2} – ${w.temp_max_c != null ? w.temp_max_c : 8} °C`} /> : null}
          <P style={{ fontWeight: '600', marginTop: 10 }}>Warehouse owner</P>
          <Row label="Name" value={w.owner_company || w.owner_name} />
          {w.owner_company && w.owner_name && w.owner_name !== w.owner_company ? <Row label="Person" value={w.owner_name} /> : null}
          <Row label="Mobile" value={w.owner_phone} />
          {w.owner_email ? <Row label="Email" value={w.owner_email} /> : null}
          <P style={{ fontWeight: '600', marginTop: 10 }}>Clients here</P>
          {(w.tenants || []).length ? null : <Muted>No client leases here now.</Muted>}
          {(w.tenants || []).map((c) => (
            <View key={c.client_id} style={{ borderTopWidth: 1, borderTopColor: C.border, paddingVertical: 8 }}>
              <P style={{ fontWeight: '800' }}>{c.name}</P>
              {c.contact_person && c.contact_person !== c.name ? <Muted>{c.contact_person}</Muted> : null}
              {(c.leases || []).map((l) => <Muted key={l.booking_id}>{[l.space, l.goods, l.until ? `until ${l.until}` : ''].filter(Boolean).join(' · ')}</Muted>)}
              {c.email ? <Muted>{c.email}</Muted> : null}
              {c.phone ? <Button small kind="light" title={`📞 Call ${c.phone}`} onPress={() => Linking.openURL(`tel:${c.phone}`)} /> : null}
            </View>
          ))}
          <View style={{ flexDirection: 'row', gap: 8 }}>
            <Button small kind="light" title="Add inspection photo" onPress={() => setPhotoFor(w)} style={{ flex: 1 }} />
            {w.owner_phone ? <Button small kind="light" title="📞 Owner" onPress={() => Linking.openURL(`tel:${w.owner_phone}`)} style={{ flex: 1 }} /> : null}
          </View>
        </Card>
      ))}
      {photoFor && (
        <Card style={{ borderColor: C.amber, borderWidth: 2 }}>
          <H2>Photo for {photoFor.title}</H2>
          <PhotoField value="" onChange={async (url) => {
            if (!url) return;
            try {
              const r = await post(`/api/incharge/warehouses/${siteId(photoFor)}/media-details`, { photo_urls: [url], caption: 'Inspection photo (mobile)' });
              Alert.alert('Saved', r.message || 'Photo added.');
              setPhotoFor(null);
              sites.reload();
            } catch (e) { Alert.alert('Could not save', e.message); }
          }} category="WAREHOUSE_PHOTO" />
          <Button small kind="light" title="Cancel" onPress={() => setPhotoFor(null)} />
        </Card>
      )}
      <View style={{ height: 70 }} />
    </Screen>
  );
}
