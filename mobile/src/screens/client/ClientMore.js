import React, { useState } from 'react';
import { Alert, Share, View } from 'react-native';
import { del, get, post } from '../../api/client';
import { useApp } from '../../context';
import {
  Badge, Banner, Button, Card, Choice, Field, H2, LoadState, Muted, MultiChoice, P, Row, Screen, Section, money, useLoad,
} from '../../ui/kit';
import { DateField, dateProblem, today } from '../../ui/dates';
import { LeaseLength, pickOf } from '../../ui/lease';
import { PhotoField } from '../../ui/photo';
import { UNIT_LABEL, UNIT_QUESTION, spaceText } from '../../ui/space';

export const FACILITIES = [
  '24/7 Security', 'CCTV Surveillance', 'Loading Dock', 'Forklift', 'Pallet Jacks', 'Racking System', 'Fire Protection',
  'Sprinkler System', 'Generator Backup', 'High Speed Internet', 'Office Space', 'Climate Control', 'Parking Area',
  'Fenced Premises', 'Security Guard',
];

const num = (v) => { const n = parseFloat(String(v || '').replace(/,/g, '')); return Number.isFinite(n) ? n : undefined; };

/* ---------------- C4: storage contract ---------------- */
export function Contract({ bookingId }) {
  const q = useLoad(() => get(`/api/warehouses/bookings/${bookingId}/contract`));
  const c = q.data || {};
  return (
    <Screen onRefresh={q.reload} refreshing={q.loading}>
      <LoadState q={q} />
      {c.contract_text ? (
        <Card>
          <H2>{c.contract_number}</H2>
          {c.executed_at ? <Muted style={{ marginBottom: 8 }}>Dated {c.executed_at}</Muted> : null}
          <P style={{ fontSize: 13 }}>{c.contract_text}</P>
          <Button small kind="light" title="Share / save a copy" onPress={() => Share.share({ title: c.contract_number, message: c.contract_text })} />
        </Card>
      ) : null}
    </Screen>
  );
}

/* ---------------- C6: ask KTM-WDC to find space ---------------- */
export function FindSpace() {
  const q = useLoad(() => get('/api/warehouses/schedule-requests'));
  const [open, setOpen] = useState(false);
  const [f, setF] = useState({ lease_unit: 'AREA', required_sqft: '', location_preference: '', preferred_start_date: '', goods_type: '', special_needs: [], notes: '' });
  const [time, setTime] = useState({ type: 'MONTHLY', value: 3 });
  const [busy, setBusy] = useState(false);
  const set = (k) => (v) => setF((cur) => ({ ...cur, [k]: v }));
  const list = Array.isArray(q.data) ? q.data : (q.data && q.data.requests) || [];
  const byArea = f.lease_unit === 'AREA';

  async function submit() {
    if (!num(f.required_sqft) || f.location_preference.trim().length < 2 || f.goods_type.trim().length < 2) {
      return Alert.alert('Missing', 'Enter the space size, area and type of goods.');
    }
    const t = pickOf(time), other = t.type === 'OTHER';
    if (other && !(t.text || '').trim()) return Alert.alert('Please specify', 'Please write how long you need it.');
    const wrong = dateProblem(f.preferred_start_date, { min: today() });
    if (wrong) return Alert.alert('Start date', wrong);
    setBusy(true);
    try {
      const d = await post('/api/warehouses/schedule-requests', {
        ...f, required_sqft: byArea ? num(f.required_sqft) : undefined, unit_count: byArea ? undefined : parseInt(num(f.required_sqft), 10), duration_type: other ? 'YEARLY' : t.type, duration_value: other ? 3 : t.value,
        preferred_start_date: f.preferred_start_date || undefined, notes: [other ? `Length wanted: ${t.text.trim()}. Please contact me.` : '', f.notes.trim()].filter(Boolean).join(' ') || undefined,
      });
      Alert.alert('Sent', d.message || 'KTM-WDC will look for space for you.');
      setOpen(false);
      q.reload();
    } catch (e) { Alert.alert('Could not send', e.message); } finally { setBusy(false); }
  }

  return (
    <Screen onRefresh={q.reload} refreshing={q.loading}>
      <Muted style={{ marginBottom: 10 }}>Can't find the right space? Tell us what you need and the KTM-WDC team will find it for you.</Muted>
      {!open ? <Button kind="amber" title="+ Ask KTM-WDC to find space" onPress={() => setOpen(true)} style={{ marginBottom: 12 }} /> : (
        <Card>
          <Choice label="What do you want to lease?" value={f.lease_unit} onChange={set('lease_unit')} options={['AREA', 'PLACE', 'BAY'].map((u) => ({ value: u, label: UNIT_LABEL[u] }))} />
          <Field label={UNIT_QUESTION[f.lease_unit]} value={f.required_sqft} onChangeText={set('required_sqft')} keyboardType="numeric" />
          <Field label="Area you prefer *" value={f.location_preference} onChangeText={set('location_preference')} autoCapitalize="words" placeholder="e.g. Balaju, Bhaktapur" />
          <Field label="Type of goods *" value={f.goods_type} onChangeText={set('goods_type')} autoCapitalize="sentences" />
          <LeaseLength value={time} onChange={setTime} />
          <DateField label="Start date (optional)" value={f.preferred_start_date} onChange={set('preferred_start_date')} min="today" />
          <MultiChoice label="Special needs" value={f.special_needs} onChange={set('special_needs')} options={FACILITIES} />
          <Field label="Notes" value={f.notes} onChangeText={set('notes')} multiline />
          <View style={{ flexDirection: 'row', gap: 8 }}>
            <Button kind="light" title="Cancel" onPress={() => setOpen(false)} style={{ flex: 1 }} />
            <Button title="Send request" onPress={submit} loading={busy} style={{ flex: 1 }} />
          </View>
        </Card>
      )}
      <LoadState q={q} empty={!list.length} emptyText="No space requests yet." />
      {list.map((r) => (
        <Card key={r.id}>
          <View style={{ flexDirection: 'row', justifyContent: 'space-between' }}>
            <P style={{ fontWeight: '800' }}>{spaceText(r)} · {r.location_preference}</P>
            <Badge text={r.status} />
          </View>
          <Muted>{r.goods_type} · {r.duration_value} × {String(r.duration_type).toLowerCase()}</Muted>
          {r.matched_warehouse_title ? <Banner kind="ok">Matched: {r.matched_warehouse_title}</Banner> : null}
        </Card>
      ))}
    </Screen>
  );
}

/* ---------------- C7: saved addresses ---------------- */
export function SavedAddresses() {
  const q = useLoad(() => get('/api/warehouses/saved-addresses'));
  const [f, setF] = useState(null);
  const list = q.data || [];
  const set = (k) => (v) => setF((cur) => ({ ...cur, [k]: v }));

  async function save() {
    if (!f.label.trim() || !f.address.trim() || !f.contact_name.trim() || !f.contact_phone.trim()) {
      return Alert.alert('Missing', 'Fill in all four boxes.');
    }
    try {
      await post('/api/warehouses/saved-addresses', f);
      setF(null);
      q.reload();
    } catch (e) { Alert.alert('Could not save', e.message); }
  }
  async function remove(a) {
    try { await del(`/api/warehouses/saved-addresses/${a.id}`); q.reload(); } catch (e) { Alert.alert('Could not delete', e.message); }
  }

  return (
    <Screen onRefresh={q.reload} refreshing={q.loading}>
      <Muted style={{ marginBottom: 10 }}>Save pickup and delivery places you use often. They appear when you book trucks.</Muted>
      {!f ? <Button kind="amber" title="+ Add address" onPress={() => setF({ label: '', address: '', contact_name: '', contact_phone: '' })} style={{ marginBottom: 12 }} /> : (
        <Card>
          <Field label="Name for this place" value={f.label} onChangeText={set('label')} autoCapitalize="words" placeholder="e.g. Kalimati shop" />
          <Field label="Address" value={f.address} onChangeText={set('address')} autoCapitalize="sentences" />
          <Field label="Contact person" value={f.contact_name} onChangeText={set('contact_name')} autoCapitalize="words" />
          <Field label="Contact phone" value={f.contact_phone} onChangeText={set('contact_phone')} keyboardType="phone-pad" />
          <View style={{ flexDirection: 'row', gap: 8 }}>
            <Button kind="light" title="Cancel" onPress={() => setF(null)} style={{ flex: 1 }} />
            <Button title="Save" onPress={save} style={{ flex: 1 }} />
          </View>
        </Card>
      )}
      <LoadState q={q} empty={!list.length} emptyText="No saved addresses yet." />
      {list.map((a) => (
        <Card key={a.id}>
          <P style={{ fontWeight: '800' }}>{a.label}</P>
          <Muted>{a.address}</Muted>
          <Muted>{a.contact_name} · {a.contact_phone}</Muted>
          <Button small kind="ghost" title="Delete" onPress={() => Alert.alert('Delete?', a.label, [{ text: 'No' }, { text: 'Delete', style: 'destructive', onPress: () => remove(a) }])} />
        </Card>
      ))}
    </Screen>
  );
}

/* ---------------- C10: ask for extra facilities at a leased warehouse ---------------- */
export function FeatureRequests({ bookingId }) {
  const q = useLoad(() => get('/api/warehouses/feature-requests'));
  const bookings = useLoad(() => get('/api/warehouses/my-bookings'));
  const leased = (Array.isArray(bookings.data) ? bookings.data : []).filter((b) => String(b.status).toUpperCase() === 'ACTIVE_LEASED');
  const [f, setF] = useState(null);
  const list = Array.isArray(q.data) ? q.data : [];
  const [opened, setOpened] = useState(false);
  if (bookingId && !opened && !f && leased.some((b) => b.id === bookingId)) {
    setOpened(true);
    setF({ booking_id: bookingId, features: [], notes: '' });
  }
  // Leave out what the chosen warehouse already has and what is already asked for.
  const chosen = f ? leased.find((x) => x.id === f.booking_id) : null;
  const skip = new Set();
  if (chosen) {
    (chosen.features || []).forEach((x) => skip.add(String(x).toLowerCase()));
    list.filter((r) => r.booking_id === chosen.id && !['REJECTED', 'CANCELLED'].includes(r.status))
      .forEach((r) => (r.requested_features || []).forEach((x) => skip.add(String(x).toLowerCase())));
  }
  const options = FACILITIES.filter((x) => !skip.has(x.toLowerCase()));

  async function submit() {
    if (!f.features.length) return Alert.alert('Choose', 'Pick at least one facility.');
    const b = leased.find((x) => x.id === f.booking_id);
    try {
      const d = await post('/api/warehouses/feature-requests', { warehouse_id: b.warehouse_id, booking_id: b.id, requested_features: f.features, notes: f.notes.trim() || undefined });
      Alert.alert('Sent', d.message || 'KTM-WDC will reply with the cost.');
      setF(null);
      q.reload();
    } catch (e) { Alert.alert('Could not send', e.message); }
  }

  return (
    <Screen onRefresh={q.reload} refreshing={q.loading}>
      <Muted style={{ marginBottom: 10 }}>Need CCTV, a forklift or racks at your rented space? Ask here. KTM-WDC tells you any extra cost first.</Muted>
      {!f && leased.length ? <Button kind="amber" title="+ Request a facility" onPress={() => setF({ booking_id: leased[0].id, features: [], notes: '' })} style={{ marginBottom: 12 }} /> : null}
      {!leased.length && !bookings.loading ? <Banner kind="info">You can request facilities once a lease is active.</Banner> : null}
      {f ? (
        <Card>
          <Choice label="Warehouse" value={f.booking_id} onChange={(v) => setF({ ...f, booking_id: v, features: [] })} options={leased.map((b) => ({ value: b.id, label: b.warehouse_title || `Booking ${b.id}` }))} />
          {chosen && (chosen.features || []).length ? <Muted style={{ marginBottom: 6 }}>Already there: {chosen.features.join(', ')}</Muted> : null}
          {options.length
            ? <MultiChoice label="Facilities" value={f.features} onChange={(v) => setF({ ...f, features: v })} options={options} />
            : <Banner kind="info">This warehouse already has every listed facility, or you asked for it already. Write anything else in Notes.</Banner>}
          <Field label="Notes" value={f.notes} onChangeText={(v) => setF({ ...f, notes: v })} multiline />
          <View style={{ flexDirection: 'row', gap: 8 }}>
            <Button kind="light" title="Cancel" onPress={() => setF(null)} style={{ flex: 1 }} />
            <Button title="Send" onPress={submit} style={{ flex: 1 }} />
          </View>
        </Card>
      ) : null}
      <LoadState q={q} empty={!list.length} emptyText="No facility requests yet." />
      {list.map((r) => (
        <Card key={r.id}>
          <View style={{ flexDirection: 'row', justifyContent: 'space-between' }}>
            <P style={{ fontWeight: '800', flex: 1 }}>{r.warehouse_title}</P>
            <Badge text={r.status} />
          </View>
          <Muted>{(r.requested_features || []).join(', ')}</Muted>
          {Number(r.estimated_addon_charge_npr) > 0 ? <Row label="Extra cost" value={money(r.estimated_addon_charge_npr)} strong /> : null}
          {r.admin_notes ? <Muted>KTM-WDC: {r.admin_notes}</Muted> : null}
        </Card>
      ))}
    </Screen>
  );
}

/* ---------------- C3: extend booking / add or reduce space ---------------- */
export function ChangeBooking({ booking: b, onDone }) {
  const { pop } = useApp();
  const unit = b.lease_unit || 'AREA';
  const byArea = unit === 'AREA';
  const [action, setAction] = useState('RENEW');
  const [f, setF] = useState({ time: { type: 'MONTHLY', value: 3 }, sqft: '' });
  const [busy, setBusy] = useState(false);

  async function submit() {
    setBusy(true);
    try {
      const body = action === 'RENEW'
        ? { action, extra_duration_value: pickOf(f.time).value, duration_type: pickOf(f.time).type }
        : byArea ? { action, delta_sqft: num(f.sqft) || 0 } : { action, delta_units: parseInt(num(f.sqft), 10) || 0 };
      if (action !== 'RENEW' && !(body.delta_sqft > 0 || body.delta_units > 0)) throw new Error('Enter how many.');
      const d = await post(`/api/warehouses/bookings/${b.id}/modify`, body);
      Alert.alert('Done', d.message || 'Your lease was changed.');
      if (onDone) onDone();
      pop();
    } catch (e) { Alert.alert('Could not change', e.message); } finally { setBusy(false); }
  }

  return (
    <Screen>
      <Card>
        <H2>{b.warehouse_title || `Booking #${b.id}`}</H2>
        <Row label="Space now" value={spaceText(b)} />
        <Row label="Lease ends" value={b.lease_end_date || '-'} />
      </Card>
      <Card>
        <Choice label="What do you want?" value={action} onChange={setAction} options={[
          { value: 'RENEW', label: 'Extend the lease' },
          ...(unit === 'BUILDING' || b.can_change_size === false ? [] : [{ value: 'EXPAND', label: 'Add more space' }, { value: 'DOWNSIZE', label: 'Use less space' }]),
        ]} />
        {action === 'RENEW' ? (
          <View>
            <LeaseLength label="Extend by" value={f.time} onChange={(v) => setF({ ...f, time: v })} noOther />
          </View>
        ) : (
          <Field label={byArea ? 'How many sq.ft?' : UNIT_QUESTION[unit]} value={f.sqft} onChangeText={(v) => setF({ ...f, sqft: v })} keyboardType="numeric" />
        )}
        <Muted style={{ marginBottom: 6 }}>The lease changes at once. New space is added to your monthly bill.</Muted>
        <Button title="Change my lease" onPress={submit} loading={busy} />
      </Card>
    </Screen>
  );
}

/* ---------------- C5: insurance claim ---------------- */
export function InsuranceClaim({ policy: p, onDone }) {
  const { pop } = useApp();
  const claims = useLoad(() => get('/api/insurance/my-claims'));
  const mine = (claims.data || []).filter((c) => c.policy_id === p.id);
  const [f, setF] = useState({ incident_type: 'WATER_DAMAGE', incident_date: today(), claim_amount_npr: '', description: '', evidence_photo_url: null });
  const [busy, setBusy] = useState(false);


  async function submit() {
    if (!num(f.claim_amount_npr) || f.description.trim().length < 5) return Alert.alert('Missing', 'Enter the amount and what happened.');
    const wrong = f.incident_date ? dateProblem(f.incident_date, { max: today() }) : 'Write the date like 2027-01-31.';
    if (wrong) return Alert.alert('Date', wrong);
    setBusy(true);
    try {
      const d = await post(`/api/insurance/${p.id}/claim`, { ...f, claim_amount_npr: num(f.claim_amount_npr), description: f.description.trim() });
      Alert.alert('Claim sent', d.message || 'KTM-WDC will send a surveyor.');
      if (onDone) onDone();
      pop();
    } catch (e) { Alert.alert('Could not send', e.message); } finally { setBusy(false); }
  }

  return (
    <Screen onRefresh={claims.reload} refreshing={claims.loading}>
      <Card>
        <H2>{p.policy_number}</H2>
        <Muted>{p.warehouse_title} · insured {money(p.declared_valuation_npr)}</Muted>
      </Card>
      {mine.length ? (
        <Section title="Earlier claims">
          {mine.map((c) => (
            <Card key={c.id}>
              <View style={{ flexDirection: 'row', justifyContent: 'space-between' }}>
                <P style={{ fontWeight: '800' }}>{c.claim_number || `Claim #${c.id}`}</P>
                <Badge text={c.status} />
              </View>
              <Row label="Asked" value={money(c.claim_amount_npr)} />
              {Number(c.approved_payout_npr) > 0 ? <Row label="Approved" value={money(c.approved_payout_npr)} strong /> : null}
            </Card>
          ))}
        </Section>
      ) : null}
      <Card>
        <H2>New claim</H2>
        <Choice label="What happened?" value={f.incident_type} onChange={(v) => setF({ ...f, incident_type: v })} options={[
          { value: 'WATER_DAMAGE', label: 'Water / flood' }, { value: 'FIRE', label: 'Fire' }, { value: 'THEFT', label: 'Theft' },
          { value: 'EARTHQUAKE', label: 'Earthquake' }, { value: 'OTHER', label: 'Other' },
        ]} />
        <DateField label="Date" value={f.incident_date} onChange={(v) => setF({ ...f, incident_date: v })} max="today" />
        <Field label="Loss amount (Rs.) *" value={f.claim_amount_npr} onChangeText={(v) => setF({ ...f, claim_amount_npr: v })} keyboardType="numeric" />
        <Field label="What happened? *" value={f.description} onChangeText={(v) => setF({ ...f, description: v })} multiline />
        <PhotoField label="Photo of the damage" value={f.evidence_photo_url} onChange={(v) => setF({ ...f, evidence_photo_url: v })} category="INSURANCE" />
        <Button kind="amber" title="Send claim" onPress={submit} loading={busy} />
      </Card>
    </Screen>
  );
}
