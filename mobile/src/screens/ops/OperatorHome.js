import React from 'react';
import { Alert, Linking, View } from 'react-native';
import { get, post } from '../../api/client';
import { useApp } from '../../context';
import { Badge, Banner, Button, Card, H2, LoadState, Muted, P, Row, Screen, Tabs, confirm, money, useLoad } from '../../ui/kit';

export default function OperatorHome() {
  const { t } = useApp();
  return (
    <Tabs dark tabs={[
      { key: 'job', label: t('jobs'), render: () => <JobsTab /> },
      { key: 'me', label: t('profile'), render: () => <MeTab /> },
    ]} />
  );
}

function JobsTab() {
  const q = useLoad(() => get('/api/equipment/operator/active-job'));
  const d = q.data || {};
  const jobs = d.assigned_jobs || [];
  const open = d.open_jobs || [];

  async function setStatus(j, st) {
    const label = st === 'IN_PROGRESS' ? 'start work on' : 'finish';
    if (!(await confirm('Update job', `Do you want to ${label} ${j.job_ref}?`))) return;
    try {
      const r = await post(`/api/equipment/operator/jobs/${j.id}/status`, undefined, { status_str: st });
      Alert.alert('Done', r.message);
      q.reload();
    } catch (e) { Alert.alert('Could not update', e.message); }
  }

  return (
    <Screen onRefresh={q.reload} refreshing={q.loading}>
      <LoadState q={q} empty={!jobs.length && !open.length} emptyText="No machinery jobs assigned to you. Pull down to refresh." />
      {jobs.map((j) => {
        const st = String(j.status).toUpperCase();
        return (
          <Card key={j.id}>
            <View style={{ flexDirection: 'row', justifyContent: 'space-between' }}>
              <H2>{j.job_ref}</H2>
              <Badge text={j.status} />
            </View>
            <Row label="Machine" value={`${j.equipment_model} · ${j.equipment_type}`} />
            <Row label="Site" value={j.site_address} />
            <Row label="Duration" value={`${j.duration_units} × ${j.duration_type}`} />
            <View style={{ flexDirection: 'row', gap: 8, flexWrap: 'wrap' }}>
              <Button small kind="light" title="Navigate to site" onPress={() => Linking.openURL(`https://www.google.com/maps/search/?api=1&query=${encodeURIComponent(j.site_address || '')}`)} />
              {st === 'CONFIRMED' && <Button small kind="green" title="Start work" onPress={() => setStatus(j, 'IN_PROGRESS')} />}
              {st === 'IN_PROGRESS' && <Button small kind="green" title="Work finished" onPress={() => setStatus(j, 'COMPLETED')} />}
            </View>
          </Card>
        );
      })}
      {open.length ? (
        <>
          <H2 style={{ marginTop: 6 }}>Open jobs for your machine type</H2>
          <Banner kind="info">Ask your owner to assign one of these to you.</Banner>
          {open.map((j) => (
            <Card key={`o${j.id}`}>
              <P style={{ fontWeight: '800' }}>{j.job_ref}</P>
              <Muted>{j.equipment_model} · {j.site_address}</Muted>
              {j.base_cost_npr ? <Row label="Value" value={money(j.base_cost_npr)} /> : null}
            </Card>
          ))}
        </>
      ) : null}
    </Screen>
  );
}

function MeTab() {
  const { push, t, session } = useApp();
  const u = session.user || {};
  return (
    <Screen>
      <Card>
        <H2>{u.full_name}</H2>
        <Row label="Mobile" value={u.phone_number} />
        <Row label="Machine" value={u.assigned_equipment} />
        <Row label="Certificate" value={u.certification_no} />
      </Card>
      <Button kind="light" title={t('profile')} onPress={() => push('Profile', { title: t('profile') })} />
      <Muted style={{ textAlign: 'center', marginTop: 12 }}>Your owner can reset your PIN from their app.</Muted>
    </Screen>
  );
}
