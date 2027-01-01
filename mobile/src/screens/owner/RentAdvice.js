// What similar spaces charge, so an owner can choose a fair rent.
import React, { useEffect, useState } from 'react';
import { View } from 'react-native';
import { get } from '../../api/client';
import { Button, C, Field, Muted, P, money, tr } from '../../ui/kit';

export const LONG_RATES = [['M3', '3 months'], ['M6', '6 months'], ['Y1', '1 year or more']];

/** The rent a month for longer leases. They follow the 1-month rent less the usual discount until the owner types a price. */
export function LongRates({ rent, own, onChange, discount }) {
  const r = Number(rent) || 0;
  return (
    <View style={{ marginBottom: 6 }}>
      <P style={{ fontWeight: '600', marginBottom: 8 }}>Rent a month for longer leases</P>
      <View style={{ flexDirection: 'row', gap: 8 }}>
        {LONG_RATES.map(([k, label]) => <Field key={k} style={{ flex: 1 }} label={label} keyboardType="numeric" value={own[k] !== undefined ? own[k] : longRate(r, k, discount)} onChangeText={(v) => onChange({ ...own, [k]: v })} />)}
      </View>
      <Muted style={{ marginTop: -4, marginBottom: 10 }}>Longer leases are usually a little cheaper. Type your own price in any box to change it.</Muted>
    </View>
  );
}
const DISCOUNT = { M3: 3, M6: 5, Y1: 8 };
const longRate = (rent, k, discount) => (rent ? String(Math.round(rent * (100 - Number((discount || DISCOUNT)[k] || 0))) / 100) : '');
/** What to send: {M3, M6, Y1} as numbers. */
export const ownerRates = (rent, own, discount) => Object.fromEntries(LONG_RATES.map(([k]) => [k, parseFloat(own[k] !== undefined ? own[k] : longRate(Number(rent) || 0, k, discount)) || undefined]));

export default function RentAdvice({ type, district, sqft, rent, onUse, onDiscount }) {
  const [d, setD] = useState(null);
  useEffect(() => {
    let alive = true;
    const timer = setTimeout(() => {
      get('/api/warehouses/rate-guidance', { space_type: type, district: String(district || '').trim() || 'Kathmandu', total_sqft: sqft > 0 ? sqft : 5000 })
        .then((x) => { if (alive) { setD(x); if (onDiscount && x.discount_percent) onDiscount(x.discount_percent); } }).catch(() => {});
    }, 500);
    return () => { alive = false; clearTimeout(timer); };
  }, [type, district, sqft]);
  if (!d || !d.max_rate) return null;
  const n = Number(rent);
  const word = !(n > 0) ? null : n > d.max_rate ? 'Your rent is higher than similar spaces. It may take longer to find a client.'
    : n < d.min_rate ? 'Your rent is lower than similar spaces.' : 'Your rent is in the usual range.';
  return (
    <View style={{ borderRadius: 18, backgroundColor: C.soft, padding: 14, marginBottom: 14 }}>
      <Muted>{d.source === 'MARKET_DATA' ? 'Similar spaces on KTM-WDC' : 'Usual rent for this kind of space'}</Muted>
      <P style={{ fontWeight: '600' }}>{`${money(d.min_rate)} – ${money(d.max_rate)} ${tr('per sq.ft')}`}</P>
      {word ? <Muted>{word}</Muted> : null}
      {onUse && n !== d.suggested_rate ? <Button small kind="light" title={`Use ${money(d.suggested_rate)}`} onPress={() => onUse(String(d.suggested_rate))} style={{ marginTop: 10 }} /> : null}
    </View>
  );
}
