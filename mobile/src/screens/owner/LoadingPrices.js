import React, { useState } from 'react';
import { Alert } from 'react-native';
import { get, put } from '../../api/client';
import { Button, Card, FormModal, LoadState, Muted, P, Row, Screen, Section, useLoad } from '../../ui/kit';
import { KINDS, Payments, priceList } from '../../ui/handling';

const FIELDS = ['in', 'out'].flatMap((s) => KINDS.map(([k, l]) => ({ key: `${s}_${k}`, label: `${s === 'in' ? 'Unloading' : 'Loading'}: one ${l} (Rs.)` })));

/* The owner's own prices for loading and unloading trucks, and what was received. */
export default function LoadingPrices() {
  const q = useLoad(() => get('/api/handling/warehouses'));
  const pays = useLoad(() => get('/api/handling/charges'));
  const [edit, setEdit] = useState(null);
  const list = q.data || [];

  async function save(v) {
    if (!edit) return; // a second tap while the window closes
    const body = {};
    FIELDS.forEach((f) => {
      const t = String(v[f.key] || '').replace(/,/g, '').trim();
      const n = t === '' ? null : Number(t);
      if (n !== null && !(n >= 0 && n <= 100000)) throw new Error('A price is a number from 0 to 1,00,000.');
      body[f.key] = n;
    });
    const r = await put(`/api/handling/warehouses/${edit.id}/rates`, body);
    setEdit(null);
    q.reload();
    Alert.alert('Saved', r.message);
  }

  return (
    <Screen onRefresh={() => Promise.all([q.reload(), pays.reload()])} refreshing={q.loading}>
      <Muted style={{ marginBottom: 12 }}>Set what your workers charge for a truck. The client pays your in-charge before the truck leaves. KTM-WDC takes no share.</Muted>
      <LoadState q={q} empty={!list.length} emptyText="You have no warehouse yet." />
      {list.map((w) => (
        <Card key={w.id}>
          <P style={{ fontWeight: '800', fontSize: 16 }}>{w.title}</P>
          <Row label="Unloading (in)" value={priceList(w.rates, 'in') || 'Free'} />
          <Row label="Loading (out)" value={priceList(w.rates, 'out') || 'Free'} />
          <Button small title={w.has_prices ? 'Change prices' : 'Set prices'} onPress={() => setEdit(w)} />
        </Card>
      ))}
      <Section title="Loading payments"><Payments q={pays} /></Section>
      <FormModal visible={!!edit} title={edit ? edit.title : ''}
        note="Leave a price empty if it is free. A full pallet never costs more than its boxes one by one. Trucks already booked keep the old price."
        fields={FIELDS.map((f) => ({ ...f, keyboardType: 'numeric', placeholder: 'Free', default: edit && edit.rates[f.key] != null ? edit.rates[f.key] : '' }))}
        submitLabel="Save prices" onSubmit={save} onClose={() => setEdit(null)} />
    </Screen>
  );
}
