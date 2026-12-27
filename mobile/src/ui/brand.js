// The KTM-WDC look shared by both apps: blue gradient, curved top, arrow circles, list rows.
import React, { useId } from 'react';
import { Pressable, StyleSheet, Switch, View } from 'react-native';
import { Text } from './text';
import Svg, { Defs, LinearGradient, Path, Rect, Stop } from 'react-native-svg';
import { C, themed, tr, useTapLock } from './kit';
import { Icon } from './icons';

/** Fills its parent with the brand gradient. curve bends the bottom edge (page tops). */
export function Gradient({ curve = false, from = '#0f172a', to = '#24639c' }) {
  const id = `g${useId().replace(/[^a-zA-Z0-9]/g, '')}`;
  return (
    <Svg style={StyleSheet.absoluteFill} width="100%" height="100%" viewBox="0 0 100 100" preserveAspectRatio="none" pointerEvents="none">
      <Defs><LinearGradient id={id} x1="0" y1="0" x2="1" y2="0.35"><Stop offset="0" stopColor={from} /><Stop offset="1" stopColor={to} /></LinearGradient></Defs>
      {curve ? <Path d="M0 0 H100 V80 Q50 118 0 80 Z" fill={`url(#${id})`} /> : <Rect width="100" height="100" fill={`url(#${id})`} />}
    </Svg>
  );
}

export function ArrowCircle({ size = 36, light }) {
  return (
    <View style={{ width: size, height: size, borderRadius: size / 2, backgroundColor: light ? '#fff' : C.primary, alignItems: 'center', justifyContent: 'center' }}>
      <Icon name="right" size={size * 0.5} width={2.4} color={light ? '#0f172a' : C.primaryFg} />
    </View>
  );
}

/** Rows inside one outlined box. rows: [{icon, title, text, onPress, value, on, onChange, right}] */
export function ListGroup({ title, rows }) {
  const lock = useTapLock();
  const list = rows.filter(Boolean);
  if (!list.length) return null;
  return (
    <View style={{ marginBottom: 24 }}>
      {title ? <Text style={b.groupTitle}>{tr(title)}</Text> : null}
      <View style={b.group}>
        {list.map((r) => (
          <Pressable
            key={r.title} disabled={!r.onPress} onPress={lock(r.onPress)}
            accessibilityRole={r.onPress ? 'button' : undefined}
            style={({ pressed }) => [b.row, pressed && { opacity: 0.55 }]}
          >
            <Icon name={r.icon} size={26} color={r.danger ? C.red : C.icon} />
            <View style={{ flex: 1 }}>
              <Text style={[b.rowTitle, r.danger && { color: C.red }]}>{tr(r.title)}</Text>
              {r.text ? <Text style={b.rowText}>{tr(r.text)}</Text> : null}
            </View>
            {r.value ? <Text style={b.rowValue}>{tr(r.value)}</Text> : null}
            {r.right || null}
            {r.onChange ? (
              <Switch value={!!r.on} onValueChange={r.onChange} accessibilityLabel={String(tr(r.title))}
                trackColor={{ false: C.inputBorder, true: C.primary }} thumbColor="#ffffff" />
            ) : null}
            {r.onPress ? <Icon name="right" size={18} width={2.4} /> : null}
          </Pressable>
        ))}
      </View>
    </View>
  );
}

/** Facts in two columns: small grey word above, value below. pairs: [[label, value], ...] */
export function Facts({ pairs, light }) {
  const list = pairs.filter(Boolean);
  return (
    <View style={{ flexDirection: 'row', flexWrap: 'wrap', marginTop: 10 }}>
      {list.map(([label, value], i) => (
        <View key={label} style={{ width: '50%', marginTop: 10, alignItems: i % 2 ? 'flex-end' : 'flex-start' }}>
          <Text style={[b.factLabel, light && { color: 'rgba(255,255,255,0.8)' }]}>{tr(label)}</Text>
          <Text style={[b.factValue, i % 2 && { textAlign: 'right' }, light && { color: '#fff' }]}>{value === undefined || value === null || value === '' ? '-' : tr(String(value))}</Text>
        </View>
      ))}
    </View>
  );
}

const b = themed(() => StyleSheet.create({
  groupTitle: { fontSize: 16, color: C.text, marginBottom: 10 },
  group: { borderRadius: 24, borderWidth: 1, borderColor: C.border, backgroundColor: C.card, paddingVertical: 8 },
  row: { flexDirection: 'row', alignItems: 'center', gap: 16, paddingHorizontal: 18, paddingVertical: 13, minHeight: 60 },
  rowTitle: { fontSize: 16, color: C.text },
  rowText: { fontSize: 13.5, color: C.muted, marginTop: 1, lineHeight: 18 },
  rowValue: { fontSize: 14, color: C.muted },
  factLabel: { fontSize: 13, color: C.muted },
  factValue: { fontSize: 15.5, fontWeight: '500', color: C.text, marginTop: 2 },
}));
