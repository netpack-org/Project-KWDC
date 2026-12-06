import React, { useState } from 'react';
import { Alert, View } from 'react-native';
import { get, post, put } from '../../api/client';
import { useApp } from '../../context';
import { Badge, Banner, Button, Card, Choice, Field, H2, LoadState, Muted, P, Row, Screen, Section, money, useLoad } from '../../ui/kit';
import { PhotoField } from '../../ui/photo';

const num = (v) => { const n = parseFloat(String(v || '').replace(/,/g, '')); return Number.isFinite(n) ? n : undefined; };

/* E1: independent operator (owner drives) vs company with hired operators */
export function OperatorType() {
  const q = useLoad(() => get('/api/equipment/operator-profile'));
  const [busy, setBusy] = useState(false);
  const cur = q.data && q.data.operator_type;
  async function choose(mode) {
    setBusy(true);
    try {
      const d = await post('/api/equipment/operator-type', { operator_type: mode });
      Alert.alert('Saved', d.message);
      q.reload();
    } catch (e) { Alert.alert('Could not save', e.message); } finally { setBusy(false); }
  }
  return (
    <Screen onRefresh={q.reload} refreshing={q.loading}>
      <LoadState q={q} />
      <Card>
        <H2>I run my machines as…</H2>
        <Choice value={cur} onChange={choose} options={[
          { value: 'INDEPENDENT_OPERATOR', label: 'Independent (I / my operators pick jobs)' },
          { value: 'COMMERCIAL_FLEET', label: 'Company (I assign every job)' },
        ]} />
        <Muted>Independent: your operators can take open jobs for their machine type from the Ops app.</Muted>
        <Muted style={{ marginTop: 6 }}>Company: only you assign jobs to operators.</Muted>
        {busy ? <Muted>Saving…</Muted> : null}
      </Card>
    </Screen>
  );
}

/* E2 */
export function EditMachine({ machine: m, onDone }) {
  const { pop } = useApp();
  const [f, setF] = useState({
    hourly: String(m.hourly_rate_npr || ''), daily: String(m.daily_rate_npr || ''), monthly: String(m.monthly_rate_npr || ''),
    city: m.location_city || '', photo: m.photo_url || null, available: m.is_available !== false, operator: m.operator_included !== false,
  });
  const [busy, setBusy] = useState(false);
  const set = (k) => (v) => setF((c) => ({ ...c, [k]: v }));
  async function save() {
    setBusy(true);
    try {
      const d = await put(`/api/equipment/${m.id}/owner-edit`, {
        hourly_rate_npr: num(f.hourly), daily_rate_npr: num(f.daily), monthly_rate_npr: num(f.monthly),
        location_city: f.city.trim() || undefined, photo_url: f.photo || '', is_available: f.available, operator_included: f.operator,
      });
      Alert.alert('Saved', d.message);
      if (onDone) onDone();
      pop();
    } catch (e) { Alert.alert('Could not save', e.message); } finally { setBusy(false); }
  }
  return (
    <Screen>
      <Card>
        <H2>{m.model_name}</H2>
        <Choice label="Can clients book it now?" value={f.available} onChange={set('available')} options={[{ value: true, label: 'Available' }, { value: false, label: 'Not available (repair / busy)' }]} />
        <Choice label="Operator" value={f.operator} onChange={set('operator')} options={[{ value: true, label: 'Included' }, { value: false, label: 'Not included' }]} />
        <Field label="Rate per hour (Rs.)" value={f.hourly} onChangeText={set('hourly')} keyboardType="numeric" />
        <Field label="Rate per day (Rs.)" value={f.daily} onChangeText={set('daily')} keyboardType="numeric" />
        <Field label="Rate per month (Rs.)" value={f.monthly} onChangeText={set('monthly')} keyboardType="numeric" />
        <Field label="City" value={f.city} onChangeText={set('city')} autoCapitalize="words" />
        <PhotoField label="Photo" value={f.photo} onChange={set('photo')} category="EQUIPMENT_PHOTO" />
        <Muted style={{ marginBottom: 6 }}>Jobs already booked keep their old price.</Muted>
        <Button title="Save" onPress={save} loading={busy} />
      </Card>
    </Screen>
  );
}

/* E3 */
export function EquipmentEarnings() {
  const q = useLoad(() => get('/api/equipment/my-fleet'));
  const s = (q.data && q.data.summary) || {};
  const jobs = ((q.data && q.data.jobs) || []).filter((j) => ['COMPLETED', 'IN_PROGRESS', 'CONFIRMED'].includes(String(j.status).toUpperCase()));
  return (
    <Screen onRefresh={q.reload} refreshing={q.loading}>
      <LoadState q={q} />
      <Card>
        <Row label="Total rental income" value={money(s.gross_revenue_npr)} />
        <Row label="KTM-WDC fee (10%)" value={money(s.platform_fee_npr)} />
        <Row label="Fee you still owe" value={money(s.commission_due_to_kwdc_npr)} />
        <Row label="You keep" value={money(s.net_payout_npr)} strong />
      </Card>
      {Number(s.commission_due_to_kwdc_npr) > 0 ? <Banner kind="warn">After paying KTM-WDC, tap “I have paid the commission” in the Rentals tab.</Banner> : null}
      <Section title="Jobs">
        {jobs.length ? jobs.map((j) => (
          <Card key={j.id}>
            <View style={{ flexDirection: 'row', justifyContent: 'space-between' }}>
              <P style={{ fontWeight: '800' }}>{j.job_ref}</P>
              <Badge text={j.status} />
            </View>
            <Muted>{j.equipment_model} · {j.start_date || ''}</Muted>
            <Row label="Rental" value={money(j.base_cost_npr)} />
            <Row label="KTM-WDC fee" value={`${money(j.platform_fee_npr)}${j.commission_settled ? ' (paid)' : ''}`} />
          </Card>
        )) : <Muted>No jobs yet.</Muted>}
      </Section>
    </Screen>
  );
}
