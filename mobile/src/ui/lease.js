// How long a lease runs: days, weeks, months or years, the same choices as on the website.
import React from 'react';
import { View } from 'react-native';
import { Choice, Field, Muted, money, tr } from './kit';

const set = (type, label, one, values) => ({ type, label, choices: values.map((v) => ({ value: v, label: `${v} ${one}${v > 1 ? 's' : ''}` })) });
/** When the warehouse is not known yet. */
export const LENGTHS = [set('DAILY', 'Days', 'day', [3, 7]), set('WEEKLY', 'Weeks', 'week', [2, 3]), set('MONTHLY', 'Months', 'month', [1, 3, 6, 12]), set('YEARLY', 'Years', 'year', [1, 2])];

/** The choice inside the options; falls back to one that exists (3 months if it can). */
export function pickOf(v, options) {
  const list = options && options.length ? options : LENGTHS;
  if (v.type === 'OTHER') return v;
  const g = list.find((o) => o.type === v.type) || list.find((o) => o.type === 'MONTHLY') || list[0];
  const c = g.choices.find((x) => x.value === v.value) || (g.type === 'MONTHLY' && g.choices.find((x) => x.value === 3)) || g.choices[0];
  return { ...c, type: g.type };
}

/** value: {type, value, text}. options: lease_options of a warehouse. unitPrice: 1-month price of one place or bay (else prices are per sq.ft). */
export function LeaseLength({ options, value, onChange, unitPrice, noOther, label = 'How long?' }) {
  const list = options && options.length ? options : LENGTHS;
  const cur = pickOf(value, list);
  const g = list.find((o) => o.type === cur.type);
  const price = (c) => (unitPrice && c.share ? unitPrice * c.share : c.rate);
  const pick = (type, v) => onChange(type === 'OTHER' ? { type, text: value.text || '' } : pickOf({ type, value: v }, list));
  return (
    <View>
      <Choice label={label} value={cur.type} onChange={(type) => pick(type)} options={[...list.map((o) => ({ value: o.type, label: o.label })), ...(noOther ? [] : [{ value: 'OTHER', label: 'Another length' }])]} />
      {g ? (
        <View>
          <Choice label={`How many ${g.label.toLowerCase()}?`} value={cur.value} onChange={(v) => pick(g.type, v)}
            options={g.choices.map((c) => ({ value: c.value, label: price(c) ? `${tr(c.label)} · ${money(price(c))}` : c.label }))} />
          {price(g.choices[0]) ? <Muted style={{ marginTop: -4, marginBottom: 12 }}>{`${unitPrice ? 'Price for each one' : 'Price per sq.ft'} for one ${g.choices[0].per || 'month'}, VAT included.`}</Muted> : null}
          {g.type === 'DAILY' ? <Muted style={{ marginTop: -4, marginBottom: 12 }}>1 to 3 days are charged as 3 days, 4 to 7 days as 7 days.</Muted> : null}
        </View>
      ) : (
        <Field label="Please specify *" value={value.text || ''} onChangeText={(text) => onChange({ type: 'OTHER', text })} multiline maxLength={400} placeholder="e.g. 3 years from March" hint="KTM-WDC will contact you about this." />
      )}
    </View>
  );
}
