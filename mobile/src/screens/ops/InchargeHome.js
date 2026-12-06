import React, { useState } from 'react';
import { Alert, View } from 'react-native';
import { get, post } from '../../api/client';
import { useApp } from '../../context';
import {
  Badge, Banner, Button, Card, Choice, Field, FormModal, H2, LoadState, Muted, P, Row, Screen, Tabs, confirm, shortDate, useLoad,
} from '../../ui/kit';
import { PhotoField } from '../../ui/photo';
import QrScanner from '../../ui/QrScanner';

const CLOSED = ['COMPLETED', 'REJECTED', 'CANCELLED', 'EXPIRED'];

export default function InchargeHome() {
  const { t } = useApp();
  const sites = useLoad(() => get('/api/incharge/assigned-warehouses'));
  return (
    <Tabs dark tabs={[
      { key: 'gate', label: t('gate'), render: () => <GateTab sites={sites} /> },
      { key: 'stock', label: t('stock'), render: () => <StockTab /> },
      { key: 'log', label: t('log'), render: () => <LogTab sites={sites} /> },
      { key: 'sites', label: 'Sites', render: () => <SitesTab sites={sites} /> },
    ]} />
  );
}

/* ---------------- Gate passes ---------------- */
function GateTab({ sites }) {
  const q = useLoad(() => get('/api/incharge/gate-passes'));
  const [scan, setScan] = useState(false);
  const [found, setFound] = useState(null);
  const [view, setView] = useState('waiting');
  const [walkIn, setWalkIn] = useState(false);
  const list = q.data || [];
  const open = list.filter((g) => !CLOSED.includes(String(g.status).toUpperCase()));
  const done = list.filter((g) => CLOSED.includes(String(g.status).toUpperCase()));

  async function decide(g, status) {
    const label = status === 'COMPLETED' ? 'approve (vehicle may pass)' : 'reject';
    if (!(await confirm(`${g.pass_token}`, `Do you want to ${label} this gate pass?`))) return;
    try {
      const r = await post(`/api/incharge/gate-passes/${g.id}/process`, { status, remarks: status === 'COMPLETED' ? 'Checked at gate (mobile)' : 'Rejected at gate (mobile)' });
      Alert.alert('Done', r.message);
      setFound(null);
      q.reload();
    } catch (e) { Alert.alert('Could not update', e.message); }
  }

  async function onScanned(text) {
    setScan(false);
    const m = text.match(/GP-2083-(\d+)/i);
    if (m) {
      const id = parseInt(m[1], 10);
      const all = q.data || (await get('/api/incharge/gate-passes'));
      const g = all.find((x) => x.id === id);
      if (g) setFound(g);
      else Alert.alert('Not found', `${m[0]} is not a gate pass for your warehouse.`);
      return;
    }
    if (/^GP-FRT/i.test(text)) {
      Alert.alert('Freight driver pass', text);
      return;
    }
    // Otherwise it is a stock sticker
    try {
      const r = await post(`/api/incharge/units/${encodeURIComponent(text)}/verify`, { status: 'VERIFIED_IN_STORAGE' });
      Alert.alert('Stock unit checked', r.message || 'Verified.');
    } catch (e) {
      Alert.alert('Unknown QR code', `${text}\n\n${e.message}`);
    }
  }

  const renderPass = (g, big) => (
    <Card key={g.id} style={big ? { borderColor: '#f59e0b', borderWidth: 2 } : null}>
      <View style={{ flexDirection: 'row', justifyContent: 'space-between' }}>
        <P style={{ fontWeight: '900' }}>{g.pass_token}</P>
        <Badge text={g.status} />
      </View>
      <Muted>{g.warehouse_title} · {String(g.pass_type || '').replace(/_/g, ' ')}</Muted>
      <Row label="Vehicle" value={g.vehicle_plate} strong />
      <Row label="Driver" value={g.driver_name} />
      <Row label="Goods" value={`${g.item_name || '-'} ${g.sku_code ? `(${g.sku_code})` : ''}`} />
      <Row label="Quantity" value={`${g.linked_quantity || g.scanned_units_count || '-'} ${g.unit_type || ''}`} />
      {g.remarks ? <Muted>{g.remarks}</Muted> : null}
      {!CLOSED.includes(String(g.status).toUpperCase()) && (
        <View style={{ flexDirection: 'row', gap: 8 }}>
          <Button small kind="green" title="Approve" onPress={() => decide(g, 'COMPLETED')} style={{ flex: 1 }} />
          <Button small kind="danger" title="Reject" onPress={() => decide(g, 'REJECTED')} style={{ flex: 1 }} />
        </View>
      )}
    </Card>
  );

  return (
    <Screen onRefresh={q.reload} refreshing={q.loading}>
      <View style={{ flexDirection: 'row', gap: 8, marginBottom: 12 }}>
        <Button kind="amber" title="Scan QR code" onPress={() => setScan(true)} style={{ flex: 1 }} />
        <Button kind="light" title="+ Walk-in vehicle" onPress={() => setWalkIn(true)} style={{ flex: 1 }} />
      </View>
      {walkIn ? <WalkInPass sites={sites} onClose={() => setWalkIn(false)} onDone={() => { setWalkIn(false); q.reload(); }} /> : null}
      {found ? renderPass(found, true) : null}
      <Choice value={view} onChange={setView} options={[{ value: 'waiting', label: `Waiting (${open.length})` }, { value: 'history', label: `History (${done.length})` }]} />
      <LoadState q={q} empty={view === 'waiting' ? !open.length : !done.length} emptyText={view === 'waiting' ? 'No gate passes waiting.' : 'No finished gate passes yet.'} />
      {(view === 'waiting' ? open : done.slice(0, 60)).map((g) => renderPass(g))}
      <QrScanner visible={scan} onScanned={onScanned} onClose={() => setScan(false)} />
    </Screen>
  );
}

/* I1: gate pass made by the in-charge for a vehicle that arrives without one. Stamped straight away. */
function WalkInPass({ sites, onClose, onDone }) {
  const whs = sites.data || [];
  const [whId, setWhId] = useState(whs[0] ? (whs[0].warehouse_id || whs[0].id) : null);
  const wh = whs.find((w) => (w.warehouse_id || w.id) === whId) || {};
  const tenants = wh.tenants || [];
  const [f, setF] = useState({ client_id: tenants[0] ? tenants[0].client_id : null, dir: 'INWARD', plate: '', driver: '', count: '1', goods: '' });
  const [busy, setBusy] = useState(false);
  const set = (k) => (v) => setF((c) => ({ ...c, [k]: v }));
  async function save() {
    if (!whId || !f.client_id) return Alert.alert('Choose', 'Pick the warehouse and the client.');
    if (!f.plate.trim() || !f.driver.trim()) return Alert.alert('Missing', 'Enter the vehicle number and driver name.');
    setBusy(true);
    try {
      const r = await post('/api/incharge/gate-pass', {
        warehouse_id: whId, client_id: f.client_id, movement_type: f.dir, vehicle_plate: f.plate.trim().toUpperCase(),
        driver_name: f.driver.trim(), pallet_count: parseInt(f.count, 10) || 1, cargo_manifest: f.goods.trim() || undefined,
      });
      Alert.alert('Gate pass stamped', [r.message, r.insurance_warning].filter(Boolean).join('\n\n'));
      onDone();
    } catch (e) { Alert.alert('Could not create', e.message); } finally { setBusy(false); }
  }
  return (
    <Card style={{ borderColor: '#f59e0b', borderWidth: 2 }}>
      <H2>Walk-in vehicle</H2>
      {whs.length > 1 ? <Choice label="Warehouse" value={whId} onChange={(v) => { setWhId(v); set('client_id')(null); }} options={whs.map((w) => ({ value: w.warehouse_id || w.id, label: w.title }))} /> : null}
      {tenants.length ? (
        <Choice label="Whose goods?" value={f.client_id} onChange={set('client_id')} options={tenants.map((tn) => ({ value: tn.client_id, label: tn.name }))} />
      ) : <Banner kind="warn">No client is renting space here yet.</Banner>}
      <Choice label="Direction" value={f.dir} onChange={set('dir')} options={[{ value: 'INWARD', label: 'Goods coming in' }, { value: 'OUTWARD', label: 'Goods going out' }]} />
      <Field label="Vehicle number" value={f.plate} onChangeText={set('plate')} autoCapitalize="characters" />
      <Field label="Driver name" value={f.driver} onChangeText={set('driver')} autoCapitalize="words" />
      <Field label="Pallets / packages" value={f.count} onChangeText={set('count')} keyboardType="number-pad" />
      <Field label="Goods (short)" value={f.goods} onChangeText={set('goods')} autoCapitalize="sentences" />
      <View style={{ flexDirection: 'row', gap: 8 }}>
        <Button kind="light" title="Cancel" onPress={onClose} style={{ flex: 1 }} />
        <Button title="Stamp pass" onPress={save} loading={busy} style={{ flex: 1 }} disabled={!tenants.length} />
      </View>
    </Card>
  );
}

/* ---------------- Stock check at the dock ---------------- */
function StockTab() {
  const q = useLoad(() => get('/api/incharge/stock-queue'));
  const [item, setItem] = useState(null);
  const list = q.data || [];
  return (
    <Screen onRefresh={q.reload} refreshing={q.loading}>
      <Muted style={{ marginBottom: 10 }}>Goods that arrived and need counting. Count them, note the bay / rack, then confirm.</Muted>
      <LoadState q={q} empty={!list.length} emptyText="Nothing waiting to be checked." />
      {list.map((s) => (
        <Card key={s.id}>
          <View style={{ flexDirection: 'row', justifyContent: 'space-between' }}>
            <P style={{ fontWeight: '800', flex: 1 }}>{s.item_name}</P>
            <Badge text={s.verification_status} />
          </View>
          <Muted>{s.sku_code} · {s.warehouse_title}</Muted>
          <Row label="Declared" value={`${s.total_quantity} ${s.unit_type || ''}`} />
          <Row label="Location" value={s.bay_rack_location} />
          <Button small title="Count & confirm" onPress={() => setItem(s)} />
        </Card>
      ))}
      <FormModal
        visible={!!item}
        title={item ? `Check ${item.item_name}` : ''}
        fields={[
          { key: 'qty', label: 'Quantity you counted', keyboardType: 'numeric', default: item ? item.total_quantity : '' },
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

/* ---------------- Daily log + incidents ---------------- */
function LogTab({ sites }) {
  const logs = useLoad(() => get('/api/incharge/my-logs'));
  const list = sites.data || [];
  const [wh, setWh] = useState(null);
  const [mode, setMode] = useState('log');
  const [f, setF] = useState({ summary: '', notes: '', severity: 'MINOR', category: 'Water leakage', photo: '', police: false });
  const [busy, setBusy] = useState(false);
  const whId = wh || (list[0] && (list[0].warehouse_id || list[0].id));
  const set = (k) => (v) => setF((c) => ({ ...c, [k]: v }));

  async function submit() {
    if (!whId) return Alert.alert('No warehouse', 'You are not assigned to a warehouse yet.');
    if (mode === 'audit') return;
    if (!f.summary.trim() || !f.notes.trim()) return Alert.alert('Missing', 'Write a short title and the details.');
    setBusy(true);
    try {
      let r;
      if (mode === 'log') {
        r = await post('/api/incharge/activity-log', { warehouse_id: whId, log_type: 'daily_report', summary: f.summary.trim(), detailed_notes: f.notes.trim() + (f.photo ? `\nPhoto: ${f.photo}` : '') });
      } else {
        r = await post('/api/incharge/incident-report', {
          warehouse_id: whId, severity: f.severity, title: f.summary.trim(), incident_category: f.category,
          description: f.notes.trim() + (f.photo ? `\nPhoto: ${f.photo}` : ''), observation_notes: f.notes.trim(),
          police_alert_dispatched: !!f.police,
        });
      }
      Alert.alert('Sent', r.message || 'Report sent to KTM-WDC.');
      setF({ summary: '', notes: '', severity: 'MINOR', category: 'Water leakage', photo: '', police: false });
      logs.reload();
    } catch (e) { Alert.alert('Could not send', e.message); } finally { setBusy(false); }
  }

  const myLogs = logs.data || [];
  return (
    <Screen onRefresh={logs.reload} refreshing={logs.loading}>
      <Card>
        <Choice value={mode} onChange={setMode} options={[{ value: 'log', label: 'Daily report' }, { value: 'incident', label: 'Report a problem' }, { value: 'audit', label: 'Site audit' }]} />
        {list.length > 1 && <Choice label="Warehouse" value={whId} onChange={setWh} options={list.map((w) => ({ value: w.warehouse_id || w.id, label: w.title }))} />}
        {mode === 'audit' ? <AuditForm site={list.find((w) => (w.warehouse_id || w.id) === whId)} onDone={() => logs.reload()} /> : null}
        {mode === 'incident' && (
          <>
            <Choice label="How serious?" value={f.severity} onChange={set('severity')} options={[
              { value: 'MINOR', label: 'Minor' }, { value: 'MODERATE', label: 'Moderate' }, { value: 'MAJOR', label: 'Major' }, { value: 'CRITICAL', label: 'Critical' },
            ]} />
            <Choice label="Type" value={f.category} onChange={set('category')} options={['Water leakage', 'Rats / pests', 'Fire risk', 'Theft / break-in', 'Damage', 'Power', 'Other']} />
            <Choice label="Police / fire brigade informed?" value={f.police} onChange={set('police')} options={[{ value: false, label: 'No' }, { value: true, label: 'Yes, already called' }]} />
          </>
        )}
        {mode !== 'audit' && (<>
        <Field label="Title" value={f.summary} onChangeText={set('summary')} autoCapitalize="sentences" placeholder={mode === 'log' ? 'e.g. Morning round OK' : 'e.g. Roof leaking in bay B'} />
        <Field label="Details" value={f.notes} onChangeText={set('notes')} multiline autoCapitalize="sentences" />
        <PhotoField label="Photo (optional)" value={f.photo} onChange={set('photo')} category="INCIDENT_PHOTO" />
        <Button kind={mode === 'incident' ? 'danger' : 'primary'} title={mode === 'incident' ? 'Send problem report' : 'Send daily report'} onPress={submit} loading={busy} />
        {mode === 'incident' && f.severity === 'CRITICAL' && <Banner kind="error">For fire or break-in, call 100 (police) / 101 (fire) first.</Banner>}
        </>)}
      </Card>
      <H2>My recent reports</H2>
      <LoadState q={logs} empty={!myLogs.length} emptyText="No reports yet." />
      {myLogs.slice(0, 20).map((l, i) => (
        <Card key={`${l.id}-${i}`}>
          <P style={{ fontWeight: '800' }}>{l.summary || l.title}</P>
          <Muted>{l.warehouse_title || ''} · {shortDate(l.created_at || l.timestamp)}</Muted>
        </Card>
      ))}
    </Screen>
  );
}

/* I2: physical audit of the site (sizes, power, safety) */
function AuditForm({ site, onDone }) {
  const s = site || {};
  const str = (v) => (v ? String(v) : '');
  const [f, setF] = useState({
    status: s.physical_audit_status || 'PENDING_INSPECTION', ceiling: str(s.clear_ceiling_height_ft), road: str(s.road_access_ft),
    power: !!s.has_three_phase_power, ramp: !!s.has_forklift_ramp, cctv: !!s.has_cctv, cold: !!s.has_cold_storage, notes: s.physical_audit_notes || '',
  });
  const [busy, setBusy] = useState(false);
  const set = (k) => (v) => setF((c) => ({ ...c, [k]: v }));
  const yn = [{ value: true, label: 'Yes' }, { value: false, label: 'No' }];
  if (!site) return <Muted>No warehouse.</Muted>;
  async function save() {
    setBusy(true);
    try {
      const n = (v) => { const x = parseFloat(v); return Number.isFinite(x) ? x : undefined; };
      const r = await post(`/api/incharge/warehouses/${s.warehouse_id || s.id}/media-details`, {
        physical_audit_status: f.status, audit_notes: f.notes.trim() || undefined, clear_ceiling_height_ft: n(f.ceiling),
        road_access_ft: n(f.road), has_three_phase_power: f.power, has_forklift_ramp: f.ramp, has_cctv: f.cctv, has_cold_storage: f.cold,
      });
      Alert.alert('Saved', r.message || 'Audit saved.');
      onDone();
    } catch (e) { Alert.alert('Could not save', e.message); } finally { setBusy(false); }
  }
  return (
    <View>
      <Choice label="Result" value={f.status} onChange={set('status')} options={[
        { value: 'VERIFIED_PASSED', label: 'Passed' }, { value: 'REPAIRS_REQUIRED', label: 'Needs repairs' },
        { value: 'AUDIT_SCHEDULED', label: 'Scheduled' }, { value: 'PENDING_INSPECTION', label: 'Not checked' },
      ]} />
      <Field label="Ceiling height (ft)" value={f.ceiling} onChangeText={set('ceiling')} keyboardType="numeric" />
      <Field label="Road width at gate (ft)" value={f.road} onChangeText={set('road')} keyboardType="numeric" />
      <Choice label="3-phase power" value={f.power} onChange={set('power')} options={yn} />
      <Choice label="Forklift ramp" value={f.ramp} onChange={set('ramp')} options={yn} />
      <Choice label="CCTV working" value={f.cctv} onChange={set('cctv')} options={yn} />
      <Choice label="Cold storage" value={f.cold} onChange={set('cold')} options={yn} />
      <Field label="Audit notes" value={f.notes} onChangeText={set('notes')} multiline />
      <Button title="Save audit" onPress={save} loading={busy} />
    </View>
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
        <Card key={w.warehouse_id || w.id}>
          <View style={{ flexDirection: 'row', justifyContent: 'space-between' }}>
            <P style={{ fontWeight: '800', flex: 1 }}>{w.title}</P>
            <Badge text={w.is_on_maintenance_hold ? 'ON_HOLD' : w.physical_audit_status || 'ACTIVE'} />
          </View>
          <Muted>{[w.municipality, w.district].filter(Boolean).join(', ')}</Muted>
          <Row label="Free space" value={`${Number(w.available_sqft || 0).toLocaleString('en-IN')} / ${Number(w.total_sqft || 0).toLocaleString('en-IN')} sq.ft`} />
          <Button small kind="light" title="Add inspection photo" onPress={() => setPhotoFor(w)} />
        </Card>
      ))}
      {photoFor && (
        <Card style={{ borderColor: '#f59e0b', borderWidth: 2 }}>
          <H2>Photo for {photoFor.title}</H2>
          <PhotoField value="" onChange={async (url) => {
            if (!url) return;
            try {
              const r = await post(`/api/incharge/warehouses/${photoFor.warehouse_id || photoFor.id}/media-details`, { photo_urls: [url], caption: 'Inspection photo (mobile)' });
              Alert.alert('Saved', r.message || 'Photo added.');
              setPhotoFor(null);
              sites.reload();
            } catch (e) { Alert.alert('Could not save', e.message); }
          }} category="WAREHOUSE_PHOTO" />
          <Button small kind="light" title="Cancel" onPress={() => setPhotoFor(null)} />
        </Card>
      )}
      <Button kind="light" title={t('profile')} onPress={() => push('Profile', { title: t('profile') })} />
    </Screen>
  );
}
