import React, { useState } from 'react';
import { Alert, Linking, View } from 'react-native';
import { get, post } from '../../api/client';
import { useApp } from '../../context';
import {
  Avatar, Badge, Banner, Button, C, Card, Choice, Field, FormModal, H2, LoadState, Muted, P, Row, Screen, useLoad,
} from '../../ui/kit';
import { getHere } from '../../ui/location';
import { PhotoField, takeAndUpload } from '../../ui/photo';
import { siteId } from './inchargeUtil';

/** Selfie (front camera) + GPS, or null if either is missing. */
async function selfieAndPlace() {
  Alert.alert('Selfie', 'Take a selfie at the warehouse gate.');
  const selfie = await takeAndUpload({ source: 'camera', category: 'SHIFT_SELFIE', front: true, filename: 'selfie.jpg' });
  if (!selfie) return null;
  const here = await getHere();
  if (!here) { Alert.alert('No GPS', 'Could not read your location. Turn on location and try again near a window or outside.'); return null; }
  return { selfie_url: selfie, lat: here.lat, lng: here.lng };
}

/** Small line on the Gate tab: checked in or not. */
export function ShiftStrip() {
  const q = useLoad(() => get('/api/incharge/shift/current'));
  const d = q.data;
  if (!d) return null;
  const unread = (d.unread_handovers || []).length;
  return (
    <View style={{ marginBottom: 10 }}>
      {d.shift
        ? <Banner kind={d.shift.in_on_site ? 'ok' : 'warn'}>On shift since {d.shift.check_in_at.slice(11)}{d.shift.in_on_site ? '' : ' (checked in away from the site)'}</Banner>
        : <Banner kind="warn">You have not checked in. Open the Shift tab to check in.</Banner>}
      {unread ? <Banner kind="info">{unread} handover note(s) from the last shift – see the Shift tab.</Banner> : null}
    </View>
  );
}

export default function InchargeShift({ site, picker }) {
  const [view, setView] = useState('shift');
  return (
    <Screen>
      {picker}
      <Choice value={view} onChange={setView} options={[{ value: 'shift', label: 'My shift' }, { value: 'visitors', label: 'Visitors' }, { value: 'notes', label: 'Handover notes' }, { value: 'guards', label: 'Guards' }]} />
      {!site ? <Muted>You are not assigned to a warehouse yet.</Muted>
        : view === 'shift' ? <MyShift site={site} />
          : view === 'visitors' ? <Visitors key={siteId(site)} site={site} />
            : view === 'guards' ? <Guards key={siteId(site)} site={site} />
              : <Handovers key={siteId(site)} site={site} />}
      <View style={{ height: 70 }} />
    </Screen>
  );
}

/* ---------------- 12. Check in / out ---------------- */
function MyShift({ site }) {
  const cur = useLoad(() => get('/api/incharge/shift/current'));
  const hist = useLoad(() => get('/api/incharge/shifts'));
  const [busy, setBusy] = useState(false);
  const [leaving, setLeaving] = useState(false);
  const [note, setNote] = useState('');
  const [items, setItems] = useState('');
  const d = cur.data || {};
  const s = d.shift;
  const reload = () => { cur.reload(); hist.reload(); };

  async function checkIn() {
    setBusy(true);
    try {
      const p = await selfieAndPlace();
      if (!p) return;
      const r = await post('/api/incharge/shift/check-in', { warehouse_id: siteId(site), ...p });
      Alert.alert(r.away_from_site ? 'Checked in (away)' : 'Checked in', r.message);
      reload();
    } catch (e) { Alert.alert('Could not check in', e.message); } finally { setBusy(false); }
  }
  async function checkOut() {
    setBusy(true);
    try {
      const p = await selfieAndPlace();
      if (!p) return;
      const r = await post('/api/incharge/shift/check-out', { ...p, handover_note: note.trim() || undefined, open_items: items.trim() || undefined });
      Alert.alert('Checked out', r.message);
      setLeaving(false); setNote(''); setItems('');
      reload();
    } catch (e) { Alert.alert('Could not check out', e.message); } finally { setBusy(false); }
  }

  return (
    <>
      {(d.unread_handovers || []).map((h) => <HandoverCard key={h.id} h={h} onRead={reload} />)}
      <Card>
        <LoadState q={cur} />
        {s ? (
          <>
            <H2>On shift</H2>
            <Row label="Warehouse" value={s.warehouse_title} />
            <Row label="Checked in" value={s.check_in_at} strong />
            <Row label="Hours so far" value={s.hours} />
            <View style={{ flexDirection: 'row', marginBottom: 10 }}><Badge text={s.in_on_site ? 'ON_SITE' : 'AWAY'} /></View>
            {!leaving ? <Button kind="danger" title="Check out" onPress={() => setLeaving(true)} /> : (
              <>
                <Field label="Handover note for the next in-charge" value={note} onChangeText={setNote} multiline autoCapitalize="sentences" placeholder="e.g. Truck BA 2 KHA 1111 comes at 7 am" />
                <Field label="Jobs not finished (optional)" value={items} onChangeText={setItems} multiline autoCapitalize="sentences" />
                <View style={{ flexDirection: 'row', gap: 8 }}>
                  <Button kind="light" title="Cancel" onPress={() => setLeaving(false)} style={{ flex: 1 }} />
                  <Button kind="danger" title="Selfie & check out" onPress={checkOut} loading={busy} style={{ flex: 1 }} />
                </View>
              </>
            )}
          </>
        ) : (
          <>
            <H2>Start your shift</H2>
            <Muted style={{ marginBottom: 10 }}>Take a selfie at {site.title}. Your location is saved so admin and the owner can see someone is on site (within {d.on_site_metres || 300} m).</Muted>
            <Button kind="green" title="Selfie & check in" onPress={checkIn} loading={busy} />
          </>
        )}
      </Card>
      <H2>My recent shifts</H2>
      <LoadState q={hist} empty={!(hist.data || []).length} emptyText="No shifts yet." />
      {(hist.data || []).slice(0, 10).map((x) => (
        <Card key={x.id}>
          <View style={{ flexDirection: 'row', justifyContent: 'space-between' }}>
            <P style={{ fontWeight: '800' }}>{x.check_in_at.slice(0, 10)}</P>
            <Badge text={x.open ? 'IN_PROGRESS' : x.in_on_site ? 'ON_SITE' : 'AWAY'} />
          </View>
          <Muted>{x.warehouse_title} · {x.check_in_at.slice(11)} – {x.check_out_at ? x.check_out_at.slice(11) : 'now'} · {x.hours} h</Muted>
        </Card>
      ))}
    </>
  );
}

/* ---------------- 13. Handover notes ---------------- */
function HandoverCard({ h, onRead, mine }) {
  return (
    <Card style={!h.read_at && !mine ? { borderColor: C.amber, borderWidth: 2 } : null}>
      <View style={{ flexDirection: 'row', justifyContent: 'space-between' }}>
        <P style={{ fontWeight: '800', flex: 1 }}>From {h.from_name}</P>
        <Muted>{h.created_at}</Muted>
      </View>
      <P>{h.notes}</P>
      {h.open_items ? <Muted>Not finished: {h.open_items}</Muted> : null}
      {h.read_at ? <Muted>Read by {h.read_by} · {h.read_at}</Muted> : !mine ? (
        <Button small kind="light" title="I have read this" onPress={async () => {
          try { await post(`/api/incharge/handovers/${h.id}/read`); onRead(); } catch (e) { Alert.alert('Could not save', e.message); }
        }} />
      ) : <Muted>Not read yet</Muted>}
    </Card>
  );
}

function Handovers({ site }) {
  const { session } = useApp();
  const me = session && session.user ? session.user.user_id : null;
  const wid = siteId(site);
  const q = useLoad(() => get('/api/incharge/handovers', { warehouse_id: wid }), [wid]);
  const [note, setNote] = useState('');
  const [items, setItems] = useState('');
  const [busy, setBusy] = useState(false);
  async function save() {
    if (note.trim().length < 3) return Alert.alert('Missing', 'Write the note.');
    setBusy(true);
    try {
      const r = await post('/api/incharge/handovers', { warehouse_id: wid, notes: note.trim(), open_items: items.trim() || undefined });
      Alert.alert('Saved', r.message);
      setNote(''); setItems('');
      q.reload();
    } catch (e) { Alert.alert('Could not save', e.message); } finally { setBusy(false); }
  }
  return (
    <>
      <Card>
        <H2>Note for the next shift</H2>
        <Field label="Note" value={note} onChangeText={setNote} multiline autoCapitalize="sentences" />
        <Field label="Jobs not finished (optional)" value={items} onChangeText={setItems} multiline autoCapitalize="sentences" />
        <Button title="Save note" onPress={save} loading={busy} />
        <Muted style={{ marginTop: 6 }}>Tip: you can also write this when you check out.</Muted>
      </Card>
      <LoadState q={q} empty={!(q.data || []).length} emptyText="No handover notes yet." />
      {(q.data || []).map((h) => <HandoverCard key={h.id} h={h} onRead={q.reload} mine={me != null && h.from_incharge_id === me} />)}
    </>
  );
}

/* ---------------- 10. Visitor log ---------------- */
const PURPOSES = ['Owner visit', 'Insurance survey', 'Inspection / audit', 'Repair work', 'Client visit', 'Other'];

function Visitors({ site }) {
  const wid = siteId(site);
  const q = useLoad(() => get('/api/incharge/visitors', { warehouse_id: wid }), [wid]);
  const [adding, setAdding] = useState(false);
  const [f, setF] = useState({ name: '', phone: '', company: '', purpose: PURPOSES[0], other: '', photo: '' });
  const [busy, setBusy] = useState(false);
  const set = (k) => (v) => setF((c) => ({ ...c, [k]: v }));
  const list = q.data || [];
  const inside = list.filter((v) => v.inside);
  const left = list.filter((v) => !v.inside);

  async function signIn() {
    if (f.name.trim().length < 2) return Alert.alert('Missing', 'Enter the visitor\'s name.');
    const purpose = f.purpose === 'Other' ? f.other.trim() : f.purpose;
    if (!purpose) return Alert.alert('Missing', 'Why are they visiting?');
    setBusy(true);
    try {
      const r = await post('/api/incharge/visitors', { warehouse_id: wid, name: f.name.trim(), phone: f.phone.trim() || undefined, company: f.company.trim() || undefined, purpose, photo_url: f.photo || undefined });
      Alert.alert('Signed in', r.message);
      setF({ name: '', phone: '', company: '', purpose: PURPOSES[0], other: '', photo: '' });
      setAdding(false);
      q.reload();
    } catch (e) { Alert.alert('Could not save', e.message); } finally { setBusy(false); }
  }
  async function signOut(v) {
    try { await post(`/api/incharge/visitors/${v.id}/out`); q.reload(); } catch (e) { Alert.alert('Could not save', e.message); }
  }

  return (
    <>
      {!adding ? <Button kind="amber" title="+ Visitor arriving" onPress={() => setAdding(true)} /> : (
        <Card style={{ borderColor: C.amber, borderWidth: 2 }}>
          <H2>Visitor arriving</H2>
          <Field label="Name" value={f.name} onChangeText={set('name')} autoCapitalize="words" />
          <Field label="Mobile (optional)" value={f.phone} onChangeText={set('phone')} keyboardType="phone-pad" />
          <Field label="Company / office (optional)" value={f.company} onChangeText={set('company')} autoCapitalize="words" />
          <Choice label="Why are they here?" value={f.purpose} onChange={set('purpose')} options={PURPOSES} />
          {f.purpose === 'Other' ? <Field label="Purpose" value={f.other} onChangeText={set('other')} autoCapitalize="sentences" /> : null}
          <PhotoField label="Photo of visitor or ID (optional)" value={f.photo} onChange={set('photo')} category="VISITOR_PHOTO" />
          <View style={{ flexDirection: 'row', gap: 8 }}>
            <Button kind="light" title="Cancel" onPress={() => setAdding(false)} style={{ flex: 1 }} />
            <Button title="Sign in" onPress={signIn} loading={busy} style={{ flex: 1 }} />
          </View>
        </Card>
      )}
      <H2 style={{ marginTop: 12 }}>Inside now ({inside.length})</H2>
      <LoadState q={q} empty={!inside.length} emptyText="No visitors inside." />
      {inside.map((v) => (
        <Card key={v.id}>
          <View style={{ flexDirection: 'row', gap: 12, alignItems: 'center' }}>
            <Avatar url={v.photo_url} name={v.name} size={44} />
            <View style={{ flex: 1 }}>
              <P style={{ fontWeight: '800' }}>{v.name}</P>
              <Muted>{v.purpose}{v.company ? ` · ${v.company}` : ''} · in at {v.time_in.slice(11)}</Muted>
            </View>
          </View>
          <View style={{ flexDirection: 'row', gap: 8, marginTop: 8 }}>
            {v.phone ? <Button small kind="light" title="📞 Call" onPress={() => Linking.openURL(`tel:${v.phone}`)} style={{ flex: 1 }} /> : null}
            <Button small title="Signed out" onPress={() => signOut(v)} style={{ flex: 1 }} />
          </View>
        </Card>
      ))}
      {left.length ? <H2>Earlier</H2> : null}
      {left.slice(0, 20).map((v) => (
        <Card key={v.id}>
          <P style={{ fontWeight: '800' }}>{v.name}</P>
          <Muted>{v.purpose} · {v.time_in} – {v.time_out.slice(11)}</Muted>
        </Card>
      ))}
    </>
  );
}

/* ---------------- Security guards at this warehouse ---------------- */
function Guards({ site }) {
  const q = useLoad(() => get('/api/guard/manage'));
  const [adding, setAdding] = useState(false);
  const [pinFor, setPinFor] = useState(null);
  const wid = siteId(site);
  const list = ((q.data && q.data.guards) || []).filter((g) => g.warehouse_id === wid);
  async function toggle(g) {
    try { const r = await post(`/api/guard/manage/${g.id}/active`, { is_active: !g.is_active }); Alert.alert('Saved', r.message); q.reload(); }
    catch (e) { Alert.alert('Could not save', e.message); }
  }
  return (
    <View>
      <Muted style={{ marginBottom: 8 }}>Guards sign in to this Ops app with their mobile number and the PIN you set. They can scan gate passes, let goods in or out, and send SOS.</Muted>
      <Button kind="amber" title="+ Add a guard" onPress={() => setAdding(true)} style={{ marginBottom: 10 }} />
      <LoadState q={q} empty={!list.length} emptyText="No guards at this warehouse yet." />
      {list.map((g) => (
        <Card key={g.id}>
          <View style={{ flexDirection: 'row', justifyContent: 'space-between', alignItems: 'center' }}>
            <P style={{ fontWeight: '800' }}>{g.full_name}</P>
            <Badge text={g.is_active ? 'ACTIVE' : 'OFF'} />
          </View>
          <Row label="Mobile" value={g.phone_number} />
          <Row label="Shift" value={g.shift_type} />
          <Row label="From" value={g.agency_name} />
          <Row label="Last seen" value={g.last_seen || '-'} />
          {!g.has_pin ? <Banner kind="warn">No app PIN yet - set one so they can sign in.</Banner> : null}
          <View style={{ flexDirection: 'row', gap: 8 }}>
            <Button small kind="light" title="📞 Call" onPress={() => Linking.openURL(`tel:${g.phone_number}`)} style={{ flex: 1 }} />
            <Button small kind="light" title="Set PIN" onPress={() => setPinFor(g)} style={{ flex: 1 }} />
            <Button small kind={g.is_active ? 'ghost' : 'green'} title={g.is_active ? 'Switch off' : 'Switch on'} onPress={() => toggle(g)} style={{ flex: 1 }} />
          </View>
        </Card>
      ))}
      <FormModal
        visible={adding} title="Add a guard"
        note={`They will work at ${site.title}.`}
        fields={[
          { key: 'name', label: 'Full name', autoCapitalize: 'words' },
          { key: 'phone', label: 'Mobile number', keyboardType: 'phone-pad' },
          { key: 'pin', label: 'App PIN (4-6 digits)', keyboardType: 'number-pad', secure: true },
          { key: 'shift', label: 'Shift (DAY or NIGHT)', default: 'DAY', autoCapitalize: 'characters' },
        ]}
        submitLabel="Add guard"
        onClose={() => setAdding(false)}
        onSubmit={async (v) => {
          const r = await post('/api/guard/manage', { full_name: (v.name || '').trim(), phone_number: (v.phone || '').trim(), pin: (v.pin || '').trim(),
            warehouse_id: wid, shift_type: (v.shift || 'DAY').trim().toUpperCase() === 'NIGHT' ? 'NIGHT' : 'DAY' });
          setAdding(false);
          Alert.alert('Guard added', r.message);
          q.reload();
        }}
      />
      <FormModal
        visible={!!pinFor} title={`New PIN for ${pinFor ? pinFor.full_name : ''}`}
        fields={[{ key: 'pin', label: 'App PIN (4-6 digits)', keyboardType: 'number-pad', secure: true }]}
        submitLabel="Save PIN"
        onClose={() => setPinFor(null)}
        onSubmit={async (v) => {
          const r = await post(`/api/guard/manage/${pinFor.id}/pin`, { pin: (v.pin || '').trim() });
          setPinFor(null);
          Alert.alert('Saved', r.message);
          q.reload();
        }}
      />
    </View>
  );
}
