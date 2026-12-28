import React, { useEffect, useState } from 'react';
import { Alert, View } from 'react-native';
import { get, post, put } from '../../api/client';
import {
  Badge, Banner, Button, C, Card, Choice, Field, H2, LoadState, Muted, P, Row, Screen, Thumb, confirm, shortDate, useLoad,
} from '../../ui/kit';
import { PhotoField } from '../../ui/photo';
import { Payments } from '../../ui/handling';
import { siteId } from './inchargeUtil';

export default function InchargeReports({ site, picker }) {
  const [mode, setMode] = useState('check');
  const opts = [
    { value: 'check', label: 'Daily checklist' }, { value: 'log', label: 'Daily report' }, { value: 'incident', label: 'Report a problem' },
    { value: 'repair', label: 'Repairs' }, { value: 'audit', label: 'Site audit' }, { value: 'pay', label: 'Loading payments' },
  ];
  if (site && site.has_cold_storage) opts.splice(1, 0, { value: 'temp', label: 'Temperature' });
  return (
    <Screen>
      {picker}
      <Choice value={mode} onChange={setMode} options={opts} />
      {!site ? <Muted>You are not assigned to a warehouse yet.</Muted>
        : mode === 'check' ? <Checklist key={siteId(site)} site={site} />
          : mode === 'temp' ? <Temperature key={siteId(site)} site={site} />
            : mode === 'repair' ? <Repairs key={siteId(site)} site={site} />
              : mode === 'pay' ? <LoadingPayments key={siteId(site)} site={site} />
              : mode === 'audit' ? <Card><AuditForm site={site} /></Card>
                : <ReportForm key={mode} site={site} mode={mode} />}
      <View style={{ height: 70 }} />
    </Screen>
  );
}

/* ---------------- Money taken for loading and unloading ---------------- */
function LoadingPayments({ site }) {
  const q = useLoad(() => get('/api/handling/charges', { warehouse_id: siteId(site) }));
  return <Payments q={q} />;
}

/* ---------------- 11. Daily checklist ---------------- */
function Checklist({ site }) {
  const wid = siteId(site);
  const tpl = useLoad(() => get('/api/incharge/checklist/template', { warehouse_id: wid }), [wid]);
  const hist = useLoad(() => get('/api/incharge/checklist', { warehouse_id: wid }), [wid]);
  const [ans, setAns] = useState({});
  const [notes, setNotes] = useState({});
  const [extra, setExtra] = useState('');
  const [photo, setPhoto] = useState('');
  const [busy, setBusy] = useState(false);
  const items = (tpl.data && tpl.data.items) || [];
  useEffect(() => { const a = {}; items.forEach((i) => { a[i.key] = true; }); setAns((old) => ({ ...a, ...old })); }, [tpl.data]); // eslint-disable-line react-hooks/exhaustive-deps

  async function submit() {
    const bad = items.filter((i) => !ans[i.key]);
    if (bad.some((i) => !(notes[i.key] || '').trim())) return Alert.alert('Explain the problem', 'Write a short note for each item marked "Problem".');
    setBusy(true);
    try {
      const r = await post('/api/incharge/checklist', {
        warehouse_id: wid, notes: extra.trim() || undefined, photo_url: photo || undefined,
        items: items.map((i) => ({ key: i.key, ok: !!ans[i.key], note: ans[i.key] ? undefined : notes[i.key] })),
      });
      Alert.alert('Saved', r.message);
      setNotes({}); setExtra(''); setPhoto('');
      tpl.reload(); hist.reload();
    } catch (e) { Alert.alert('Could not save', e.message); } finally { setBusy(false); }
  }

  return (
    <>
      <Card>
        <H2>Today's checks</H2>
        {tpl.data && tpl.data.done_today ? <Banner kind="ok">Already done today{tpl.data.today_failed ? ` (${tpl.data.today_failed} problem(s))` : ' – all OK'}. You can send again after another round.</Banner> : null}
        <LoadState q={tpl} />
        {items.map((i) => (
          <View key={i.key} style={{ borderBottomWidth: 1, borderBottomColor: C.border, paddingVertical: 6 }}>
            <P style={{ fontWeight: '700' }}>{i.label}</P>
            <Choice value={ans[i.key]} onChange={(v) => setAns((a) => ({ ...a, [i.key]: v }))} options={[{ value: true, label: '✓ OK' }, { value: false, label: '✗ Problem' }]} />
            {ans[i.key] === false ? <Field label="What is wrong?" value={notes[i.key] || ''} onChangeText={(v) => setNotes((n) => ({ ...n, [i.key]: v }))} autoCapitalize="sentences" /> : null}
          </View>
        ))}
        <Field label="Other notes (optional)" value={extra} onChangeText={setExtra} multiline autoCapitalize="sentences" />
        <PhotoField label="Photo (optional)" value={photo} onChange={setPhoto} category="CHECKLIST_PHOTO" />
        <Button title="Save checklist" onPress={submit} loading={busy} disabled={!items.length} />
        <Muted style={{ marginTop: 6 }}>Problems are sent to the owner and KTM-WDC admin.</Muted>
      </Card>
      <H2>Past checklists</H2>
      {(hist.data || []).slice(0, 10).map((h) => (
        <Card key={h.id}>
          <View style={{ flexDirection: 'row', justifyContent: 'space-between' }}>
            <P style={{ fontWeight: '800' }}>{h.date}</P>
            <Badge text={h.failed ? `${h.failed} PROBLEM` : 'OK'} />
          </View>
          {h.items.filter((x) => !x.ok).map((x) => <Muted key={x.key}>✗ {x.label}{x.note ? ` – ${x.note}` : ''}</Muted>)}
          <Muted>{h.created_at}</Muted>
        </Card>
      ))}
    </>
  );
}

/* ---------------- 8. Temperature log ---------------- */
function Temperature({ site }) {
  const wid = siteId(site);
  const q = useLoad(() => get('/api/incharge/temperature', { warehouse_id: wid }), [wid]);
  const [f, setF] = useState({ temp: '', hum: '', notes: '' });
  const [busy, setBusy] = useState(false);
  const set = (k) => (v) => setF((c) => ({ ...c, [k]: v }));
  const d = q.data || {};
  async function save() {
    const t = parseFloat(String(f.temp).replace(',', '.'));
    if (!Number.isFinite(t)) return Alert.alert('Temperature', 'Enter the reading in °C, e.g. 4.5 or -18.');
    setBusy(true);
    try {
      const h = parseFloat(f.hum);
      const r = await post('/api/incharge/temperature', { warehouse_id: wid, temp_c: t, humidity_pct: Number.isFinite(h) ? h : undefined, notes: f.notes.trim() || undefined });
      Alert.alert(r.out_of_range ? 'Out of range!' : 'Saved', r.message);
      setF({ temp: '', hum: '', notes: '' });
      q.reload();
    } catch (e) { Alert.alert('Could not save', e.message); } finally { setBusy(false); }
  }
  return (
    <>
      <Card>
        <H2>Cold storage reading</H2>
        {d.min_c != null || d.max_c != null ? <Muted style={{ marginBottom: 8 }}>Allowed: {d.min_c} to {d.max_c} °C. Take a reading morning, afternoon and evening.</Muted> : null}
        <Field label="Temperature (°C)" value={f.temp} onChangeText={set('temp')} keyboardType="numbers-and-punctuation" placeholder="e.g. 4.5" />
        <Field label="Humidity % (optional)" value={f.hum} onChangeText={set('hum')} keyboardType="numeric" />
        <Field label="Notes (optional)" value={f.notes} onChangeText={set('notes')} autoCapitalize="sentences" placeholder="e.g. door left open during loading" />
        <Button title="Save reading" onPress={save} loading={busy} />
      </Card>
      <H2>Recent readings</H2>
      <LoadState q={q} empty={!(d.readings || []).length} emptyText="No readings yet." />
      {(d.readings || []).slice(0, 20).map((r) => (
        <Card key={r.id}>
          <View style={{ flexDirection: 'row', justifyContent: 'space-between' }}>
            <P style={{ fontWeight: '900', fontSize: 18 }}>{r.temp_c} °C{r.humidity_pct != null ? `  ·  ${r.humidity_pct}%` : ''}</P>
            <Badge text={!r.out_of_range ? 'OK' : (d.max_c != null && r.temp_c > d.max_c ? 'TOO_WARM' : 'TOO_COLD')} />
          </View>
          <Muted>{r.created_at}{r.notes ? ` · ${r.notes}` : ''}</Muted>
        </Card>
      ))}
    </>
  );
}

/* ---------------- 14. Repair requests to the owner ---------------- */
function Repairs({ site }) {
  const wid = siteId(site);
  const q = useLoad(() => get('/api/incharge/repairs', { warehouse_id: wid }), [wid]);
  const [adding, setAdding] = useState(false);
  const [f, setF] = useState({ title: '', details: '', urgency: 'NORMAL', photo: '' });
  const [busy, setBusy] = useState(false);
  const set = (k) => (v) => setF((c) => ({ ...c, [k]: v }));
  const list = q.data || [];
  const openOnes = list.filter((r) => r.status !== 'CLOSED');

  async function create() {
    if (f.title.trim().length < 3) return Alert.alert('Missing', 'Write what needs fixing.');
    setBusy(true);
    try {
      const r = await post('/api/incharge/repairs', { warehouse_id: wid, title: f.title.trim(), details: f.details.trim() || undefined, urgency: f.urgency, photo_url: f.photo || undefined });
      Alert.alert('Sent', r.message);
      setF({ title: '', details: '', urgency: 'NORMAL', photo: '' });
      setAdding(false);
      q.reload();
    } catch (e) { Alert.alert('Could not send', e.message); } finally { setBusy(false); }
  }
  async function decide(r, status) {
    let note;
    if (status === 'OPEN') {
      if (!(await confirm('Not fixed?', 'Send it back to the owner as not fixed?'))) return;
      note = 'Still not fixed (checked by in-charge)';
    }
    try { const res = await put(`/api/incharge/repairs/${r.id}`, { status, note }); Alert.alert('Done', res.message); q.reload(); } catch (e) { Alert.alert('Could not update', e.message); }
  }

  return (
    <>
      {!adding ? <Button kind="amber" title="+ Ask the owner to fix something" onPress={() => setAdding(true)} /> : (
        <Card style={{ borderColor: C.amber, borderWidth: 2 }}>
          <H2>New repair request</H2>
          <Field label="What needs fixing?" value={f.title} onChangeText={set('title')} autoCapitalize="sentences" placeholder="e.g. Roof leaking in bay B" />
          <Field label="Details" value={f.details} onChangeText={set('details')} multiline autoCapitalize="sentences" />
          <Choice label="How urgent?" value={f.urgency} onChange={set('urgency')} options={[{ value: 'LOW', label: 'Can wait' }, { value: 'NORMAL', label: 'This week' }, { value: 'URGENT', label: 'Urgent' }]} />
          <PhotoField label="Photo" value={f.photo} onChange={set('photo')} category="REPAIR_PHOTO" />
          <View style={{ flexDirection: 'row', gap: 8 }}>
            <Button kind="light" title="Cancel" onPress={() => setAdding(false)} style={{ flex: 1 }} />
            <Button title="Send to owner" onPress={create} loading={busy} style={{ flex: 1 }} />
          </View>
        </Card>
      )}
      <H2 style={{ marginTop: 12 }}>Repairs ({openOnes.length} open)</H2>
      <LoadState q={q} empty={!list.length} emptyText="No repair requests yet." />
      {list.map((r) => (
        <Card key={r.id}>
          <View style={{ flexDirection: 'row', justifyContent: 'space-between' }}>
            <P style={{ fontWeight: '800', flex: 1 }}>{r.title}</P>
            <Badge text={r.status} />
          </View>
          <Muted>{r.urgency === 'URGENT' ? 'URGENT · ' : ''}raised {r.created_at} · {r.status === 'CLOSED' ? `closed ${r.closed_at}` : `${r.days_open} day(s) open`}</Muted>
          {r.details ? <P>{r.details}</P> : null}
          {r.owner_note ? <Muted>Owner: {r.owner_note}</Muted> : null}
          {r.fixed_photo_url ? <Thumb url={r.fixed_photo_url} style={{ marginVertical: 6 }} /> : null}
          {r.status === 'FIXED' ? (
            <View style={{ flexDirection: 'row', gap: 8 }}>
              <Button small kind="green" title="Yes, it is fixed" onPress={() => decide(r, 'CLOSED')} style={{ flex: 1 }} />
              <Button small kind="danger" title="Not fixed" onPress={() => decide(r, 'OPEN')} style={{ flex: 1 }} />
            </View>
          ) : null}
        </Card>
      ))}
    </>
  );
}

/* ---------------- Daily report + incidents ---------------- */
function ReportForm({ site, mode }) {
  const logs = useLoad(() => get('/api/incharge/my-logs'));
  const [f, setF] = useState({ summary: '', notes: '', severity: 'MINOR', category: 'Water leakage', photo: '', police: false });
  const [busy, setBusy] = useState(false);
  const whId = siteId(site);
  const set = (k) => (v) => setF((c) => ({ ...c, [k]: v }));

  async function submit() {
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
    <>
      <Card>
        {mode === 'incident' && (
          <>
            <Choice label="How serious?" value={f.severity} onChange={set('severity')} options={[
              { value: 'MINOR', label: 'Minor' }, { value: 'MODERATE', label: 'Moderate' }, { value: 'MAJOR', label: 'Major' }, { value: 'CRITICAL', label: 'Critical' },
            ]} />
            <Choice label="Type" value={f.category} onChange={set('category')} options={['Water leakage', 'Rats / pests', 'Fire risk', 'Theft / break-in', 'Damage', 'Power', 'Other']} />
            <Choice label="Police / fire brigade informed?" value={f.police} onChange={set('police')} options={[{ value: false, label: 'No' }, { value: true, label: 'Yes, already called' }]} />
          </>
        )}
        <Field label="Title" value={f.summary} onChangeText={set('summary')} autoCapitalize="sentences" placeholder={mode === 'log' ? 'e.g. Morning round OK' : 'e.g. Roof leaking in bay B'} />
        <Field label="Details" value={f.notes} onChangeText={set('notes')} multiline autoCapitalize="sentences" />
        <PhotoField label="Photo (optional)" value={f.photo} onChange={set('photo')} category="INCIDENT_PHOTO" />
        <Button kind={mode === 'incident' ? 'danger' : 'primary'} title={mode === 'incident' ? 'Send problem report' : 'Send daily report'} onPress={submit} loading={busy} />
        {mode === 'incident' && f.severity === 'CRITICAL' && <Banner kind="error">For fire or break-in, press the red SOS button or call 100 (police) / 101 (fire) first.</Banner>}
      </Card>
      <H2>My recent reports</H2>
      <LoadState q={logs} empty={!myLogs.length} emptyText="No reports yet." />
      {myLogs.slice(0, 20).map((l, i) => (
        <Card key={`${l.id}-${i}`}>
          <P style={{ fontWeight: '800' }}>{l.summary || l.title}</P>
          <Muted>{l.warehouse_title || ''} · {shortDate(l.created_at || l.timestamp)}</Muted>
        </Card>
      ))}
    </>
  );
}

/* I2: physical audit of the site (sizes, power, safety) */
function AuditForm({ site }) {
  const s = site || {};
  const str = (v) => (v ? String(v) : '');
  const [f, setF] = useState({
    status: s.physical_audit_status || 'PENDING_INSPECTION', ceiling: str(s.clear_ceiling_height_ft), road: str(s.road_access_ft),
    power: !!s.has_three_phase_power, ramp: !!s.has_forklift_ramp, cctv: !!s.has_cctv, cold: !!s.has_cold_storage, notes: s.physical_audit_notes || '',
  });
  const [busy, setBusy] = useState(false);
  const set = (k) => (v) => setF((c) => ({ ...c, [k]: v }));
  const yn = [{ value: true, label: 'Yes' }, { value: false, label: 'No' }];
  async function save() {
    setBusy(true);
    try {
      const n = (v) => { const x = parseFloat(v); return Number.isFinite(x) ? x : undefined; };
      const r = await post(`/api/incharge/warehouses/${siteId(s)}/media-details`, {
        physical_audit_status: f.status, audit_notes: f.notes.trim() || undefined, clear_ceiling_height_ft: n(f.ceiling),
        road_access_ft: n(f.road), has_three_phase_power: f.power, has_forklift_ramp: f.ramp, has_cctv: f.cctv, has_cold_storage: f.cold,
      });
      Alert.alert('Saved', r.message || 'Audit saved.');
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
      <Row label="Last result" value={String(s.physical_audit_status || '-').replace(/_/g, ' ')} />
    </View>
  );
}
