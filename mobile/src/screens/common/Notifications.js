import React from 'react';
import { get, post } from '../../api/client';
import { Button, Card, LoadState, Muted, P, Screen, shortDate, useLoad } from '../../ui/kit';

export default function Notifications() {
  const q = useLoad(() => get('/api/warehouses/notifications'));
  const list = (q.data && q.data.notifications) || [];
  async function readAll() {
    try { await post('/api/warehouses/notifications/read-all'); } catch (e) { /* ignore */ }
    q.reload();
  }
  return (
    <Screen onRefresh={q.reload} refreshing={q.loading}>
      {list.some((n) => !n.is_read) && <Button small kind="light" title="Mark all as read" onPress={readAll} style={{ marginBottom: 10 }} />}
      <LoadState q={q} empty={!list.length} emptyText="No notifications yet." />
      {list.map((n) => (
        <Card key={n.id} style={!n.is_read ? { borderColor: '#f59e0b' } : null}>
          <P style={{ fontWeight: '800' }}>{n.title}</P>
          <Muted>{n.message}</Muted>
          <Muted style={{ marginTop: 6, fontSize: 11 }}>{shortDate(n.created_at)}</Muted>
        </Card>
      ))}
    </Screen>
  );
}
