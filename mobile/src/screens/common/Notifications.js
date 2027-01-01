import React from 'react';
import { get, post } from '../../api/client';
import { useApp } from '../../context';
import { Button, Card, LoadState, Muted, P, Screen, shortDate, useLoad } from '../../ui/kit';

// Where a notification takes you. First match wins; text = "EVENT_TYPE RELATED_TYPE".
// tab: a tab on the home screen; screen: a screen opened on top of it.
const ROUTES = {
  commercial_client: [
    [/PAYMENT|INVOICE|LEASE_BILL|REFUND/, { screen: 'Invoices', title: 'Invoices' }],
    [/INSURANCE|CLAIM/, { screen: 'Insurance', title: 'Insurance' }],
    [/GATE_PASS|ARRIVAL|STOCK|INBOUND_ASSIST/, { tab: 'stock' }], [/KYC/, { screen: 'Kyc', title: 'KYC' }], [/FREIGHT|DISPATCH/, { tab: 'freight' }], [/EQUIPMENT/, { tab: 'machinery' }],
    [/BOOKING|LEASE|REQUEST|CONTRACT|SLA|STORAGE/, { tab: 'space' }],
  ],
  property_owner: [
    [/REPAIR|INCIDENT|SOS|CHECKLIST|TEMPERATURE|SHIFT/, { screen: 'FacilityHealth', title: 'Facility health' }],
    [/PAYOUT/, { tab: 'payouts' }], [/LEASE|BOOKING/, { tab: 'leases' }], [/STORAGE|WAREHOUSE|KYC|CHANGES/, { tab: 'listings' }],
  ],
  fleet_partner: [[/COMMISSION|PAYOUT|PAYMENT/, { tab: 'earnings' }], [/FREIGHT|DISPATCH|ORDER/, { tab: 'jobs' }], [/VEHICLE|DRIVER|KYC/, { tab: 'fleet' }]],
  equipment_owner: [[/COMMISSION|PAYOUT|PAYMENT/, { screen: 'EquipmentEarnings', title: 'Earnings' }], [/MACHINE_/, { tab: 'machines' }], [/EQUIPMENT|JOB|RENTAL/, { tab: 'jobs' }], [/OPERATOR/, { tab: 'operators' }]],
  warehouse_incharge: [
    [/SITE_/, { tab: 'sites' }],
    [/GATE_PASS|ARRIVAL|INBOUND_ASSIST/, { tab: 'gate' }], [/STOCK/, { tab: 'stock' }], [/SHIFT|HANDOVER/, { tab: 'shift' }],
    [/REPAIR|CHECKLIST|TEMPERATURE|INCIDENT|SOS|REPORT/, { tab: 'log' }],
  ],
};

export function routeFor(role, n) {
  const text = `${n.event_type || ''} ${n.related_type || ''}`.toUpperCase();
  const rule = (ROUTES[role] || []).find(([re]) => re.test(text));
  return rule ? rule[1] : null;
}

export default function Notifications() {
  const { session, pop, push, openTab } = useApp();
  const role = session && session.user && session.user.user_role;
  const q = useLoad(() => get('/api/warehouses/notifications'));
  const list = (q.data && q.data.notifications) || [];
  async function readAll() {
    try { await post('/api/warehouses/notifications/read-all'); } catch (e) { /* ignore */ }
    q.reload();
  }
  async function open(n) {
    if (!n.is_read) { try { await post(`/api/warehouses/notifications/${n.id}/read`); } catch (e) { /* ignore */ } }
    const r = routeFor(role, n);
    if (!r) { q.reload(); return; }
    pop();
    if (r.tab) openTab(r.tab);
    if (r.screen) push(r.screen, { title: r.title });
  }
  return (
    <Screen onRefresh={q.reload} refreshing={q.loading}>
      {list.some((n) => !n.is_read) && <Button small kind="light" title="Mark all as read" onPress={readAll} style={{ marginBottom: 10 }} />}
      <LoadState q={q} empty={!list.length} emptyText="No notifications yet." />
      {list.map((n) => {
        const r = routeFor(role, n);
        return (
          <Card key={n.id} onPress={() => open(n)} style={!n.is_read ? { borderColor: '#f59e0b' } : null}>
            <P style={{ fontWeight: '800' }}>{n.title}</P>
            <Muted>{n.message}</Muted>
            <Muted style={{ marginTop: 6, fontSize: 11 }}>{shortDate(n.created_at)}{r ? '  ·  Tap to open ›' : ''}</Muted>
          </Card>
        );
      })}
    </Screen>
  );
}
