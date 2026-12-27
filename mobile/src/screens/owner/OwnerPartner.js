import React, { useState } from 'react';
import { Alert, Share, View } from 'react-native';
import { get, post, put } from '../../api/client';
import { useApp } from '../../context';
import { Badge, Button, C, Card, FormModal, H2, LoadState, Muted, MultiChoice, P, Row, Screen, Section, confirm, money, useAction, useLoad } from '../../ui/kit';
import { n } from '../../ui/space';
import { RackMap } from '../ops/InchargeRacks';

/* A partner runs their own building with their own staff: shared zones, staff sign-ins, monthly report. */
export function PartnerHome() {
  const { push } = useApp();
  const q = useLoad(() => get('/api/partner/overview'));
  const { busy, run } = useAction();
  const [form, setForm] = useState(null); // {kind: 'new' | 'sites' | 'pin', staff}
  const [secret, setSecret] = useState(null); // a new password, shown once
  const sites = (q.data && q.data.warehouses) || [];
  const staff = (q.data && q.data.staff) || [];
  const title = (id) => (sites.find((w) => w.id === id) || {}).title || '';

  const change = (fn) => run(async () => { const d = await fn(); q.reload(); return d; });

  async function share(w, z) {
    if (!z.shared && !(await confirm('Share this zone?', 'KTM-WDC can then lease its places to clients. You cannot take it back while a client leases a place in it.'))) return;
    change(() => post(`/api/partner/warehouses/${w.id}/zones/${z.id}/share`, { shared: !z.shared }));
  }
  async function newPassword(s) {
    if (!(await confirm('New password?', `The old password of ${s.full_name} stops working.`))) return;
    run(async () => { const d = await post(`/api/partner/staff/${s.id}/reset-password`); setSecret({ ...d, name: s.full_name }); }, { silent: true });
  }
  async function onOff(s) {
    if (s.is_active && !(await confirm('Switch off?', `${s.full_name} can no longer sign in.`))) return;
    change(() => put(`/api/partner/staff/${s.id}`, { is_active: !s.is_active }));
  }

  return (
    <Screen onRefresh={q.reload} refreshing={q.loading}>
      <Muted style={{ marginBottom: 12 }}>Your staff run these buildings. KTM-WDC finds the clients, sends the bills and pays you. Private zones are seen only by you and your staff.</Muted>
      <LoadState q={q} empty={!sites.length} emptyText="KTM-WDC has not set you as a partner yet." />
      {secret ? (
        <Card style={{ borderColor: C.amber, borderWidth: 2 }}>
          <H2>Sign-in for {secret.name}</H2>
          <Muted>Give this to them now. It is shown only once.</Muted>
          <Row label="Email" value={secret.email} />
          <Row label="Password" value={secret.temporary_password} strong />
          <Muted>This is for the website. For the Ops app they use their mobile number and a PIN: tap “App PIN” next to their name.</Muted>
          <View style={{ flexDirection: 'row', gap: 8 }}>
            <Button small title="Send to them" style={{ flex: 1 }} onPress={() => Share.share({ message: `KTM-WDC sign-in\nhttps://ktmwdc.vercel.app\nEmail: ${secret.email}\nPassword: ${secret.temporary_password}` })} />
            <Button small kind="light" title="Close" style={{ flex: 1 }} onPress={() => setSecret(null)} />
          </View>
        </Card>
      ) : null}

      {sites.length ? (
        <Section title="My buildings">
          {sites.map((w) => (
            <Card key={w.id}>
              <P style={{ fontWeight: '800', fontSize: 16 }}>{w.title}</P>
              <View style={{ flexDirection: 'row', gap: 8, marginBottom: 6 }}>
                {w.uses_bays ? <Button small style={{ flex: 1 }} title="Map" onPress={() => push('PartnerMap', { title: w.title, wid: w.id })} /> : null}
                <Button small kind="light" style={{ flex: 1 }} title="Monthly report" onPress={() => push('PartnerReport', { title: 'Monthly report', warehouse: w })} />
              </View>
              {!w.uses_bays ? <Muted>This building has no racks in the system, so there are no zones. It is leased by floor area.</Muted> : null}
              {w.uses_bays && !w.zones.length ? <Muted>No zones yet. Draw them on the website: Layout & map.</Muted> : null}
              {w.zones.map((z) => (
                <View key={z.id} style={{ borderTopWidth: 1, borderTopColor: C.border, paddingVertical: 10 }}>
                  <View style={{ flexDirection: 'row', justifyContent: 'space-between', gap: 8 }}>
                    <P style={{ fontWeight: '800', flex: 1 }}>{`Zone ${z.code}`}{z.name ? ` · ${z.name}` : ''}</P>
                    <Badge text={z.shared ? 'SHARED' : 'PRIVATE'} />
                  </View>
                  <Muted>{`${n(z.places)} places`}</Muted>
                  <Button small kind="light" title={z.shared ? 'Make private' : 'Share with KTM-WDC'} onPress={() => share(w, z)} disabled={busy} />
                </View>
              ))}
            </Card>
          ))}
        </Section>
      ) : null}

      {sites.length ? (
        <Section title="My staff">
          <Muted style={{ marginBottom: 10 }}>They check goods in and out, put pallets away and count stock, only in the buildings you choose.</Muted>
          <Button kind="amber" title="+ Add a staff member" onPress={() => setForm({ kind: 'new' })} style={{ marginBottom: 12 }} />
          {!staff.length ? <Muted>No staff yet.</Muted> : null}
          {staff.map((s) => (
            <Card key={s.id}>
              <View style={{ flexDirection: 'row', justifyContent: 'space-between' }}>
                <P style={{ fontWeight: '800', flex: 1 }}>{s.full_name}</P>
                <Badge text={s.is_active ? 'ACTIVE' : 'OFF'} />
              </View>
              <Muted>{s.phone_number} · {s.email}</Muted>
              <Row label="Buildings" value={s.warehouse_ids.map(title).join(', ') || '-'} />
              <Row label="App PIN" value={s.has_pin ? '✓' : 'Not set'} />
              <View style={{ flexDirection: 'row', gap: 8 }}>
                <Button small kind="light" style={{ flex: 1 }} title="Buildings" onPress={() => setForm({ kind: 'sites', staff: s })} />
                <Button small kind="light" style={{ flex: 1 }} title="App PIN" onPress={() => setForm({ kind: 'pin', staff: s })} />
              </View>
              <View style={{ flexDirection: 'row', gap: 8 }}>
                <Button small kind="light" style={{ flex: 1 }} title="New password" onPress={() => newPassword(s)} disabled={busy} />
                <Button small kind="light" style={{ flex: 1 }} title={s.is_active ? 'Switch off' : 'Switch on'} onPress={() => onOff(s)} disabled={busy} />
              </View>
            </Card>
          ))}
        </Section>
      ) : null}

      <FormModal
        visible={!!form && form.kind === 'pin'}
        title="App PIN"
        note={form && form.staff ? `${form.staff.full_name} · ${form.staff.phone_number}` : ''}
        fields={[{ key: 'pin', label: 'New PIN (4-6 digits)', keyboardType: 'number-pad', secure: true }]}
        submitLabel="Save"
        onClose={() => setForm(null)}
        onSubmit={async (v) => {
          const d = await post(`/api/partner/staff/${form.staff.id}/pin`, { pin: v.pin.trim() });
          setForm(null);
          Alert.alert('Saved', d.message);
          q.reload();
        }}
      />
      {form && form.kind !== 'pin' ? (
        <StaffForm key={form.staff ? form.staff.id : 'new'} sites={sites} staff={form.staff} onClose={() => setForm(null)}
          onDone={(d, name) => { setForm(null); if (d.temporary_password) setSecret({ ...d, name }); else Alert.alert('Saved', d.message); q.reload(); }} />
      ) : null}
    </Screen>
  );
}

/** New staff member, or (staff given) only their buildings. */
function StaffForm({ sites, staff, onClose, onDone }) {
  const [ids, setIds] = useState(staff ? staff.warehouse_ids : sites.length === 1 ? [sites[0].id] : []);
  return (
    <FormModal
      visible
      title={staff ? 'Buildings' : 'Add a staff member'}
      note={staff ? staff.full_name : 'They get a password for the website and, if you type a PIN, they can use the Ops app at once.'}
      fields={staff ? [] : [
        { key: 'full_name', label: 'Full name', autoCapitalize: 'words' }, { key: 'email', label: 'Email', keyboardType: 'email-address' },
        { key: 'phone_number', label: 'Mobile number', keyboardType: 'phone-pad' }, { key: 'pin', label: 'App PIN (4-6 digits, optional)', keyboardType: 'number-pad', secure: true },
      ]}
      extra={<MultiChoice label="Buildings" value={ids} onChange={setIds} options={sites.map((w) => ({ value: w.id, label: w.title }))} />}
      submitLabel="Save"
      onClose={onClose}
      onSubmit={async (v) => {
        if (staff) { onDone(await put(`/api/partner/staff/${staff.id}`, { warehouse_ids: ids })); return; }
        if (!ids.length) throw new Error('Choose at least one building.');
        const name = v.full_name.trim();
        onDone(await post('/api/partner/staff', {
          full_name: name, email: v.email.trim(), phone_number: v.phone_number.trim(), warehouse_ids: ids, login_pin: v.pin.trim() || undefined,
        }), name);
      }}
    />
  );
}

export function PartnerMap({ wid }) {
  return <RackMap wid={wid} />;
}

const nepalMonth = () => new Date(Date.now() + 345 * 60000).toISOString().slice(0, 7);
function step(month, by) {
  const [y, m] = month.split('-').map(Number);
  return new Date(Date.UTC(y, m - 1 + by, 1)).toISOString().slice(0, 7);
}

export function PartnerReport({ warehouse: w }) {
  const now = nepalMonth();
  const [month, setMonth] = useState(now);
  const q = useLoad(() => get(`/api/partner/warehouses/${w.id}/report`, { month }), [w.id, month]);
  const d = q.data && q.data.month === month ? q.data : null; // not the numbers of the month shown before
  const m = d && d.money;
  return (
    <Screen onRefresh={q.reload} refreshing={q.loading}>
      <H2>{w.title}</H2>
      <View style={{ flexDirection: 'row', alignItems: 'center', gap: 10, marginBottom: 12 }}>
        <Button small kind="light" title="‹" onPress={() => setMonth(step(month, -1))} style={{ width: 52 }} />
        <P style={{ flex: 1, textAlign: 'center', fontWeight: '900', fontSize: 16 }}>{month}</P>
        <Button small kind="light" title="›" onPress={() => setMonth(step(month, 1))} disabled={month >= now} style={{ width: 52 }} />
      </View>
      <LoadState q={{ ...q, data: d }} />
      {d ? (
        <View>
          <Section title="Money">
            <Card>
              <Row label="Rent collected (without VAT)" value={money(m.rent)} />
              <Row label="KTM-WDC commission" value={money(m.commission)} />
              <Row label="Your share" value={money(m.yours)} strong />
              <Row label="Paid to you" value={money(m.paid)} />
              <Row label="Still to come" value={money(m.to_come)} />
            </Card>
          </Section>
          <Section title="Work done">
            <Card>
              <Row label="Goods in" value={`${n(d.goods_in.trucks)} trucks · ${n(d.goods_in.units)} units`} />
              <Row label="Goods out" value={`${n(d.goods_out.trucks)} trucks · ${n(d.goods_out.units)} units`} />
              <Row label="Stock counts done" value={n(d.counts.done)} />
              <Row label="Counts that were not equal" value={n(d.counts.not_equal)} />
              <Row label="Problems reported" value={n(d.problems.reported)} />
              <Row label="Problems still open" value={n(d.problems.open)} />
            </Card>
          </Section>
          <Section title="Space now">
            <Card>
              {d.space_now ? <Row label="Places filled" value={`${n(d.space_now.filled)} / ${n(d.space_now.places)} (${d.space_now.percent}%)`} /> : null}
              {d.space_now ? <Row label="Places leased" value={n(d.space_now.leased)} /> : null}
              {!d.leases_now.length ? <Muted>No leases now.</Muted> : null}
              {d.leases_now.map((l) => (
                <View key={l.lease} style={{ borderTopWidth: 1, borderTopColor: C.border, paddingTop: 8, marginTop: 8 }}>
                  <P style={{ fontWeight: '800' }}>{l.lease}</P>
                  <Row label="Space" value={l.space} />
                  <Row label="Monthly rent" value={money(l.monthly_rent)} />
                  <Row label="Until" value={l.until || '-'} />
                </View>
              ))}
              <Muted style={{ marginTop: 8 }}>Client names are not shown.</Muted>
            </Card>
          </Section>
        </View>
      ) : null}
    </Screen>
  );
}
