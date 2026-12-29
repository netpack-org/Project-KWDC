import React, { useEffect, useRef } from 'react';
import { View } from 'react-native';
import { get } from '../api/client';
import { estimate, kgOf, show, suggest, tooSmall } from '../load';
import { Banner, Button, Choice, Field, Muted, useLoad } from './kit';

/** Weight to send with the order: what was typed, else the estimate from the goods. */
export function loadKg(weight, goods, guess) {
  return kgOf(weight) || (guess || estimate(goods) || {}).kg || undefined;
}

/**
 * Weight box + vehicle size. The size that fits is chosen by itself, until the client taps another one.
 * goods: what they typed ("40 bags cement"), or guess: {kg} worked out from the stock list.
 */
export function LoadPicker({ goods, guess, weight, onWeight, value, onChange, options, label = 'Vehicle' }) {
  const sizes = useLoad(() => get('/api/freight/vehicle-sizes')).data;
  const list = Array.isArray(sizes) ? sizes : null;
  const own = useRef(false);            // true once the client picked a size
  const typed = kgOf(weight);
  const est = typed ? null : guess || estimate(goods);
  const kg = typed || (est ? est.kg : 0);
  const best = suggest(kg, list);
  const bestSize = best ? best.size : null;
  useEffect(() => { if (bestSize && !own.current) onChange(bestSize); }, [bestSize]);
  const name = (size) => (options.find((o) => o.value === size) || {}).label || size;
  const small = tooSmall(value, kg, list);

  return (
    <View>
      <Field label="Weight (kg)" value={weight} onChangeText={onWeight} placeholder={est ? `About ${show(est.kg)} kg` : 'e.g. 800'} />
      {est ? <Muted style={{ marginTop: -4, marginBottom: 10 }}>{est.count ? `We count ${show(est.count)} × ${est.each} kg = ${show(est.kg)} kg. Type the weight if it is different.` : `We count ${show(est.kg)} kg. Type the weight if it is different.`}</Muted> : null}
      <Choice label={label} value={value} onChange={(v) => { own.current = true; onChange(v); }} options={options} />
      {best && best.more ? <Banner kind="warn">{`${show(kg)} kg is more than one vehicle carries. Please make more than one booking.`}</Banner>
        : best && value === bestSize ? <Muted style={{ marginBottom: 8 }}>{`✓ ${name(bestSize)} fits ${show(kg)} kg. For light but big goods, choose a bigger one.`}</Muted>
        : best ? (
          <View style={{ marginBottom: 8 }}>
            {small ? <Banner kind="warn">{`${name(value)} is too small for ${show(kg)} kg.`}</Banner> : null}
            <Button small kind="light" title={`Use ${name(bestSize)} (fits ${show(kg)} kg)`} onPress={() => { own.current = false; onChange(bestSize); }} />
          </View>
        ) : <Muted style={{ marginBottom: 8 }}>Type the weight and we choose the vehicle that fits.</Muted>}
    </View>
  );
}
