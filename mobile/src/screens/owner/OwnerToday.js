// The warehouse owner's first page: money this month, how full each space is, leases ending, repairs.
import React from 'react';
import { Pressable, StyleSheet, View } from 'react-native';
import { Text } from '../../ui/text';
import { get } from '../../api/client';
import { useApp } from '../../context';
import { ArrowCircle, Facts, Gradient } from '../../ui/brand';
import { ActionCard } from '../../ui/fx';
import { C, Card, LoadState, Muted, Screen, money, themed, tr, useLoad } from '../../ui/kit';

/** What a waiting KYC asks of the person. Nothing when it is approved. */
export function KycCard({ status, why = 'KTM-WDC needs your citizenship and bank details before you can list a space and be paid.' }) {
  const { push, t } = useApp();
  if (!status || status === 'VERIFIED') return null;
  const waiting = status === 'UNDER_REVIEW' || status === 'SUBMITTED';
  return (
    <ActionCard
      tone={waiting ? 'info' : 'warn'} icon={waiting ? 'clock' : 'user'} title={waiting ? 'KYC is being checked' : 'Finish your KYC'}
      text={waiting ? 'KTM-WDC will tell you when it is approved.' : why}
      actions={[{ label: 'Open', onPress: () => push('Kyc', { title: t('kyc') }) }]} arrow
    />
  );
}

export default function OwnerToday() {
  const { push, openTab } = useApp();
  const q = useLoad(() => get('/api/app/owner-today'));
  const d = q.data;
  const m = (d && d.money) || {};
  // The emptiest first: those are the ones that could earn more.
  const spaces = [...((d && d.spaces) || [])].sort((a, b) => (Number(a.occupancy_percent) || 0) - (Number(b.occupancy_percent) || 0));
  const ending = (d && d.leases_ending) || [];
  const repairs = (d && d.repairs) || [];
  const urgent = repairs.filter((r) => r.urgent);
  return (
    <Screen onRefresh={q.reload} refreshing={q.loading} style={{ paddingTop: 18 }}>
      <LoadState q={q} kind="home" />
      {d ? (
        <View>
          <Pressable onPress={() => openTab('payouts')} accessibilityRole="button" style={({ pressed }) => [s.hero, pressed && { opacity: 0.9 }]}>
            <Gradient />
            <View style={s.between}>
              <View style={{ flex: 1 }}>
                <Text style={s.heroSmall}>{tr('Paid to you this month')}</Text>
                <Text style={s.heroBig} numberOfLines={1} adjustsFontSizeToFit>{money(m.paid_this_month_npr)}</Text>
              </View>
              <ArrowCircle light />
            </View>
            <Facts light pairs={[['Coming to you', money(m.waiting_npr)], ['Paid so far', money(m.paid_total_npr)]]} />
          </Pressable>

          <KycCard status={d.kyc_status} />

          <View style={[s.between, { marginTop: 8, marginBottom: 12 }]}>
            <Text style={s.h2}>{tr('Needs you')}</Text>
            <Muted>{tr(urgent.length + ending.length ? `${urgent.length + ending.length} things` : 'All clear')}</Muted>
          </View>
          {urgent.map((r) => (
            <ActionCard key={r.id} tone="warn" icon="tools" title={r.title} text={`${tr('Urgent repair')} · ${r.warehouse_title}`}
              actions={[{ label: 'Open', onPress: () => push('FacilityHealth', { title: 'Facility health' }) }]} arrow />
          ))}
          {ending.map((l) => (
            <ActionCard key={l.lease_ref} tone={l.days_left < 0 ? 'warn' : 'plain'} icon="clock"
              title={l.days_left < 0 ? 'Lease has ended' : l.days_left === 0 ? 'Lease ends today' : `Lease ends in ${l.days_left} days`}
              text={`${l.warehouse_title} · ${l.space_text} · ${l.ends}`}
              actions={[{ label: 'Open', onPress: () => openTab('leases') }]} arrow />
          ))}
          {!urgent.length && !ending.length ? (
            <ActionCard tone="ok" icon="check" title="Nothing needs you right now" text="No urgent repairs, and no lease ends in the next 30 days." />
          ) : null}
          {repairs.length > urgent.length ? (
            <ActionCard icon="tools" title="Other repairs" text={`${repairs.length - urgent.length} ${tr('being looked after')}`}
              actions={[{ label: 'Open', onPress: () => push('FacilityHealth', { title: 'Facility health' }) }]} arrow />
          ) : null}

          <Text style={[s.h2, { marginTop: 10, marginBottom: 12 }]}>{tr('How full your spaces are')}</Text>
          {spaces.length ? (
            <Card onPress={() => openTab('listings')} style={{ gap: 18 }}>
              {spaces.slice(0, 6).map((w) => <FullBar key={w.id} w={w} />)}
              {spaces.length > 6 ? <Text style={s.name}>{`${tr('Show all my spaces')} (${spaces.length})`}</Text> : null}
            </Card>
          ) : (
            <ActionCard icon="warehouse" title="List your first space" text="KTM-WDC visits it, then clients can lease it."
              actions={[{ label: 'Open', onPress: () => push('NewListing', { title: 'List a new space', onCreated: q.reload }) }]} arrow />
          )}
        </View>
      ) : null}
    </Screen>
  );
}

function FullBar({ w }) {
  const pct = Math.max(0, Math.min(100, Math.round(Number(w.occupancy_percent) || 0)));
  const free = w.places && w.places.places
    ? `${Number(w.places.places - w.places.places_leased).toLocaleString('en-IN')} ${tr('pallet places free')}`
    : `${Math.max(0, Math.round(Number(w.total_sqft || 0) - Number(w.occupied_sqft || 0))).toLocaleString('en-IN')} ${tr('sq.ft free')}`;
  const state = !w.is_approved ? tr('Waiting for approval') : w.is_on_maintenance_hold ? tr('Paused') : free;
  return (
    <View>
      <View style={s.between}>
        <Text style={s.name} numberOfLines={1}>{w.title}</Text>
        <Text style={s.pct}>{w.is_approved ? `${pct}%` : '-'}</Text>
      </View>
      <View style={s.track}><View style={[s.fill, { width: `${w.is_approved ? pct : 0}%` }]} /></View>
      <Muted>{state}</Muted>
    </View>
  );
}

const s = themed(() => StyleSheet.create({
  hero: { borderRadius: 26, padding: 20, marginBottom: 14, overflow: 'hidden', backgroundColor: C.navy },
  heroSmall: { color: '#cbd5e1', fontSize: 14 },
  heroBig: { color: '#fff', fontSize: 30, fontWeight: '600', marginTop: 2 },
  h2: { fontSize: 19, fontWeight: '600', color: C.text },
  between: { flexDirection: 'row', justifyContent: 'space-between', alignItems: 'center', gap: 8 },
  name: { fontSize: 15.5, color: C.text, flex: 1 },
  pct: { fontSize: 15.5, fontWeight: '600', color: C.text },
  track: { height: 8, borderRadius: 4, backgroundColor: C.soft, overflow: 'hidden', marginVertical: 7 },
  fill: { height: 8, borderRadius: 4, backgroundColor: C.primary },
}));
