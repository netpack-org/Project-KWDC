import React, { useMemo, useState } from 'react';
import { Linking, ScrollView, View } from 'react-native';
import { get, post } from '../../api/client';
import Menu from '../common/Menu';
import { useApp } from '../../context';
import {
  Badge, Banner, Button, C, Card, Choice, Field, H2, LoadState, Muted, P, Row, Screen, Section, Tabs, Thumb, money, shortDate, useAction, useLive, useLoad,
} from '../../ui/kit';
import { BankPayModal } from '../../ui/pay';
import { StockTab } from './ClientStock';
import { RentRing, TodayTab } from './ClientToday';
import { daysUntil } from '../../ui/fx';
import { AreaBand, ArrowCircle, Facts } from '../../ui/brand';
import { FavStar } from './Booking';
import { KycCard } from '../owner/OwnerToday';
import { freeText, spaceText } from '../../ui/space';
import { search } from '../../search';

export default function ClientHome() {
  const { t } = useApp();
  return (
    <Tabs tabs={[
      { key: 'today', label: t('today'), render: () => <TodayTab /> },
      { key: 'space', label: t('mySpace'), render: () => <MySpaceTab /> },
      { key: 'stock', label: t('stock'), render: () => <StockTab /> },
      { key: 'freight', label: t('freight'), render: () => <FreightTab /> },
      { key: 'more', label: t('more'), render: () => <MoreTab /> },
      { key: 'storage', label: 'Find space', hidden: true, render: () => <StorageTab /> },
      { key: 'machinery', label: t('machinery'), hidden: true, render: () => <MachineryTab /> },
    ]} />
  );
}

ClientHome.menuTab = 'more';

/** PAYMENT_SUBMITTED -> Payment submitted */
const words = (x) => { const w = String(x || '-').replace(/_/g, ' ').toLowerCase(); return w.charAt(0).toUpperCase() + w.slice(1); };

/** Free space and price. A Racked Warehouse shows one line for each way to lease it. */
export function WaysToLease({ w }) {
  if (!w.uses_bays) {
    return (
      <View>
        <Row label={w.is_shared === false ? 'Leased as a whole' : 'Available'} value={`${Number((w.is_full ? w.total_sqft : w.available_sqft) || 0).toLocaleString('en-IN')} sq.ft`} />
        <Row label="Rate" value={`${money(w.monthly_rate_per_sqft)} / sq.ft / month`} strong={w.is_shared !== false} />
        {w.is_shared === false ? <Row label="Rent for all of it" value={`${money(Math.round((w.is_full ? w.total_sqft : w.available_sqft) * w.monthly_rate_per_sqft))} / month`} strong /> : null}
      </View>
    );
  }
  if (!(w.offers || []).length) return <Muted>Nothing free here right now</Muted>;
  return <View>{w.offers.map((o) => <Row key={o.unit} label={freeText(o)} value={o.price_text} strong />)}</View>;
}

/* ---------------- Storage marketplace ---------------- */
function StorageTab() {
  const { push, session } = useApp();
  const [show, setShow] = useState('ALL');
  const [text, setText] = useState('');
  const [most, setMost] = useState(20);        // cards drawn at once: keeps typing quick on small phones
  const q = useLoad(() => get('/api/warehouses/catalog'));
  const places = useLoad(() => get('/api/warehouses/places')).data;
  // The whole list is on the phone already, so it is searched here with every letter.
  const found = useMemo(() => search(Array.isArray(q.data) ? q.data : [], text, places), [q.data, text, places]);
  const all = found.items;
  const favs = all.filter((w) => w.saved);
  // favourites come first, but while searching the best match does
  const list = show === 'FAV' ? favs : text.trim() ? all : [...favs, ...all.filter((w) => !w.saved)];
  return (
    <Screen onRefresh={q.reload} refreshing={q.loading}>
      <AreaBand kind="GODOWN" />
      <KycCard status={session.user.kyc_status || 'PENDING_SUBMISSION'} why="You can look at all warehouses. To book one, KTM-WDC must approve your KYC first." />
      <Field placeholder="Search place, name or type, e.g. Kalanki, cold" value={text} onChangeText={(x) => { setText(x); setMost(20); }} returnKeyType="search" autoCorrect={false} autoCapitalize="none"
        clearButtonMode="while-editing" accessibilityLabel="Search warehouses" />
      {found.place ? <Muted style={{ marginBottom: 10 }}>{found.far ? `No warehouse in ${found.place} yet. These are the nearest ones.` : `Showing ${found.place} and places near it.`}</Muted> : null}
      <Choice value={show} onChange={setShow} options={[{ value: 'ALL', label: 'All warehouses' }, { value: 'FAV', label: favs.length ? `Favourites (${favs.length})` : 'Favourites' }]} />
      <LoadState q={q} empty={!list.length} emptyText={show === 'FAV' ? 'No favourites yet. Press the star on a warehouse to keep it here.' : 'No warehouse found. Try another place or a shorter word.'} />
      {list.slice(0, most).map((w) => (
        <Card key={w.id} onPress={() => push('WarehouseDetail', { title: w.title, warehouse: w, onChanged: q.reload })}>
          <Thumb url={w.cover_photo_url || (w.photos && w.photos[0] && (w.photos[0].url || w.photos[0]))} style={{ marginBottom: 10 }} />
          <View style={{ flexDirection: 'row', alignItems: 'center', gap: 8 }}>
            <H2 style={{ flex: 1 }}>{w.title}</H2>
            {w.my_lease ? <Badge text="YOUR_LEASE" /> : w.sla_hold_active ? <Badge text="ON_HOLD" /> : w.is_full ? <Badge text="FULL" /> : null}
            <FavStar w={w} onChanged={q.reload} />
            <ArrowCircle size={32} />
          </View>
          <Muted>{[w.neighborhood_landmark, w.municipality, w.district].filter(Boolean).join(', ')}</Muted>
          {w.near_km !== undefined ? <Row label={`From ${found.place}`} value={`${w.near_km} km`} /> : null}
          {w.my_lease ? <Row label="Your lease ends" value={w.my_lease.lease_end_date ? shortDate(w.my_lease.lease_end_date) : 'Date pending'} strong /> : null}
          <WaysToLease w={w} />
        </Card>
      ))}
      {list.length > most ? <Button kind="light" title="Show more" onPress={() => setMost(most + 20)} /> : null}
    </Screen>
  );
}

/* ---------------- My space: bookings + rent bills ---------------- */
function MySpaceTab() {
  const { push } = useApp();
  const bookings = useLoad(() => get('/api/warehouses/my-bookings'));
  const bills = useLoad(() => get('/api/finance/my-bills'));
  const featReqs = useLoad(() => get('/api/warehouses/feature-requests'));
  const frList = Array.isArray(featReqs.data) ? featReqs.data : [];
  const [pay, setPay] = useState(null);
  const bList = Array.isArray(bookings.data) ? bookings.data : (bookings.data && bookings.data.bookings) || [];
  const billList = (bills.data && bills.data.bills) || [];
  const reload = () => { bookings.reload(); bills.reload(); featReqs.reload(); };
  useLive(reload);
  const [lateInfo, setLateInfo] = useState(false);
  const next = billList.filter((b) => ['DUE', 'ISSUED', 'OVERDUE', 'UNPAID'].includes(String(b.status).toUpperCase()))
    .sort((a, b) => String(a.due_date).localeCompare(String(b.due_date)))[0];
  const payBill = (b) => setPay({
    title: `Pay ${b.bill_number}`, amount: b.amount_npr, note: `Use ${b.bill_number} as the payment remark.`, online: `/api/payments/bill/${b.id}/initiate`,
    submit: async (ref) => (await post(`/api/finance/bills/${b.id}/submit-payment`, { payment_method: 'BANK_TRANSFER', payment_ref: ref })).message,
  });

  // New bookings that wait for their first payment. The space is held for 2 hours only, so they come first on the page.
  const toPay = bList.filter((b) => b.booking_stage === 'BOOKED' && Number(b.initial_payable_npr) > 0);
  const payFirst = (b) => setPay({
    title: 'Pay first rent + deposit', amount: b.initial_payable_npr, online: `/api/payments/booking/${b.id}/initiate`,
    submit: async (ref) => (await post(`/api/warehouses/bookings/${b.id}/pay-advance`, undefined, { payment_method: 'BANK_TRANSFER', payment_ref: ref })).message,
  });

  return (
    <Screen onRefresh={reload} refreshing={bookings.loading || bills.loading}>
      {toPay.map((b) => {
        const mins = Math.floor(Number(b.sla_seconds_remaining || 0) / 60);
        return (
          <Card key={`pay${b.id}`} style={{ borderColor: C.amber, backgroundColor: C.amberBg }}>
            <H2>{b.warehouse_title}</H2>
            {mins > 0 ? <P>{`Held for you for ${Math.floor(mins / 60)} h ${mins % 60} min more. Pay to keep it.`}</P> : <P>Pay to keep this space.</P>}
            <Button kind="green" title={`Pay first payment ${money(b.initial_payable_npr)}`} onPress={() => payFirst(b)} style={{ marginTop: 12 }} />
          </Card>
        );
      })}
      {next ? (
        <Card style={{ alignItems: 'center', paddingVertical: 20 }}>
          <RentRing rent={{ days_left: daysUntil(next.due_date), period_days: 30 }} size={150} />
          <P style={{ fontWeight: '800', marginTop: 12 }}>{daysUntil(next.due_date) < 0 ? 'Rent is overdue' : 'Next rent'} · {money(next.amount_npr)}</P>
          <Muted>{next.warehouse_title} · due {next.due_date} · VAT included</Muted>
          <Button kind="primary" title={`Pay ${money(next.amount_npr)}`} onPress={() => payBill(next)} style={{ alignSelf: 'stretch', marginTop: 12 }} />
          <Button small kind="ghost" title={lateInfo ? 'Hide' : 'What if I pay late?'} onPress={() => setLateInfo(!lateInfo)} />
          {lateInfo ? (
            <View style={{ alignSelf: 'stretch' }}>
              <View style={{ flexDirection: 'row', height: 10, borderRadius: 5, overflow: 'hidden', marginTop: 6 }}>
                <View style={{ flex: 30, backgroundColor: '#7dd3fc' }} /><View style={{ flex: 15, backgroundColor: '#fcd34d' }} />
                <View style={{ flex: 10, backgroundColor: '#fb923c' }} /><View style={{ flex: 5, backgroundColor: '#c2410c' }} />
              </View>
              <View style={{ flexDirection: 'row', justifyContent: 'space-between', marginTop: 4 }}>
                {['Due', 'Day 30', 'Day 45', 'Day 55', 'Day 60'].map((x) => <Muted key={x} style={{ fontSize: 11 }}>{x}</Muted>)}
              </View>
              <Muted style={{ marginTop: 8 }}>We remind you kindly first. Notices start at day 45, the gate freezes at day 55 (goods cannot leave), and goods can be held at day 60.</Muted>
            </View>
          ) : null}
        </Card>
      ) : null}
      <Section title="Rent bills">
        <LoadState q={bills} empty={!billList.length} emptyText="No rent bills yet." />
        {billList.map((b) => (
          <Card key={b.id}>
            <View style={{ flexDirection: 'row', justifyContent: 'space-between' }}>
              <P style={{ fontWeight: '800' }}>{b.bill_number}</P>
              <Badge text={b.is_overdue && b.status !== 'PAID' ? 'OVERDUE' : b.status} />
            </View>
            <Muted>{b.warehouse_title}</Muted>
            <Row label="Period" value={`${b.period_start} → ${b.period_end}`} />
            <Row label="Due" value={b.due_date} />
            <Row label="Amount" value={money(b.amount_npr)} strong />
            {['ISSUED', 'OVERDUE', 'UNPAID', 'DUE'].includes(String(b.status).toUpperCase()) && (
              <Button small kind="green" title="Pay by bank transfer" onPress={() => payBill(b)} />
            )}
          </Card>
        ))}
      </Section>

      <Section title="My bookings">
        <LoadState q={bookings} empty={!bList.length} emptyText="No bookings yet. Tap Find space on the Today page." />
        {bList.map((b) => {
          return (
            <Card key={b.id}>
              <View style={{ flexDirection: 'row', justifyContent: 'space-between' }}>
                <P style={{ fontWeight: '800', flex: 1 }}>{b.warehouse_title || b.name || `Booking #${b.id}`}</P>
                <Badge text={b.booking_stage || b.status} />
              </View>
              <Facts pairs={[
                ['Space', spaceText(b)],
                ['Monthly bill', money(b.total_monthly_bill || b.monthly_base_rent)],
                ['Lease starts', b.lease_start_date || 'Not started'],
                ['Lease ends', b.lease_end_date || '-'],
                ['Payment', words(b.payment_status || b.advance_payment_status)],
                b.assigned_incharge_name && ['In-charge', b.assigned_incharge_name],
              ]} />
              {(b.place_codes || []).length ? <Muted style={{ marginTop: 10 }}>{b.place_codes.slice(0, 20).join(', ')}{b.place_codes.length > 20 ? ` +${b.place_codes.length - 20}` : ''}</Muted> : null}
              {b.assigned_incharge_phone ? <Button small kind="light" title={`📞 Call ${b.assigned_incharge_name || 'in-charge'}`} onPress={() => Linking.openURL(`tel:${b.assigned_incharge_phone}`)} style={{ marginTop: 14 }} /> : null}
              {String(b.status).toUpperCase() === 'ACTIVE_LEASED' ? (
                <View style={{ flexDirection: 'row', gap: 8, marginTop: 4 }}>
                  <Button small kind="light" style={{ flex: 1 }} title="Extend / change space" onPress={() => push('ChangeBooking', { title: 'Change booking', booking: b, onDone: reload })} />
                  <Button small kind="light" style={{ flex: 1 }} title="Contract" onPress={() => push('Contract', { title: 'Storage contract', bookingId: b.id })} />
                </View>
              ) : null}
              {String(b.status).toUpperCase() === 'ACTIVE_LEASED' ? (
                <Button small kind="ghost" title="+ Request a facility" onPress={() => push('FeatureRequests', { title: 'Extra facilities', bookingId: b.id })} />
              ) : null}
              {frList.filter((r) => r.booking_id === b.id).map((r) => (
                <View key={`fr${r.id}`} style={{ marginTop: 6, paddingTop: 6, borderTopWidth: 1, borderTopColor: '#e2e8f040' }}>
                  <View style={{ flexDirection: 'row', justifyContent: 'space-between', gap: 8 }}>
                    <P style={{ flex: 1, fontWeight: '700' }}>Requested: {(r.requested_features || []).join(', ')}</P>
                    <Badge text={r.status === 'PENDING_REVIEW' ? 'UNDER_REVIEW' : r.status} />
                  </View>
                  <Muted>{String(r.created_at || '').slice(0, 10)}{Number(r.estimated_addon_charge_npr) > 0 ? ` · Extra ${money(r.estimated_addon_charge_npr)}` : ''}</Muted>
                </View>
              ))}
            </Card>
          );
        })}
      </Section>
      <BankPayModal pay={pay} onClose={() => setPay(null)} onDone={reload} />
    </Screen>
  );
}

/* ---------------- Freight ---------------- */
export function freightPayStatus(o) {
  const st = String(o.client_payment_status || 'UNPAID').toUpperCase();
  if (st === 'PAID') return 'Paid to KTM-WDC';
  if (st === 'SUBMITTED') return 'Payment being checked';
  if (st === 'CASH_COLLECTED') return 'Paid in cash to driver';
  return 'Not paid (pay online/bank or cash to driver)';
}

function FreightTab() {
  const { push } = useApp();
  const q = useLoad(() => get('/api/fleet/client-orders'));
  const list = Array.isArray(q.data) ? q.data : (q.data && q.data.orders) || [];
  useLive(q.reload);
  return (
    <Screen onRefresh={q.reload} refreshing={q.loading}>
      <AreaBand kind="FREIGHT" />
      <Button kind="amber" title="+ Book a truck / delivery" onPress={() => push('NewFreight', { title: 'New freight order', onCreated: q.reload })} style={{ marginBottom: 12 }} />
      <LoadState q={q} empty={!list.length} emptyText="No freight orders yet." />
      {list.map((o) => (
        <Card key={o.id} onPress={() => push('FreightDetail', { title: o.order_number, orderId: o.id })}>
          <View style={{ flexDirection: 'row', justifyContent: 'space-between' }}>
            <P style={{ fontWeight: '800' }}>{o.order_number}</P>
            <Badge text={o.status} />
          </View>
          <Muted numberOfLines={1}>{o.pickup_address} → {o.destination_address}</Muted>
          <Facts pairs={[[o.status === 'REQUESTED' ? 'Estimated fare' : 'Fare', money(o.agreed_fare_npr || o.total_fare_npr || o.client_offered_fare_npr)], ['Payment', o.status === 'REQUESTED' ? 'After a vehicle accepts' : freightPayStatus(o)], o.delivery_otp && !['DELIVERED', 'CANCELLED'].includes(String(o.status).toUpperCase()) && ['Delivery code', o.delivery_otp]]} />
        </Card>
      ))}
    </Screen>
  );
}

/* ---------------- Machinery ---------------- */
function MachineryTab() {
  const { push } = useApp();
  const cat = useLoad(() => get('/api/equipment/catalog'));
  const rentals = useLoad(() => get('/api/equipment/my-rentals'));
  const [pay, setPay] = useState(null);
  const machines = Array.isArray(cat.data) ? cat.data : (cat.data && cat.data.equipment) || [];
  const rList = Array.isArray(rentals.data) ? rentals.data : (rentals.data && rentals.data.rentals) || [];
  const reload = () => { cat.reload(); rentals.reload(); };
  return (
    <Screen onRefresh={reload} refreshing={cat.loading || rentals.loading}>
      <Section title="My rentals">
        <LoadState q={rentals} empty={!rList.length} emptyText="No machinery rentals yet." />
        {rList.map((r) => {
          const st = String(r.client_payment_status || 'UNPAID').toUpperCase();
          return (
            <Card key={r.id}>
              <View style={{ flexDirection: 'row', justifyContent: 'space-between' }}>
                <P style={{ fontWeight: '800' }}>{r.job_ref}</P>
                <Badge text={r.status} />
              </View>
              <Muted>{r.equipment_model} · {r.equipment_type}</Muted>
              <Row label="Site" value={r.site_address} />
              <Row label="Duration" value={`${r.duration_units} × ${r.duration_type}`} />
              <Row label="Total (VAT incl.)" value={money(r.total_cost_npr)} strong />
              <Row label="Payment" value={st === 'PAID' ? 'Paid' : st === 'SUBMITTED' ? 'Being checked' : 'Not paid'} />
              {(r.site_photos || []).length ? (
                <ScrollView horizontal style={{ marginVertical: 6 }}>
                  {r.site_photos.map((ph, i) => <Thumb key={`${ph.url}-${i}`} url={ph.url} style={{ width: 90, height: 90, marginRight: 6 }} />)}
                </ScrollView>
              ) : null}
              {st === 'UNPAID' && String(r.status).toUpperCase() !== 'CANCELLED' && (
                <Button small kind="green" title="Pay rental" onPress={() => setPay({
                  title: `Pay ${r.job_ref}`, amount: r.total_cost_npr, online: `/api/payments/equipment/${r.id}/initiate`,
                  submit: async (ref) => (await post(`/api/finance/equipment/${r.id}/submit-payment`, { payment_method: 'BANK_TRANSFER', payment_ref: ref })).message,
                })} />
              )}
            </Card>
          );
        })}
      </Section>
      <Section title="Hire machinery">
        <LoadState q={cat} empty={!machines.length} emptyText="No machines listed right now." />
        {machines.map((m) => (
          <Card key={m.id} onPress={() => push('BookEquipment', { title: m.model_name, machine: m, onBooked: rentals.reload })}>
            <Thumb url={m.photo_url} style={{ marginBottom: 8, height: 120 }} />
            <P style={{ fontWeight: '800' }}>{m.model_name}</P>
            <Muted>{m.equipment_type} · {m.capacity_ton} ton · {m.location_city || 'Kathmandu'}</Muted>
            <Row label="Per day" value={money(m.daily_rate_npr)} strong />
            <Row label="Operator" value={m.operator_included ? 'Included' : 'Not included'} />
          </Card>
        ))}
      </Section>
      <BankPayModal pay={pay} onClose={() => setPay(null)} onDone={reload} />
    </Screen>
  );
}

/* ---------------- More ---------------- */
function MoreTab() {
  const { push, openTab, t } = useApp();
  return (
    <Menu rows={[
      { icon: 'search', title: 'Find space', text: 'Warehouses with free space', onPress: () => openTab('storage') },
      { icon: 'machine', title: 'Hire machinery', text: 'Forklifts, cranes and more', onPress: () => openTab('machinery') },
      { icon: 'shield', title: 'Insurance', text: 'Cover for your goods', onPress: () => push('Insurance', { title: t('insurance') }) },
      { icon: 'receipt', title: 'Invoices', text: 'VAT bills and loading payments', onPress: () => push('Invoices', { title: t('invoices') }) },
      { icon: 'help', title: 'Ask us to find space', text: 'Tell us what you need, we look for you', onPress: () => push('FindSpace', { title: 'Find me space' }) },
      { icon: 'tools', title: 'Request a facility', text: 'CCTV, forklift, racks', onPress: () => push('FeatureRequests', { title: 'Facility requests' }) },
      { icon: 'pin', title: 'Saved addresses', text: 'Pickup and delivery places', onPress: () => push('SavedAddresses', { title: 'Saved addresses' }) },
    ]} />
  );
}

export { shortDate, useAction };
