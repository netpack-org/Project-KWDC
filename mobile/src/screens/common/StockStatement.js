import React, { useState } from 'react';
import { Alert, Linking, View } from 'react-native';
import { Text } from '../../ui/text';
import { absoluteUrl, get, post } from '../../api/client';
import { Button, C, Card, Choice, LoadState, Muted, P, Row, Screen, money, tr, useLoad } from '../../ui/kit';

const PERIODS = [{ value: 'all', label: 'All' }, { value: '30', label: 'Last 30 days' }, { value: '7', label: 'Last 7 days' }];
const dayAgo = (n) => new Date(Date.now() - n * 86400000).toISOString().slice(0, 10);

/** Stock statement: before, + in / - out, after, for every check-in and every truck out.
    Clients see their goods, in-charges the goods in their warehouses. */
export default function StockStatement({ stockItemId, warehouseId, clientId }) {
  const [period, setPeriod] = useState('all');
  const [who, setWho] = useState(clientId || 0);
  const filters = { stock_item_id: stockItemId, warehouse_id: warehouseId, date_from: period === 'all' ? undefined : dayAgo(Number(period)) };
  const q = useLoad(() => get('/api/stock/statement', filters), [stockItemId, warehouseId, period]);
  const all = (q.data && q.data.items) || [];
  const clients = [...new Map(all.map((i) => [i.client_id, i.client_name])).entries()];
  const items = who ? all.filter((i) => i.client_id === who) : all;
  const sum = (k) => items.reduce((a, i) => a + Number(i[k] || 0), 0);

  async function download() {
    try {
      const r = await post('/api/labels/statement/link', { ...filters, client_id: who || undefined });
      const at = r.url.indexOf('/api/labels');
      await Linking.openURL(at >= 0 ? absoluteUrl(r.url.slice(at)) : r.url);
    } catch (e) { Alert.alert('Could not open', e.message); }
  }

  return (
    <Screen onRefresh={q.reload} refreshing={q.loading}>
      <Choice value={period} onChange={setPeriod} options={PERIODS} />
      {clients.length > 1 ? (
        <Choice label="Client" value={who} onChange={setWho} options={[{ value: 0, label: 'All' }, ...clients.map(([id, name]) => ({ value: id, label: name || `#${id}` }))]} />
      ) : null}
      <LoadState q={q} empty={!items.length} emptyText="No stock movements yet." />
      {items.length ? (
        <Card>
          <Row label="Opening stock" value={sum('opening')} />
          <Row label="Came in" value={`+${sum('total_in')}`} />
          <Row label="Went out" value={`−${sum('total_out')}`} />
          <Row label="Closing stock" value={sum('closing')} strong />
          <Row label="Value now" value={money(items.reduce((a, i) => a + i.now_in_warehouse * i.unit_value_npr, 0))} />
          <Button small kind="light" title="⬇ Download statement" onPress={download} />
        </Card>
      ) : null}
      {items.map((i) => (
        <Card key={i.stock_item_id}>
          <P style={{ fontWeight: '800' }}>{i.item_name}</P>
          <Muted>{`${i.sku_code} · ${i.warehouse_title}${clients.length > 1 ? ` · ${i.client_name}` : ''}`}</Muted>
          <Row label="Stock now" value={i.now_in_warehouse} strong />
          {i.on_hold ? <Row label="On hold (going out)" value={i.on_hold} /> : null}
          {i.coming_in ? <Row label="Coming in" value={i.coming_in} /> : null}
          <Row label="Opening stock" value={i.opening} />
          {i.lines.map((ln) => (
            <View key={ln.id} style={{ borderTopWidth: 1, borderColor: C.border, paddingVertical: 6 }}>
              <View style={{ flexDirection: 'row', justifyContent: 'space-between' }}>
                <Text style={{ fontWeight: '800', color: ln.in ? C.green : C.red }}>{`${tr(ln.kind)} ${ln.in ? `+${ln.in}` : `−${ln.out}`}`}</Text>
                <Text style={{ color: C.text, fontWeight: '700' }}>{`${ln.before} → ${ln.after}`}</Text>
              </View>
              <Muted>{`${ln.date}${ln.gate_pass ? ` · ${ln.gate_pass}` : ''}`}</Muted>
            </View>
          ))}
          <Row label="Closing stock" value={i.closing} strong />
        </Card>
      ))}
    </Screen>
  );
}
