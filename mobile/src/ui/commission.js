// Unpaid KTM-WDC commission, shared by both apps. Rules: backend/services/commission_limit.py
import React, { useState } from 'react';
import { Alert, View } from 'react-native';
import { post } from '../api/client';
import { Banner, Button, C, Card, FormModal, H2, Muted, Row, money, tr } from './kit';

const PAY = {
  fleet: (ref) => post('/api/fleet/commission/settle', undefined, { payment_ref: ref, payment_method: 'BANK_TRANSFER' }),
  driver: (ref) => post('/api/fleet/driver/commission/settle', { payment_ref: ref, payment_method: 'BANK_TRANSFER' }),
  equipment: (ref) => post('/api/equipment/commission/settle', undefined, { payment_ref: ref, payment_method: 'BANK_TRANSFER' }),
};

const DEPOSIT_URL = { fleet: '/api/finance/deposit', equipment: '/api/finance/deposit', driver: '/api/fleet/driver/deposit' };

/** c: the server's commission_limit. who: fleet | driver | equipment.
 *  quiet: only what is owed, and only when it needs attention (for pages about other things). */
export function CommissionCard({ c, who, onPaid, quiet }) {
  const [open, setOpen] = useState(false);
  if (!c || (quiet && c.state === 'OK')) return null;
  return (
    <>
      {c.due_npr > 0 ? <Owed c={c} who={who} onPaid={onPaid} open={open} setOpen={setOpen} /> : null}
      {quiet || !c.deposit ? null : <Deposit c={c} who={who} onPaid={onPaid} />}
    </>
  );
}

/** Money paid in advance. The commission is cut from it after each finished job (backend/services/partner_deposit.py). */
function Deposit({ c, who, onPaid }) {
  const [add, setAdd] = useState(false);
  const [all, setAll] = useState(false);
  const d = c.deposit;
  return (
    <Card>
      <H2>Commission deposit</H2>
      <Row label="Money in your deposit" value={money(d.balance_npr)} strong />
      {d.checking_npr > 0 ? <Row label="KTM-WDC is checking" value={money(d.checking_npr)} /> : null}
      <Muted style={{ marginVertical: 6 }}>{who === 'equipment' ? 'Pay in advance and the commission is cut by itself after each finished job.' : 'Pay in advance and the commission is cut by itself after each finished trip.'}</Muted>
      {all ? d.history.map((h, i) => (
        <View key={i} style={{ borderTopWidth: 1, borderTopColor: C.border, paddingVertical: 6 }}>
          <Row label={h.checking ? 'Being checked' : h.what} value={`${h.amount_npr < 0 ? '−' : '+'} ${money(Math.abs(h.amount_npr))}`} strong />
          <Muted>{h.date}{h.job ? ` · ${h.job}` : ''}</Muted>
        </View>
      )) : null}
      <View style={{ flexDirection: 'row', gap: 8, marginTop: 6 }}>
        <Button small title="Add deposit" onPress={() => setAdd(true)} />
        {d.history.length ? <Button small kind="light" title={all ? 'Hide history' : 'Deposit history'} onPress={() => setAll(!all)} /> : null}
      </View>
      <FormModal
        visible={add}
        title="Add deposit"
        note={[tr('Pay KTM-WDC first, then fill this in. KTM-WDC checks it and adds it to your deposit.'), c.pay_to].filter(Boolean).join('\n')}
        fields={[{ key: 'amount', label: 'Amount paid (Rs)', keyboardType: 'number-pad' },
          { key: 'ref', label: 'Bank / eSewa / Khalti reference', autoCapitalize: 'characters' }]}
        submitLabel="Send"
        onClose={() => setAdd(false)}
        onSubmit={async (v) => {
          const amount = parseFloat(String(v.amount || '').replace(/,/g, ''));
          if (!(amount >= 100)) throw new Error('Enter an amount of Rs. 100 or more.');
          if (String(v.ref || '').trim().length < 4) throw new Error('Enter the payment reference.');
          await post(DEPOSIT_URL[who], { amount_npr: amount, payment_ref: v.ref.trim() });
          setAdd(false);
          Alert.alert('Sent', 'KTM-WDC will check your payment.');
          if (onPaid) onPaid();
        }}
      />
    </Card>
  );
}

function Owed({ c, who, onPaid, open, setOpen }) {
  const jobs = who === 'equipment';
  const colour = c.state === 'BLOCKED' ? C.red : c.state === 'NEAR' ? C.amberDark : C.green;
  const toPay = c.to_pay_npr > 0;
  return (
    <Card style={c.state === 'OK' ? null : { borderColor: colour, borderWidth: 1.5 }}>
      <H2>{c.state === 'BLOCKED' ? (jobs ? 'New jobs are stopped' : 'New trips are stopped') : c.state === 'NEAR' ? 'Please pay your commission soon' : 'KTM-WDC commission'}</H2>
      <Row label="You owe" value={money(c.due_npr)} strong />
      <Row label="Most you may owe" value={money(c.limit_npr)} />
      <View accessible accessibilityLabel={`${c.used_percent}%`} style={{ height: 8, borderRadius: 4, backgroundColor: C.soft, overflow: 'hidden', marginVertical: 8 }}>
        <View style={{ height: 8, borderRadius: 4, width: `${c.used_percent}%`, backgroundColor: colour }} />
      </View>
      {c.own_limit ? null : <Muted style={{ marginBottom: 6 }}>{jobs ? 'This limit comes from your approved machines.' : 'This limit comes from the size and number of your approved vehicles.'}</Muted>}
      {c.checking_npr > 0 ? <Row label="KTM-WDC is checking" value={money(c.checking_npr)} /> : null}
      {c.pay_by && toPay ? <Row label="Pay by" value={c.pay_by} /> : null}
      {c.pass_until ? <Row label="Extra time until" value={c.pass_until} /> : null}
      {c.state === 'BLOCKED' ? (
        <Banner kind="error">{toPay ? 'Pay the commission and send the payment reference to take new work again. Work you already accepted can be finished.' : 'Your last payment was not found. New work opens after KTM-WDC confirms this one.'}</Banner>
      ) : null}
      {toPay ? <Button kind={c.state === 'OK' ? 'light' : 'primary'} title="I have paid the commission" onPress={() => setOpen(true)} /> : null}
      <FormModal
        visible={open}
        title="Commission payment"
        note={[`${tr('Pay this amount to KTM-WDC')}: ${money(c.to_pay_npr)}`, c.pay_to, tr('Then type the payment reference. KTM-WDC checks it.')].filter(Boolean).join('\n')}
        fields={[{ key: 'ref', label: 'Bank / eSewa / Khalti reference', autoCapitalize: 'characters' }]}
        submitLabel="Send"
        onClose={() => setOpen(false)}
        onSubmit={async (v) => {
          if (String(v.ref || '').trim().length < 4) throw new Error('Enter the payment reference.');
          await PAY[who](v.ref.trim());
          setOpen(false);
          Alert.alert('Sent', 'KTM-WDC will check your payment.');
          if (onPaid) onPaid();
        }}
      />
    </Card>
  );
}
