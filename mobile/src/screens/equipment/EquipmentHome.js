import React, { useState } from 'react';
import { Alert, View } from 'react-native';
import { get, post, put } from '../../api/client';
import { useApp } from '../../context';
import {
  Badge, Banner, Button, Card, Choice, Field, FormModal, H2, LoadState, Muted, P, Row, Screen, Tabs, Thumb, confirm, money, useLoad,
} from '../../ui/kit';
import { PhotoField } from '../../ui/photo';

const TYPES = ['Forklift', 'Reach Stacker', 'Mobile Crane', 'Pallet Jack', 'Excavator', 'JCB / Backhoe', 'Loader'];

export default function EquipmentHome() {
  const { t } = useApp();
  const fleet = useLoad(() => get('/api/equipment/my-fleet'));
  return (
    <Tabs tabs={[
      { key: 'jobs', label: t('rentals'), render: () => <JobsTab fleet={fleet} /> },
      { key: 'machines', label: t('machines'), render: () => <MachinesTab fleet={fleet} /> },
      { key: 'operators', label: t('operators'), render: () => <OperatorsTab fleet={fleet} /> },
      { key: 'more', label: t('more'), render: () => <EqMore /> },
    ]} />
  );
}

function JobsTab({ fleet }) {
  const [assign, setAssign] = useState(null);
  const [settle, setSettle] = useState(false);
  const d = fleet.data || {};
  const jobs = d.jobs || [];
  const ops = d.operators || [];
  const owed = jobs.filter((j) => !j.commission_settled && ['COMPLETED', 'IN_PROGRESS', 'CONFIRMED'].includes(String(j.status).toUpperCase()))
    .reduce((s, j) => s + Number(j.platform_fee_npr || 0), 0);

  async function setStatus(j, st) {
    if (!(await confirm('Update job?', `Mark ${j.job_ref} as ${st.replace('_', ' ')}?`))) return;
    try {
      const r = await post(`/api/equipment/jobs/${j.id}/status`, undefined, { status_str: st });
      Alert.alert('Updated', r.message);
      fleet.reload();
    } catch (e) { Alert.alert('Could not update', e.message); }
  }

  return (
    <Screen onRefresh={fleet.reload} refreshing={fleet.loading}>
      {owed > 0 && (
        <Card>
          <P>KTM-WDC commission due (cash jobs): <P style={{ fontWeight: '900' }}>{money(owed)}</P></P>
          <Button small kind="amber" title="I have paid the commission" onPress={() => setSettle(true)} />
        </Card>
      )}
      <LoadState q={fleet} empty={!jobs.length} emptyText="No rental jobs yet." />
      {jobs.map((j) => {
        const st = String(j.status).toUpperCase();
        return (
          <Card key={j.id}>
            <View style={{ flexDirection: 'row', justifyContent: 'space-between' }}>
              <P style={{ fontWeight: '800' }}>{j.job_ref}</P>
              <Badge text={j.status} />
            </View>
            <Muted>{j.equipment_model} · {j.site_address}</Muted>
            <Row label="Duration" value={`${j.duration_units} × ${j.duration_type}`} />
            <Row label="Rental (excl. VAT)" value={money(j.base_cost_npr)} />
            <Row label="KTM-WDC fee" value={money(j.platform_fee_npr)} />
            <Row label="Operator" value={j.operator_name || 'Not assigned'} />
            <View style={{ flexDirection: 'row', flexWrap: 'wrap', gap: 8 }}>
              {['CONFIRMED', 'IN_PROGRESS'].includes(st) && <Button small kind="light" title="Assign operator" onPress={() => setAssign(j)} />}
              {st === 'CONFIRMED' && <Button small title="Start" onPress={() => setStatus(j, 'IN_PROGRESS')} />}
              {st === 'IN_PROGRESS' && <Button small kind="green" title="Completed" onPress={() => setStatus(j, 'COMPLETED')} />}
            </View>
          </Card>
        );
      })}
      <FormModal
        visible={!!assign}
        title={`Assign operator — ${assign ? assign.job_ref : ''}`}
        note={ops.map((o) => `${o.id}: ${o.full_name} (${o.phone_number})`).join('\n') || 'Add operators in the Operators tab first.'}
        fields={[{ key: 'op', label: 'Operator number from the list above', keyboardType: 'number-pad' }]}
        submitLabel="Assign"
        onClose={() => setAssign(null)}
        onSubmit={async (v) => {
          const r = await post(`/api/equipment/jobs/${assign.id}/assign-operator`, { operator_id: parseInt(v.op, 10) });
          Alert.alert('Assigned', r.message || 'Operator assigned.');
          setAssign(null);
          fleet.reload();
        }}
      />
      <FormModal
        visible={settle}
        title="Commission payment"
        note={`Pay ${money(owed)} to KTM-WDC's bank account, then type the bank reference. KTM-WDC checks it.`}
        fields={[{ key: 'ref', label: 'Bank transfer reference', autoCapitalize: 'characters' }]}
        submitLabel="Submit"
        onClose={() => setSettle(false)}
        onSubmit={async (v) => {
          if (String(v.ref || '').trim().length < 4) throw new Error('Enter the bank reference.');
          const r = await post('/api/equipment/commission/settle', undefined, { payment_ref: v.ref.trim(), payment_method: 'BANK_TRANSFER' });
          Alert.alert('Submitted', r.message);
          setSettle(false);
          fleet.reload();
        }}
      />
    </Screen>
  );
}

function MachinesTab({ fleet }) {
  const { push, session } = useApp();
  const list = (fleet.data && fleet.data.equipment) || [];
  return (
    <Screen onRefresh={fleet.reload} refreshing={fleet.loading}>
      {session.user.kyc_status !== 'VERIFIED' && <Banner kind="warn">Complete your KYC so KTM-WDC can approve your machines.</Banner>}
      <Button kind="amber" title="+ Add a machine" onPress={() => push('NewMachine', { title: 'Add a machine', onCreated: fleet.reload })} style={{ marginBottom: 12 }} />
      <LoadState q={fleet} empty={!list.length} emptyText="No machines yet." />
      {list.map((m) => (
        <Card key={m.id}>
          <Thumb url={m.photo_url} style={{ marginBottom: 8, height: 120 }} />
          <View style={{ flexDirection: 'row', justifyContent: 'space-between' }}>
            <P style={{ fontWeight: '800', flex: 1 }}>{m.model_name}</P>
            <Badge text={m.is_approved ? (m.is_available ? 'AVAILABLE' : 'IN_PROGRESS') : 'UNDER_REVIEW'} />
          </View>
          <Muted>{m.equipment_type} · {m.capacity_ton} ton · {m.registration_no || ''}</Muted>
          <Row label="Day / month" value={`${money(m.daily_rate_npr)} / ${money(m.monthly_rate_npr)}`} />
          <Button small kind="light" title="Edit rates / availability" onPress={() => push('EditMachine', { title: m.model_name, machine: m, onDone: fleet.reload })} />
        </Card>
      ))}
    </Screen>
  );
}

function OperatorsTab({ fleet }) {
  const [adding, setAdding] = useState(false);
  const [resetFor, setResetFor] = useState(null);
  const list = (fleet.data && fleet.data.operators) || [];
  return (
    <Screen onRefresh={fleet.reload} refreshing={fleet.loading}>
      <Button kind="amber" title="+ Add an operator" onPress={() => setAdding(true)} style={{ marginBottom: 12 }} />
      <Muted style={{ marginBottom: 10 }}>Operators sign in to the KTM-WDC Ops app with their mobile number + PIN.</Muted>
      <LoadState q={fleet} empty={!list.length} emptyText="No operators yet." />
      {list.map((o) => (
        <Card key={o.id}>
          <P style={{ fontWeight: '800' }}>{o.full_name}</P>
          <Row label="Mobile" value={o.phone_number} />
          <Row label="Machine" value={o.assigned_equipment_name || 'Not assigned'} />
          <Row label="Licence / cert." value={o.certification_no} />
          <Button small kind="light" title="Set new PIN" onPress={() => setResetFor(o)} />
        </Card>
      ))}
      <FormModal
        visible={adding}
        title="Add operator"
        fields={[
          { key: 'full_name', label: 'Full name', autoCapitalize: 'words' },
          { key: 'phone_number', label: 'Mobile number', keyboardType: 'phone-pad' },
          { key: 'certification_no', label: 'Licence / certificate no. (optional)', autoCapitalize: 'characters' },
          { key: 'login_pin', label: 'App PIN (4-6 digits)', keyboardType: 'number-pad' },
        ]}
        submitLabel="Add"
        onClose={() => setAdding(false)}
        onSubmit={async (v) => {
          const r = await post('/api/equipment/operators', {
            full_name: v.full_name.trim(), phone_number: v.phone_number.trim(),
            certification_no: v.certification_no.trim() || undefined, login_pin: v.login_pin.trim(),
          });
          Alert.alert('Added', r.message || 'Operator added. Share the PIN with them.');
          setAdding(false);
          fleet.reload();
        }}
      />
      <FormModal
        visible={!!resetFor}
        title={`New PIN for ${resetFor ? resetFor.full_name : ''}`}
        fields={[{ key: 'pin', label: 'New PIN (4-6 digits)', keyboardType: 'number-pad' }]}
        submitLabel="Save"
        onClose={() => setResetFor(null)}
        onSubmit={async (v) => {
          const r = await post(`/api/equipment/operators/${resetFor.id}/reset-pin`, { new_pin: v.pin.trim() });
          Alert.alert('Saved', r.message || 'PIN changed.');
          setResetFor(null);
        }}
      />
    </Screen>
  );
}

function EqMore() {
  const { push, t } = useApp();
  return (
    <Screen>
      <Button kind="amber" title="My earnings" onPress={() => push('EquipmentEarnings', { title: 'My earnings' })} />
      <Button kind="light" title="Business type (operators)" onPress={() => push('OperatorType', { title: 'Business type' })} style={{ marginTop: 10 }} />
      <Button kind="light" title={t('kyc')} onPress={() => push('Kyc', { title: t('kyc') })} style={{ marginTop: 10 }} />
      <Button kind="light" title={t('notifications')} onPress={() => push('Notifications', { title: t('notifications') })} style={{ marginTop: 10 }} />
      <Button kind="light" title={t('profile')} onPress={() => push('Profile', { title: t('profile') })} style={{ marginTop: 10 }} />
    </Screen>
  );
}

export function NewMachine({ onCreated }) {
  const { pop } = useApp();
  const [f, setF] = useState({
    equipment_type: 'Forklift', model_name: '', registration_no: '', capacity_ton: '', hourly_rate_npr: '', daily_rate_npr: '',
    monthly_rate_npr: '', operator_included: true, location_city: 'Kathmandu', photo_url: '',
  });
  const [busy, setBusy] = useState(false);
  const set = (k) => (v) => setF((c) => ({ ...c, [k]: v }));
  const n = (v) => { const x = parseFloat(String(v || '').replace(/,/g, '')); return Number.isFinite(x) ? x : undefined; };

  async function submit() {
    if (f.model_name.trim().length < 2 || !n(f.capacity_ton) || !n(f.daily_rate_npr) || !n(f.monthly_rate_npr)) {
      return Alert.alert('Missing details', 'Fill in model, capacity, daily and monthly rate.');
    }
    setBusy(true);
    try {
      const d = await post('/api/equipment/register', {
        ...f, capacity_ton: n(f.capacity_ton), hourly_rate_npr: n(f.hourly_rate_npr), daily_rate_npr: n(f.daily_rate_npr),
        monthly_rate_npr: n(f.monthly_rate_npr), photo_url: f.photo_url || undefined, registration_no: f.registration_no || undefined,
      });
      Alert.alert('Submitted', d.message || 'KTM-WDC will review your machine.');
      if (onCreated) onCreated();
      pop();
    } catch (e) {
      Alert.alert('Could not add', e.message);
    } finally {
      setBusy(false);
    }
  }

  return (
    <Screen>
      <Card>
        <Choice label="Machine type" value={f.equipment_type} onChange={set('equipment_type')} options={TYPES} />
        <Field label="Model *" value={f.model_name} onChangeText={set('model_name')} placeholder="e.g. JCB 3DX" />
        <Field label="Registration no." value={f.registration_no} onChangeText={set('registration_no')} autoCapitalize="characters" />
        <Field label="Capacity (ton) *" value={f.capacity_ton} onChangeText={set('capacity_ton')} keyboardType="numeric" />
        <Field label="City" value={f.location_city} onChangeText={set('location_city')} autoCapitalize="words" />
      </Card>
      <Card>
        <H2>Rates (before VAT)</H2>
        <Field label="Per hour (Rs.)" value={f.hourly_rate_npr} onChangeText={set('hourly_rate_npr')} keyboardType="numeric" />
        <Field label="Per day (Rs.) *" value={f.daily_rate_npr} onChangeText={set('daily_rate_npr')} keyboardType="numeric" />
        <Field label="Per month (Rs.) *" value={f.monthly_rate_npr} onChangeText={set('monthly_rate_npr')} keyboardType="numeric" />
        <Choice label="Operator included?" value={f.operator_included} onChange={set('operator_included')} options={[{ value: true, label: 'Yes' }, { value: false, label: 'No' }]} />
        <Muted>KTM-WDC keeps 10% of the rental as its fee.</Muted>
      </Card>
      <Card>
        <PhotoField label="Machine photo" value={f.photo_url} onChange={set('photo_url')} category="EQUIPMENT_PHOTO" />
      </Card>
      <Button title="Submit machine" onPress={submit} loading={busy} />
    </Screen>
  );
}
