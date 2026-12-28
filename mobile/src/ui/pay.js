import React, { useEffect, useState } from 'react';
import { Alert, Modal, View } from 'react-native';
import { Text } from './text';
import { WebView } from 'react-native-webview';
import { get, post } from '../api/client';
import { Button, C, FormModal, Muted, money } from './kit';
import { KeyboardRoom } from './keyboard';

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

let cachedOnline = null;
/** Online gateways (eSewa / Khalti / ConnectIPS). Empty until KTM-WDC adds the keys on the server. */
async function onlineGateways() {
  if (cachedOnline !== null) return cachedOnline;
  try {
    const d = await get('/api/payments/methods');
    cachedOnline = d.online_enabled ? (d.online || []) : [];
  } catch (e) {
    cachedOnline = [];
  }
  return cachedOnline;
}

function checkoutHtml(checkout) {
  if (checkout.type === 'form') {
    const inputs = Object.entries(checkout.fields || {})
      .map(([k, v]) => `<input type="hidden" name="${k}" value="${String(v).replace(/"/g, '&quot;')}"/>`).join('');
    return `<!DOCTYPE html><html><body onload="document.forms[0].submit()"><p style="font-family:sans-serif">Opening payment page...</p>
<form method="${checkout.method || 'POST'}" action="${checkout.action}">${inputs}</form></body></html>`;
  }
  return null;
}

/** Buttons for online payment. Shows nothing when no gateway is set up (keys are added at go-live). */
export function OnlinePayButtons({ path, onDone }) {
  const [gws, setGws] = useState([]);
  const [checkout, setCheckout] = useState(null);
  const [busy, setBusy] = useState(null);
  useEffect(() => { onlineGateways().then(setGws); }, []);
  if (!path || !gws.length) return null;

  async function start(g) {
    setBusy(g.gateway);
    try {
      const d = await post(path, { gateway: g.gateway });
      setCheckout(d.checkout);
    } catch (e) {
      Alert.alert('Online payment', e.message);
    } finally {
      setBusy(null);
    }
  }

  const html = checkout ? checkoutHtml(checkout) : null;
  return (
    <View style={{ marginBottom: 10 }}>
      <Muted style={{ marginBottom: 4 }}>Pay online now:</Muted>
      <View style={{ flexDirection: 'row', flexWrap: 'wrap', gap: 8 }}>
        {gws.map((g) => (
          <Button key={g.gateway} small kind="green" title={g.label || g.gateway} loading={busy === g.gateway} onPress={() => start(g)} />
        ))}
      </View>
      <Muted style={{ marginTop: 8 }}>Or pay by bank transfer below.</Muted>
      <Modal visible={!!checkout} animationType="slide" onRequestClose={() => setCheckout(null)}>
        <KeyboardRoom style={{ backgroundColor: C.navy, paddingTop: 30 }}>
          <View style={{ flexDirection: 'row', alignItems: 'center', padding: 10 }}>
            <Text style={{ color: '#fff', fontWeight: '800', flex: 1 }}>Secure payment</Text>
            <Button small kind="amber" title="Close" onPress={() => { setCheckout(null); if (onDone) onDone(); }} style={{ marginTop: 0 }} />
          </View>
          {checkout ? (
            <WebView
              style={{ flex: 1 }}
              originWhitelist={['*']}
              source={html ? { html } : { uri: checkout.url }}
              javaScriptEnabled
              domStorageEnabled
            />
          ) : null}
        </KeyboardRoom>
      </Modal>
    </View>
  );
}

/**
 * Pay pop-up. Online gateways appear only when KTM-WDC has set them up; bank transfer always works:
 * the client types the bank reference and KTM-WDC admin checks it.
 * pay = { title, amount, note, online: '/api/payments/<kind>/<id>/initiate', submit: async (reference) => message }
 */
export function BankPayModal({ pay, onClose, onDone }) {
  const [bank, setBank] = useState('');
  useEffect(() => { if (pay) bankDetails().then(setBank); }, [pay]);
  if (!pay) return null;
  const note = [
    pay.amount ? `Amount: ${money(pay.amount)}` : null,
    pay.note || null,
    bank ? `Bank transfer to: ${bank}` : 'Ask KTM-WDC for the bank account details.',
    'After transferring, type the bank reference below. KTM-WDC checks it and confirms by email.',
  ].filter(Boolean).join('\n\n');
  return (
    <FormModal
      visible={!!pay}
      title={pay.title || 'Pay'}
      note={note}
      extra={pay.online ? <OnlinePayButtons path={pay.online} onDone={() => { onClose(); if (onDone) onDone(); }} /> : null}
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
