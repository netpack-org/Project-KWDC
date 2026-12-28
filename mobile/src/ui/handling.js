// Loading and unloading charges, shared by both apps. Rules: backend/services/handling.py
//   client     useWhoLoads + <WhoLoads>   warehouse workers (paid) or my own workers (free), with the price
//   in-charge  <WhoDidIt>, <TakePayment>  who really did the work, then the payment before the truck leaves
//   everyone   <ChargeLine>, <Payments>   one charge, and the list of payments
import React, { useState } from 'react';
import { Alert, Modal, View } from 'react-native';
import { Text } from './text';
import { KeyScroll, KeyboardRoom } from './keyboard';
import { get, post } from '../api/client';
import { Badge, Banner, Button, C, Card, Choice, Field, H2, LoadState, Muted, P, confirm, money, useAction, useLoad } from './kit';

export const KINDS = [['box', 'box'], ['pallet', 'full pallet'], ['container', 'container']];
const TYPE = { CARTOON: 'box', PALLET: 'pallet', CONTAINER: 'container' };
const METHODS = [{ value: 'CASH', label: 'Cash' }, { value: 'ESEWA', label: 'eSewa' }, { value: 'KHALTI', label: 'Khalti' }, { value: 'BANK', label: 'Bank / QR' }];
const STATUS = { DUE: 'NOT PAID', PAID: 'PAID', RETURN_DUE: 'GIVE MONEY BACK', RETURNED: 'MONEY GIVEN BACK' };
const work = (c) => (c.direction === 'IN' ? 'Unloading' : 'Loading');

/** "box Rs. 5 · full pallet Rs. 150", or '' when it is free. side: 'in' | 'out' */
export function priceList(rates, side) {
  return KINDS.filter(([k]) => rates && rates[`${side}_${k}`]).map(([k, l]) => `${l} ${money(rates[`${side}_${k}`])}`).join(' · ');
}

/* ---------------- Client: who loads? ---------------- */
/** value is undefined when this warehouse asks no money, so nothing is sent. */
export function useWhoLoads(warehouseId, side) {
  const q = useLoad(() => (warehouseId ? get(`/api/handling/warehouses/${warehouseId}/rates`) : Promise.resolve(null)), [warehouseId]);
  const [picked, setPicked] = useState('WAREHOUSE');
  const d = q.data && q.data.warehouse_id === warehouseId && q.data[`charges_${side}`] ? q.data : null;
  return { rates: d && d.rates, side, picked, setPicked, value: d ? picked : undefined };
}

/** goods: [{unit_type, quantity}] so the client sees about how much it will be. */
export function WhoLoads({ who, goods }) {
  const { rates, side, picked, setPicked } = who;
  if (!rates) return null;
  const sum = goods.reduce((a, g) => a + (rates[`${side}_${TYPE[g.unit_type] || 'box'}`] || 0) * (Number(g.quantity) || 0), 0);
  return (
    <View style={{ marginBottom: 6 }}>
      <Choice label={side === 'in' ? 'Who will unload the truck?' : 'Who will load the truck?'} value={picked} onChange={setPicked}
        options={[{ value: 'WAREHOUSE', label: 'Warehouse workers' }, { value: 'OWN', label: 'My own workers' }]} />
      <Muted style={{ marginBottom: 6 }}>{`Price: ${priceList(rates, side)}`}</Muted>
      <Banner kind="info">
        {picked === 'OWN' ? 'No charge. Bring enough workers with the truck.'
          : sum ? `About ${money(sum)}${rates[`${side}_pallet`] ? ' or less, if boxes come on full pallets' : ''}. Pay the in-charge before the truck leaves.`
            : 'You pay the in-charge before the truck leaves. The amount shows here when you enter how many.'}
      </Banner>
    </View>
  );
}

/* ---------------- In-charge ---------------- */
/** Does this truck still need an answer to "who did the work"? h = answer of /api/handling/passes/{id} */
export const asksWho = (h) => !!(h && h.charges && !(h.charge && h.charge.status !== 'DUE'));

export function WhoDidIt({ h, inward, value, onChange }) {
  if (!asksWho(h)) return null;
  return (
    <View style={{ marginTop: 10 }}>
      <Choice label={inward ? 'Who unloaded the truck?' : 'Who loaded the truck?'} value={value} onChange={onChange}
        options={[{ value: 'WAREHOUSE', label: 'Our workers (charged)' }, { value: 'OWN', label: "Client's own workers (free)" }]} />
      <Muted>{h.handling_by === 'WAREHOUSE' ? 'The client chose our workers. Change it only if something else happened.'
        : h.handling_by === 'OWN' ? 'The client chose their own workers. Change it only if something else happened.'
          : 'The client did not choose. Pick who really did it.'}</Muted>
    </View>
  );
}

/** Pop-up: take the payment, or give it back when the truck was refused after paying. */
export function TakePayment({ passId, onClose, onDone }) {
  const q = useLoad(() => get(`/api/handling/passes/${passId}`), [passId]);
  const { busy, run } = useAction();
  const [how, setHow] = useState('CASH');
  const [ref, setRef] = useState('');
  const c = q.data && q.data.charge;
  const act = async (path, body) => { if (await run(() => post(`/api/handling/passes/${passId}/${path}`, body))) onDone(); };

  function paid() {
    if (how !== 'CASH' && ref.trim().length < 3) return Alert.alert('Payment reference', "Enter the payment reference shown on the client's phone.");
    act('pay', { method: how, reference: how === 'CASH' ? undefined : ref.trim() });
  }
  async function ownWorkers() {
    if (await confirm('Remove the charge?', 'The client is told that their own workers did the work.')) act('worker', { handling_by: 'OWN' });
  }
  async function givenBack() {
    if (await confirm('Money given back?', `Did you give ${money(c.amount_npr)} back to the client?`)) act('give-back');
  }

  return (
    <Modal visible transparent animationType="slide" onRequestClose={onClose}>
      <KeyboardRoom style={{ backgroundColor: 'rgba(15,23,42,0.55)', justifyContent: 'flex-end' }}>
        <View style={{ backgroundColor: C.card, borderTopLeftRadius: 28, borderTopRightRadius: 28, padding: 20, maxHeight: '90%' }}>
          <KeyScroll>
            <H2>{c && c.status === 'RETURN_DUE' ? 'Give the money back' : 'Take payment'}</H2>
            <LoadState q={q} empty={!!q.data && !c} emptyText="Nothing to pay for this truck." />
            {c ? (
              <View style={{ alignItems: 'center', marginVertical: 14 }}>
                <Text style={{ fontSize: 40, fontWeight: '700', color: C.text }}>{money(c.amount_npr)}</Text>
                <Muted style={{ textAlign: 'center' }}>{`${work(c)} · ${c.text}`}</Muted>
                <Muted style={{ textAlign: 'center' }}>{[c.pass_token, c.client_name, c.vehicle_plate].filter(Boolean).join(' · ')}</Muted>
              </View>
            ) : null}
            {c && c.status === 'DUE' ? (
              <>
                <Choice label="How did they pay?" value={how} onChange={setHow} options={METHODS} />
                {how !== 'CASH' ? <Field label="Payment reference *" value={ref} onChangeText={setRef} placeholder="From the client's phone" autoCapitalize="characters" /> : null}
                <Button kind="green" title={`I received ${money(c.amount_npr)}`} onPress={paid} loading={busy} />
                <Button kind="light" title="Client's own workers did it: no charge" onPress={ownWorkers} disabled={busy} />
              </>
            ) : c && c.status === 'RETURN_DUE' ? (
              <>
                <Banner kind="warn">This truck was refused after the client paid. Give the money back, then tap the button.</Banner>
                <Button kind="green" title="I gave the money back" onPress={givenBack} loading={busy} />
              </>
            ) : c ? <Banner kind="ok">{c.status === 'PAID' ? 'Already paid.' : 'The money was already given back.'}</Banner> : null}
            <Button kind="ghost" title="Close" onPress={onClose} />
          </KeyScroll>
        </View>
      </KeyboardRoom>
    </Modal>
  );
}

/* ---------------- Everyone ---------------- */
/** On a gate pass card: "Unloading: 8 boxes x Rs. 5 / Rs. 40 / NOT PAID" */
export function ChargeLine({ g }) {
  const h = g.handling;
  if (!h) return null;
  return (
    <View style={{ flexDirection: 'row', alignItems: 'center', gap: 8, marginVertical: 4 }}>
      <View style={{ flex: 1 }}>
        <P style={{ fontWeight: '800' }}>{`${g.pass_type === 'INWARD' ? 'Unloading' : 'Loading'} ${money(h.amount_npr)}`}</P>
        <Muted>{h.text}</Muted>
      </View>
      <Badge text={STATUS[h.status] || h.status} />
    </View>
  );
}

/** List of charges. mine = the client's own. warehouseId = one building only. hideEmpty = show nothing when there is none. */
export function Payments({ q, mine, hideEmpty }) {
  const d = q.data;
  const rows = (d && d.rows) || [];
  if (hideEmpty && !rows.length) return null;
  return (
    <View>
      <LoadState q={q} empty={!rows.length} emptyText="No charges yet." />
      {rows.length ? (
        <Card style={{ flexDirection: 'row', gap: 12 }}>
          <View style={{ flex: 1 }}><Muted>{mine ? 'You paid' : 'Received'}</Muted><P style={{ fontWeight: '800', fontSize: 18 }}>{money(d.paid_npr)}</P></View>
          <View style={{ flex: 1 }}><Muted>Not paid yet</Muted><P style={{ fontWeight: '800', fontSize: 18 }}>{money(d.due_npr)}</P></View>
        </Card>
      ) : null}
      {rows.map((c) => (
        <Card key={c.id}>
          <View style={{ flexDirection: 'row', justifyContent: 'space-between', gap: 8 }}>
            <P style={{ fontWeight: '800', flex: 1 }}>{`${work(c)} ${money(c.amount_npr)}`}</P>
            <Badge text={STATUS[c.status] || c.status} />
          </View>
          <Muted>{[c.pass_token, c.vehicle_plate, mine ? null : c.client_name].filter(Boolean).join(' · ')}</Muted>
          <Muted>{`${c.warehouse_title} · ${c.text}`}</Muted>
          {c.paid_at ? (
            <Muted>{`${(METHODS.find((m) => m.value === c.method) || {}).label || c.method}${c.reference ? ` (${c.reference})` : ''} · taken by ${c.collected_by || '-'} · ${c.paid_at} · receipt ${c.receipt}`}</Muted>
          ) : c.status === 'DUE' && mine ? <Muted>Pay the in-charge at the warehouse before the truck leaves.</Muted> : null}
        </Card>
      ))}
    </View>
  );
}
