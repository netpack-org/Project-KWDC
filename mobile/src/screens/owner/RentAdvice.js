// What similar spaces charge, so an owner can choose a fair rent.
import React, { useEffect, useState } from 'react';
import { View } from 'react-native';
import { get } from '../../api/client';
import { Button, C, Muted, P, money, tr } from '../../ui/kit';

export default function RentAdvice({ type, district, sqft, rent, onUse }) {
  const [d, setD] = useState(null);
  useEffect(() => {
    let alive = true;
    const timer = setTimeout(() => {
      get('/api/warehouses/rate-guidance', { space_type: type, district: String(district || '').trim() || 'Kathmandu', total_sqft: sqft > 0 ? sqft : 5000 })
        .then((x) => { if (alive) setD(x); }).catch(() => {});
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
