import React, { useState } from 'react';
import { Alert, Share, View } from 'react-native';
import { get, post } from '../../api/client';
import { useApp } from '../../context';
import { Badge, Banner, Button, Card, Choice, Field, H2, LoadState, Muted, P, Row, Screen, Section, money, useLoad } from '../../ui/kit';

const num = (v) => { const n = parseFloat(String(v || '').replace(/,/g, '')); return Number.isFinite(n) ? n : undefined; };

/* O1–O4 for one listing */
export function ManageListing({ listing: w, onDone }) {
  const { push, pop } = useApp();
  const [form, setForm] = useState(null); // 'rate' | 'delist' | 'hold'
  const [f, setF] = useState({ rate: String(w.monthly_rate_per_sqft || ''), note: '' });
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
        <Row label="Rate now" value={`${money(w.monthly_rate_per_sqft)} / sq.ft`} />
        <Row label="Occupied" value={`${Math.round(w.occupancy_percent || 0)}%`} />
        {(w.change_requests || []).slice(0, 3).map((c, i) => (
          <Muted key={i}>Request: {String(c.request_type).replace(/_/g, ' ')} — {c.status}</Muted>
        ))}
      </Card>

      {!w.is_approved ? (
        <Button title="Edit listing" onPress={() => push('NewListing', { title: 'Edit listing', listing: w, onCreated: onDone })} />
      ) : (
        <Banner kind="info">This space is approved. Size and rent changes go through KTM-WDC so tenants are protected.</Banner>
      )}

      {w.is_approved ? (
        <View>
          <Button kind="light" title="Ask to change rent" onPress={() => setForm('rate')} style={{ marginTop: 8 }} />
          <Button kind="light" title={onHold ? 'End maintenance pause' : 'Pause for maintenance'} onPress={() => setForm('hold')} style={{ marginTop: 8 }} />
          <Button kind="light" title="Read my contract" onPress={() => push('OwnerContract', { title: 'Owner contract', warehouseId: w.id })} style={{ marginTop: 8 }} />
          <Button kind="ghost" title="Stop listing (15 days notice)" onPress={() => setForm('delist')} style={{ marginTop: 8 }} />
        </View>
      ) : null}

      {form === 'rate' && (
        <Card style={{ marginTop: 10 }}>
          <Field label="New rent per sq.ft (Rs.)" value={f.rate} onChangeText={set('rate')} keyboardType="numeric" />
          <Field label="Reason" value={f.note} onChangeText={set('note')} multiline />
          <Muted style={{ marginBottom: 6 }}>KTM-WDC reviews it. Current tenants keep their agreed rent until renewal.</Muted>
          <Button title="Send request" loading={busy} onPress={() => run(async () => {
            needNote();
            return post(`/api/warehouses/${w.id}/change-request`, { request_type: 'RATE_REVISION', requested_rate_per_sqft: num(f.rate), reason_note: f.note.trim() });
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

/* O5 */
export function FacilityHealth() {
  const q = useLoad(() => get('/api/warehouses/owner-facility-health'));
  const logs = (q.data && q.data.activity_logs) || [];
  const inc = (q.data && q.data.incidents) || [];
  const [tab, setTab] = useState('inc');
  return (
    <Screen onRefresh={q.reload} refreshing={q.loading}>
      <Choice value={tab} onChange={setTab} options={[{ value: 'inc', label: `Problems (${inc.length})` }, { value: 'log', label: `Daily checks (${logs.length})` }]} />
      <LoadState q={q} empty={tab === 'inc' ? !inc.length : !logs.length} emptyText="Nothing reported." />
      {tab === 'inc' ? inc.map((i) => (
        <Card key={i.id}>
          <View style={{ flexDirection: 'row', justifyContent: 'space-between' }}>
            <P style={{ fontWeight: '800', flex: 1 }}>{i.category}</P>
            <Badge text={i.severity} />
          </View>
          <Muted>{i.warehouse_title} · {i.created_at}</Muted>
          <P>{i.description}</P>
          <Muted>Action: {i.action_taken}</Muted>
        </Card>
      )) : logs.map((l) => (
        <Card key={l.id}>
          <P style={{ fontWeight: '800' }}>{l.summary}</P>
          <Muted>{l.warehouse_title} · {String(l.log_type).replace(/_/g, ' ')} · {l.created_at}</Muted>
          {l.detailed_notes ? <Muted>{l.detailed_notes}</Muted> : null}
        </Card>
      ))}
    </Screen>
  );
}
