import React, { useState } from 'react';
import { Alert, Share, View } from 'react-native';
import { get, post, put } from '../../api/client';
import { useApp } from '../../context';
import { Badge, Banner, Button, C, Card, Choice, Field, H2, LoadState, Muted, P, Row, Screen, Section, Thumb, money, useLoad } from '../../ui/kit';
import RentAdvice, { LONG_RATES, LongRates, ownerRates } from './RentAdvice';
import { PhotoField } from '../../ui/photo';

const num = (v) => { const n = parseFloat(String(v || '').replace(/,/g, '')); return Number.isFinite(n) ? n : undefined; };

/* O1–O4 for one listing */
export function ManageListing({ listing: w, onDone }) {
  const { push, pop } = useApp();
  const [form, setForm] = useState(null); // 'rate' | 'delist' | 'hold'
  const [f, setF] = useState({ rate: String(w.monthly_rate_per_sqft || ''), note: '' });
  const [own, setOwn] = useState({});
  const [discount, setDiscount] = useState(null);
  const [busy, setBusy] = useState(false);
  const set = (k) => (v) => setF((cur) => ({ ...cur, [k]: v }));
  const onHold = !!w.is_on_maintenance_hold;

  async function run(fn) {
    setBusy(true);
    try {
      const d = await fn();
      Alert.alert('Sent', d.message || 'Saved.');
      if (onDone) onDone();
      pop();
    } catch (e) { Alert.alert('Could not save', e.message); } finally { setBusy(false); }
  }
  const needNote = () => { if (f.note.trim().length < 10) throw new Error('Please write a reason (at least 10 letters).'); };

  return (
    <Screen>
      <Card>
        <View style={{ flexDirection: 'row', justifyContent: 'space-between' }}>
          <H2 style={{ flex: 1 }}>{w.title}</H2>
          <Badge text={w.is_approved ? (onHold ? 'ON_HOLD' : 'ACTIVE') : 'UNDER_REVIEW'} />
        </View>
        <Row label="Rent for 1 month" value={`${money(w.monthly_rate_per_sqft)} / sq.ft`} />
        {LONG_RATES.map(([k, label]) => ((w.owner_rates || {})[k] ? <Row key={k} label={label} value={`${money(w.owner_rates[k])} / sq.ft / month`} /> : null))}
        <Row label="Occupied" value={`${Math.round(w.occupancy_percent || 0)}%`} />
        {(w.change_requests || []).slice(0, 3).map((c, i) => (
          <Muted key={i}>Request: {String(c.request_type).replace(/_/g, ' ')} — {c.status}</Muted>
        ))}
      </Card>

      <Button kind="light" title="Photos and videos" onPress={() => push('ListingPhotos', { title: 'Photos and videos', listingId: w.id })} style={{ marginBottom: 10 }} />
      {!w.is_approved ? (
        <Button title="Edit listing" onPress={() => push('NewListing', { title: 'Edit listing', listing: w, onCreated: () => { if (onDone) onDone(); pop(); } })} />
      ) : (
        <Banner kind="info">This space is approved. Size and rent changes go through KTM-WDC so tenants are protected.</Banner>
      )}

      {w.is_leased ? <Banner kind="info">A client leases this warehouse now, so the rent and a maintenance pause are locked until the lease ends.</Banner> : null}
      {w.is_approved ? (
        <View>
          <Button kind="light" title="Ask to change rent" disabled={!!w.is_leased} onPress={() => setForm('rate')} style={{ marginTop: 8 }} />
          <Button kind="light" title={onHold ? 'End maintenance pause' : 'Pause for maintenance'} disabled={!!w.is_leased && !onHold} onPress={() => setForm('hold')} style={{ marginTop: 8 }} />
          <Button kind="light" title="Read my contract" onPress={() => push('OwnerContract', { title: 'Owner contract', warehouseId: w.id })} style={{ marginTop: 8 }} />
          <Button kind="ghost" title="Stop listing (15 days notice)" onPress={() => setForm('delist')} style={{ marginTop: 8 }} />
        </View>
      ) : null}

      {form === 'rate' && (
        <Card style={{ marginTop: 10 }}>
          <Field label="New rent for 1 month, per sq.ft (Rs.)" value={f.rate} onChangeText={set('rate')} keyboardType="numeric" />
          <RentAdvice type={w.space_type} district={w.district} sqft={Number(w.total_sqft)} rent={num(f.rate)} onUse={set('rate')} onDiscount={setDiscount} />
          <LongRates rent={num(f.rate)} own={own} onChange={setOwn} discount={discount} />
          <Field label="Reason" value={f.note} onChangeText={set('note')} multiline />
          <Muted style={{ marginBottom: 6 }}>KTM-WDC reviews it. Current tenants keep their agreed rent until renewal.</Muted>
          <Button title="Send request" loading={busy} onPress={() => run(async () => {
            needNote();
            return post(`/api/warehouses/${w.id}/change-request`, { request_type: 'RATE_REVISION', requested_rate_per_sqft: num(f.rate), requested_rates: ownerRates(num(f.rate), own, discount), reason_note: f.note.trim() });
          })} />
        </Card>
      )}
      {form === 'delist' && (
        <Card style={{ marginTop: 10 }}>
          <Field label="Why do you want to stop?" value={f.note} onChangeText={set('note')} multiline />
          <Button kind="danger" title="Send 15-day notice" loading={busy} onPress={() => run(async () => {
            needNote();
            return post(`/api/warehouses/${w.id}/change-request`, { request_type: 'DELISTING_15_DAYS', reason_note: f.note.trim() });
          })} />
        </Card>
      )}
      {form === 'hold' && (
        <Card style={{ marginTop: 10 }}>
          <Field label={onHold ? 'Note (work finished?)' : 'What maintenance?'} value={f.note} onChangeText={set('note')} multiline />
          <Button title={onHold ? 'End pause' : 'Pause bookings'} loading={busy} onPress={() => run(() => post(`/api/warehouses/${w.id}/request-maintenance-hold`, {
            warehouse_id: w.id, is_on_maintenance_hold: !onHold, hold_reason_note: f.note.trim() || (onHold ? 'Maintenance finished' : 'Maintenance'),
          }))} />
        </Card>
      )}
    </Screen>
  );
}

/* O4 */
export function OwnerContract({ warehouseId }) {
  const q = useLoad(() => get(`/api/warehouses/${warehouseId}/owner-contract`));
  const c = q.data || {};
  return (
    <Screen onRefresh={q.reload} refreshing={q.loading}>
      <LoadState q={q} />
      {c.contract_text ? (
        <Card>
          <H2>{c.contract_number}</H2>
          <P style={{ fontSize: 13 }}>{c.contract_text}</P>
          <Button small kind="light" title="Share / save a copy" onPress={() => Share.share({ title: c.contract_number, message: c.contract_text })} />
        </Card>
      ) : null}
    </Screen>
  );
}

/* O5: what the in-charge reports, repair requests and site activity */
export function FacilityHealth() {
  const q = useLoad(() => get('/api/warehouses/owner-facility-health'));
  const act = useLoad(() => get('/api/incharge/site-activity'));
  const logs = (q.data && q.data.activity_logs) || [];
  const inc = (q.data && q.data.incidents) || [];
  const a = act.data || {};
  const reps = a.repairs || [];
  const openReps = reps.filter((r) => r.status !== 'CLOSED');
  const [tab, setTab] = useState(openReps.length ? 'rep' : 'inc');
  const reload = () => { q.reload(); act.reload(); };
  const tabs = [
    { value: 'rep', label: `Repairs (${openReps.length})` }, { value: 'inc', label: `Problems (${inc.length})` },
    { value: 'shift', label: 'In-charge shifts' }, { value: 'check', label: 'Daily checks' },
    { value: 'vis', label: 'Visitors' }, { value: 'temp', label: 'Temperature' }, { value: 'log', label: `Reports (${logs.length})` },
  ];
  return (
    <Screen onRefresh={reload} refreshing={q.loading || act.loading}>
      <Choice value={tab} onChange={setTab} options={tabs} />
      <LoadState q={tab === 'inc' || tab === 'log' ? q : act} />
      {tab === 'rep' ? (reps.length ? reps.map((r) => <OwnerRepair key={r.id} r={r} onDone={act.reload} />) : <Muted>No repair requests.</Muted>) : null}
      {tab === 'inc' ? inc.map((i) => (
        <Card key={i.id}>
          <View style={{ flexDirection: 'row', justifyContent: 'space-between' }}>
            <P style={{ fontWeight: '800', flex: 1 }}>{String(i.category).replace(/_/g, ' ')}</P>
            <Badge text={i.severity} />
          </View>
          <Muted>{i.warehouse_title} · {i.created_at}</Muted>
          <P>{i.description}</P>
          {i.action_taken ? <Muted>Action: {i.action_taken}</Muted> : null}
        </Card>
      )) : null}
      {tab === 'shift' ? (a.shifts || []).map((x) => (
        <Card key={x.id}>
          <View style={{ flexDirection: 'row', justifyContent: 'space-between' }}>
            <P style={{ fontWeight: '800', flex: 1 }}>{x.incharge_name}</P>
            <Badge text={x.open ? 'IN_PROGRESS' : x.in_on_site ? 'ON_SITE' : 'AWAY'} />
          </View>
          <Muted>{x.warehouse_title} · {x.check_in_at} – {x.check_out_at || 'now'} · {x.hours} h</Muted>
          {x.in_selfie_url ? <Thumb url={x.in_selfie_url} style={{ height: 120, width: 120, marginTop: 6 }} /> : null}
        </Card>
      )) : null}
      {tab === 'check' ? (a.checklists || []).map((c) => (
        <Card key={c.id}>
          <View style={{ flexDirection: 'row', justifyContent: 'space-between' }}>
            <P style={{ fontWeight: '800' }}>{c.date} · {c.warehouse_title}</P>
            <Badge text={c.failed ? `${c.failed} PROBLEM` : 'OK'} />
          </View>
          {c.items.filter((x) => !x.ok).map((x) => <Muted key={x.key}>✗ {x.label}{x.note ? ` – ${x.note}` : ''}</Muted>)}
          {c.notes ? <Muted>{c.notes}</Muted> : null}
        </Card>
      )) : null}
      {tab === 'vis' ? (a.visitors || []).map((v) => (
        <Card key={v.id}>
          <P style={{ fontWeight: '800' }}>{v.name}{v.company ? ` (${v.company})` : ''}</P>
          <Muted>{v.warehouse_title} · {v.purpose} · {v.time_in} – {v.time_out || 'still inside'}</Muted>
        </Card>
      )) : null}
      {tab === 'temp' ? (a.temperatures || []).map((t) => (
        <Card key={t.id}>
          <View style={{ flexDirection: 'row', justifyContent: 'space-between' }}>
            <P style={{ fontWeight: '800' }}>{t.temp_c} °C</P>
            <Badge text={t.out_of_range ? 'OUT OF RANGE' : 'OK'} />
          </View>
          <Muted>{t.warehouse_title} · {t.created_at}</Muted>
        </Card>
      )) : null}
      {tab === 'log' ? logs.map((l) => (
        <Card key={l.id}>
          <P style={{ fontWeight: '800' }}>{l.summary}</P>
          <Muted>{l.warehouse_title} · {String(l.log_type).replace(/_/g, ' ')} · {l.created_at}</Muted>
          {l.detailed_notes ? <Muted>{l.detailed_notes}</Muted> : null}
        </Card>
      )) : null}
    </Screen>
  );
}

/* Owner moves a repair along: seen -> working -> fixed (the in-charge then confirms). */
function OwnerRepair({ r, onDone }) {
  const [note, setNote] = useState('');
  const [photo, setPhoto] = useState('');
  const [busy, setBusy] = useState(false);
  async function move(status) {
    setBusy(true);
    try {
      const res = await put(`/api/incharge/repairs/${r.id}`, { status, note: note.trim() || undefined, photo_url: photo || undefined });
      Alert.alert('Updated', res.message);
      setNote(''); setPhoto('');
      onDone();
    } catch (e) { Alert.alert('Could not update', e.message); } finally { setBusy(false); }
  }
  const canMove = ['OPEN', 'ACKNOWLEDGED', 'IN_PROGRESS'].includes(r.status);
  return (
    <Card style={r.urgency === 'URGENT' && canMove ? { borderColor: C.red, borderWidth: 2 } : null}>
      <View style={{ flexDirection: 'row', justifyContent: 'space-between' }}>
        <P style={{ fontWeight: '800', flex: 1 }}>{r.title}</P>
        <Badge text={r.status} />
      </View>
      <Muted>{r.warehouse_title} · {r.urgency === 'URGENT' ? 'URGENT · ' : ''}by {r.raised_by} · {r.created_at} · {r.days_open} day(s)</Muted>
      {r.details ? <P>{r.details}</P> : null}
      {r.photo_url ? <Thumb url={r.photo_url} style={{ marginVertical: 6 }} /> : null}
      {r.owner_note ? <Muted>Notes: {r.owner_note}</Muted> : null}
      {r.status === 'FIXED' ? <Muted>Waiting for the in-charge to confirm it is fixed.</Muted> : null}
      {canMove ? (
        <>
          <Field label="Note to the in-charge (optional)" value={note} onChangeText={setNote} autoCapitalize="sentences" placeholder="e.g. Plumber coming Monday" />
          <View style={{ flexDirection: 'row', gap: 8, flexWrap: 'wrap' }}>
            {r.status === 'OPEN' ? <Button small kind="light" title="Seen" onPress={() => move('ACKNOWLEDGED')} loading={busy} style={{ flex: 1 }} /> : null}
            {r.status !== 'IN_PROGRESS' ? <Button small kind="light" title="Working on it" onPress={() => move('IN_PROGRESS')} loading={busy} style={{ flex: 1 }} /> : null}
          </View>
          <PhotoField label="Photo after repair (optional)" value={photo} onChange={setPhoto} category="REPAIR_PHOTO" />
          <Button small kind="green" title="Mark as fixed" onPress={() => move('FIXED')} loading={busy} />
        </>
      ) : null}
    </Card>
  );
}
