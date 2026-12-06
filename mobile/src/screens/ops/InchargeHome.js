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
      { key: 'gate', label: t('gate'), render: () => <GateTab /> },
      { key: 'stock', label: t('stock'), render: () => <StockTab /> },
      { key: 'log', label: t('log'), render: () => <LogTab sites={sites} /> },
      { key: 'sites', label: 'Sites', render: () => <SitesTab sites={sites} /> },
    ]} />
  );
}

/* ---------------- Gate passes ---------------- */
function GateTab() {
  const q = useLoad(() => get('/api/incharge/gate-passes'));
  const [scan, setScan] = useState(false);
  const [found, setFound] = useState(null);
  const list = q.data || [];
  const open = list.filter((g) => !CLOSED.includes(String(g.status).toUpperCase()));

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
      <Button kind="amber" title="Scan QR code" onPress={() => setScan(true)} style={{ marginBottom: 12 }} />
      {found ? renderPass(found, true) : null}
      <H2>Waiting at the gate ({open.length})</H2>
      <LoadState q={q} empty={!open.length} emptyText="No gate passes waiting." />
      {open.map((g) => renderPass(g))}
      <QrScanner visible={scan} onScanned={onScanned} onClose={() => setScan(false)} />
    </Screen>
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
  const [f, setF] = useState({ summary: '', notes: '', severity: 'MINOR', category: 'Water leakage', photo: '' });
  const [busy, setBusy] = useState(false);
  const whId = wh || (list[0] && (list[0].warehouse_id || list[0].id));
  const set = (k) => (v) => setF((c) => ({ ...c, [k]: v }));

  async function submit() {
    if (!whId) return Alert.alert('No warehouse', 'You are not assigned to a warehouse yet.');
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
        });
      }
      Alert.alert('Sent', r.message || 'Report sent to KTM-WDC.');
      setF({ summary: '', notes: '', severity: 'MINOR', category: 'Water leakage', photo: '' });
      logs.reload();
    } catch (e) { Alert.alert('Could not send', e.message); } finally { setBusy(false); }
  }

  const myLogs = logs.data || [];
  return (
    <Screen onRefresh={logs.reload} refreshing={logs.loading}>
      <Card>
        <Choice value={mode} onChange={setMode} options={[{ value: 'log', label: 'Daily report' }, { value: 'incident', label: 'Report a problem' }]} />
        {list.length > 1 && <Choice label="Warehouse" value={whId} onChange={setWh} options={list.map((w) => ({ value: w.warehouse_id || w.id, label: w.title }))} />}
        {mode === 'incident' && (
          <>
            <Choice label="How serious?" value={f.severity} onChange={set('severity')} options={[
              { value: 'MINOR', label: 'Minor' }, { value: 'MODERATE', label: 'Moderate' }, { value: 'MAJOR', label: 'Major' }, { value: 'CRITICAL', label: 'Critical' },
            ]} />
            <Choice label="Type" value={f.category} onChange={set('category')} options={['Water leakage', 'Rats / pests', 'Fire risk', 'Theft / break-in', 'Damage', 'Power', 'Other']} />
          </>
        )}
        <Field label="Title" value={f.summary} onChangeText={set('summary')} autoCapitalize="sentences" placeholder={mode === 'log' ? 'e.g. Morning round OK' : 'e.g. Roof leaking in bay B'} />
        <Field label="Details" value={f.notes} onChangeText={set('notes')} multiline autoCapitalize="sentences" />
        <PhotoField label="Photo (optional)" value={f.photo} onChange={set('photo')} category="INCIDENT_PHOTO" />
        <Button kind={mode === 'incident' ? 'danger' : 'primary'} title={mode === 'incident' ? 'Send problem report' : 'Send daily report'} onPress={submit} loading={busy} />
        {mode === 'incident' && f.severity === 'CRITICAL' && <Banner kind="error">For fire or break-in, call 100 (police) / 101 (fire) first.</Banner>}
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
