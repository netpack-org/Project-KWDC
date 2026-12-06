import React from 'react';
import { Alert, Image, Linking, ScrollView, View } from 'react-native';
import { get, post } from '../../api/client';
import { useApp } from '../../context';
import { Badge, Banner, Button, Card, H2, LoadState, Muted, P, Row, Screen, Tabs, confirm, money, useLoad } from '../../ui/kit';
import { absoluteUrl } from '../../api/client';
import { choosePhoto } from '../../ui/photo';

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

  async function addPhoto(j) {
    const url = await choosePhoto({ category: 'SITE_PHOTO' });
    if (!url) return;
    try {
      const r = await post(`/api/equipment/operator/jobs/${j.id}/photo`, { photo_url: url });
      Alert.alert('Saved', r.message);
      q.reload();
    } catch (e) { Alert.alert('Could not save photo', e.message); }
  }

  async function claim(j) {
    if (!(await confirm('Take this job?', `${j.job_ref} at ${j.site_address}`))) return;
    try {
      const r = await post(`/api/equipment/operator/jobs/${j.id}/claim`);
      Alert.alert('Done', r.message);
      q.reload();
    } catch (e) { Alert.alert('Could not take job', e.message); }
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
              {['CONFIRMED', 'IN_PROGRESS'].includes(st) && <Button small kind="light" title="Add site photo" onPress={() => addPhoto(j)} />}
            </View>
            {(j.site_photos || []).length ? (
              <ScrollView horizontal style={{ marginTop: 8 }}>
                {j.site_photos.map((p, i) => (
                  <Image key={`${p.url}-${i}`} source={{ uri: absoluteUrl(p.url) }} style={{ width: 90, height: 90, borderRadius: 8, marginRight: 6 }} />
                ))}
              </ScrollView>
            ) : null}
          </Card>
        );
      })}
      {open.length ? (
        <>
          <H2 style={{ marginTop: 6 }}>Open jobs for your machine type</H2>
          {!d.can_claim ? <Banner kind="info">Your owner assigns these jobs.</Banner> : null}
          {open.map((j) => (
            <Card key={`o${j.id}`}>
              <P style={{ fontWeight: '800' }}>{j.job_ref}</P>
              <Muted>{j.equipment_model} · {j.site_address}</Muted>
              <Row label="Duration" value={`${j.duration_units} × ${j.duration_type}`} />
              {j.base_cost_npr ? <Row label="Value" value={money(j.base_cost_npr)} /> : null}
              {d.can_claim ? <Button small kind="green" title="Take this job" onPress={() => claim(j)} /> : null}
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
