import React, { useEffect, useState } from 'react';
import { Alert } from 'react-native';
import { get } from '../api/client';
import { FormModal, money } from './kit';

let cachedBank = null;
async function bankDetails() {
  if (cachedBank !== null) return cachedBank;
  try {
    const d = await get('/api/finance/my-bills');
    cachedBank = d.bank_details || '';
  } catch (e) {
    cachedBank = '';
  }
  return cachedBank;
}

/**
 * Pay-by-bank pop-up. After the client transfers money, they type the bank reference;
 * KTM-WDC admin checks it and marks the item paid.
 * pay = { title, amount, note, submit: async (reference) => message }
 */
export function BankPayModal({ pay, onClose, onDone }) {
  const [bank, setBank] = useState('');
  useEffect(() => { if (pay) bankDetails().then(setBank); }, [pay]);
  if (!pay) return null;
  const note = [
    pay.amount ? `Amount: ${money(pay.amount)}` : null,
    pay.note || null,
    bank ? `Pay to: ${bank}` : 'Ask KTM-WDC for the bank account details.',
    'After transferring, type the bank reference below. KTM-WDC checks it and confirms by email.',
  ].filter(Boolean).join('\n\n');
  return (
    <FormModal
      visible={!!pay}
      title={pay.title || 'Pay by bank transfer'}
      note={note}
      fields={[{ key: 'ref', label: 'Bank transfer reference', placeholder: 'e.g. FT2412060012', autoCapitalize: 'characters' }]}
      submitLabel="I have paid"
      onClose={onClose}
      onSubmit={async (v) => {
        const ref = String(v.ref || '').trim();
        if (ref.length < 4) throw new Error('Enter the reference number from your bank.');
        const msg = await pay.submit(ref);
        Alert.alert('Submitted', msg || 'Payment sent for checking.');
        onClose();
        if (onDone) onDone();
      }}
    />
  );
}
