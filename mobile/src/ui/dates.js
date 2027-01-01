// A date box with a pop-up calendar. Typing 20260912 becomes 2026-09-12. No extra phone module is needed.
import React, { useState } from 'react';
import { Modal, Pressable, View } from 'react-native';
import { Text } from './text';
import { Button, C, Field, tr } from './kit';
import { Icon } from './icons';

const two = (n) => String(n).padStart(2, '0');
const iso = (y, m, d) => `${y}-${two(m)}-${two(d)}`;
/** Today in Nepal, whatever the phone's own time zone is. */
export const today = () => new Date(Date.now() + 345 * 60000).toISOString().slice(0, 10);
const real = (x) => {
  const p = /^(\d{4})-(\d{2})-(\d{2})$/.exec(x || '');
  if (!p) return false;
  const d = new Date(Date.UTC(+p[1], p[2] - 1, +p[3]));
  return d.getUTCMonth() === p[2] - 1 && d.getUTCDate() === +p[3];
};
/** What is typed -> what stands in the box. */
function typed(x) {
  const only = x.replace(/\D/g, '').slice(0, 8);
  return only.length === 8 ? `${only.slice(0, 4)}-${only.slice(4, 6)}-${only.slice(6)}` : x.replace(/[^\d-]/g, '').slice(0, 10);
}
/** '' when the date can be used, else why not. min and max are YYYY-MM-DD. */
export function dateProblem(x, { min, max } = {}) {
  if (!x) return '';
  if (!real(x)) return 'Write the date like 2027-01-31.';
  if (min && x < min) return 'The date cannot be before today.';
  if (max && x > max) return 'The date cannot be after today.';
  return '';
}

const MONTHS = ['January', 'February', 'March', 'April', 'May', 'June', 'July', 'August', 'September', 'October', 'November', 'December'];

/** min / max: "today" or YYYY-MM-DD. */
export function DateField({ label, value, onChange, min, max, hint }) {
  const lim = { min: min === 'today' ? today() : min, max: max === 'today' ? today() : max };
  const [open, setOpen] = useState(false);
  const wrong = value && value.length >= 10 ? dateProblem(value, lim) : '';
  return (
    <View>
      <View style={{ flexDirection: 'row', alignItems: 'flex-end', gap: 10 }}>
        <Field style={{ flex: 1 }} label={label} value={value} onChangeText={(x) => onChange(typed(x))} keyboardType="number-pad" maxLength={10} placeholder="e.g. 20270131" hint={hint} />
        <Pressable onPress={() => setOpen(true)} accessibilityRole="button" accessibilityLabel={tr('Open the calendar')}
          style={{ width: 52, height: 52, borderRadius: 14, borderWidth: 1, borderColor: C.inputBorder, backgroundColor: C.inputBg, alignItems: 'center', justifyContent: 'center', marginBottom: hint ? 32 : 12 }}>
          <Icon name="calendar" size={24} color={C.icon} />
        </Pressable>
      </View>
      {wrong ? <Text style={{ color: C.red, fontSize: 13, marginTop: -6, marginBottom: 12 }}>{tr(wrong)}</Text> : null}
      {open ? <Calendar value={real(value) ? value : ''} {...lim} onClose={() => setOpen(false)} onPick={(d) => { onChange(d); setOpen(false); }} /> : null}
    </View>
  );
}

function Calendar({ value, min, max, onPick, onClose }) {
  const first = value || (min && min > today() ? min : today());
  const [at, setAt] = useState({ y: +first.slice(0, 4), m: +first.slice(5, 7) });
  const go = (by) => setAt(({ y, m }) => { const t = y * 12 + m - 1 + by; return { y: Math.floor(t / 12), m: (t % 12) + 1 }; });
  const days = new Date(Date.UTC(at.y, at.m, 0)).getUTCDate();
  const cells = [...Array(new Date(Date.UTC(at.y, at.m - 1, 1)).getUTCDay()).fill(0), ...Array.from({ length: days }, (_, i) => i + 1)];
  while (cells.length % 7) cells.push(0);
  const arrow = (icon, by, label) => (
    <Pressable onPress={() => go(by)} hitSlop={8} accessibilityRole="button" accessibilityLabel={tr(label)} style={{ width: 44, height: 44, borderRadius: 22, alignItems: 'center', justifyContent: 'center', backgroundColor: C.soft }}>
      <Icon name={icon} size={20} color={C.text} />
    </Pressable>
  );
  return (
    <Modal visible transparent animationType="fade" onRequestClose={onClose}>
      <Pressable onPress={onClose} style={{ flex: 1, backgroundColor: C.overlay, justifyContent: 'center', padding: 20 }}>
        <Pressable onPress={() => {}} style={{ backgroundColor: C.card, borderRadius: 26, padding: 18 }}>
          <View style={{ flexDirection: 'row', alignItems: 'center', justifyContent: 'space-between', marginBottom: 12 }}>
            {arrow('left', -1, 'Month before')}
            <Text style={{ fontSize: 18, fontWeight: '600', color: C.text }}>{`${tr(MONTHS[at.m - 1])} ${at.y}`}</Text>
            {arrow('right', 1, 'Next month')}
          </View>
          <View style={{ flexDirection: 'row', flexWrap: 'wrap' }}>
            {['Su', 'Mo', 'Tu', 'We', 'Th', 'Fr', 'Sa'].map((d) => <Text key={d} style={{ width: '14.28%', textAlign: 'center', fontSize: 13, color: C.muted, marginBottom: 6 }}>{tr(d)}</Text>)}
            {cells.map((d, i) => {
              const x = d ? iso(at.y, at.m, d) : '';
              const off = !d || (min && x < min) || (max && x > max);
              const on = x && x === value;
              return (
                <Pressable key={i} disabled={!!off} onPress={() => onPick(x)} accessibilityRole={d ? 'button' : undefined} accessibilityLabel={x || undefined}
                  style={{ width: '14.28%', height: 44, alignItems: 'center', justifyContent: 'center' }}>
                  <View style={{ width: 40, height: 40, borderRadius: 20, alignItems: 'center', justifyContent: 'center', backgroundColor: on ? C.primary : 'transparent', borderWidth: x === today() && !on ? 1 : 0, borderColor: C.muted }}>
                    <Text style={{ fontSize: 16, color: on ? C.primaryFg : C.text, opacity: off ? 0.3 : 1 }}>{d || ''}</Text>
                  </View>
                </Pressable>
              );
            })}
          </View>
          <Button small kind="light" title="Cancel" onPress={onClose} style={{ marginTop: 12 }} />
        </Pressable>
      </Pressable>
    </Modal>
  );
}
