import React, { useState } from 'react';
import { Alert, Pressable, View } from 'react-native';
import { Text } from '../../ui/text';
import { get, post, put } from '../../api/client';
import Menu from '../common/Menu';
import { useApp } from '../../context';
import { Facts } from '../../ui/brand';
import {
  Badge, Banner, Button, C, Card, Choice, Field, H2, LoadState, Muted, P, Row, Screen, Tabs, Thumb, money, useLoad,
} from '../../ui/kit';
import { PhotoField, choosePhoto } from '../../ui/photo';
import { n as count, spaceText } from '../../ui/space';

export default function OwnerHome() {
  const { t } = useApp();
  return (
    <Tabs tabs={[
      { key: 'listings', label: t('listings'), render: () => <ListingsTab /> },
      { key: 'leases', label: t('leases'), render: () => <LeasesTab /> },
      { key: 'payouts', label: t('payouts'), render: () => <PayoutsTab /> },
      { key: 'more', label: t('more'), render: () => <OwnerMore /> },
    ]} />
  );
}
OwnerHome.menuTab = 'more';

function ListingsTab() {
  const { push, session } = useApp();
  const q = useLoad(() => get('/api/warehouses/my-listings'));
  const list = q.data || [];
  return (
    <Screen onRefresh={q.reload} refreshing={q.loading}>
      {session.user.kyc_status !== 'VERIFIED' && <Banner kind="warn">Finish your KYC (citizenship + bank) so KTM-WDC can approve listings and pay you.</Banner>}
      <Button kind="amber" title="+ List a new space" onPress={() => push('NewListing', { title: 'List a new space', onCreated: q.reload })} style={{ marginBottom: 12 }} />
      {list.some((w) => w.run_by_partner) ? <Button title="My staff & zones" onPress={() => push('PartnerHome', { title: 'My staff & zones' })} style={{ marginBottom: 12 }} /> : null}
      <LoadState q={q} empty={!list.length} emptyText="You have no listings yet." />
      {list.map((w) => (
        <Card key={w.id}>
          <Thumb url={w.cover_photo_url || (w.photos || [])[0]} style={{ marginBottom: 8, height: 130 }} />
          <View style={{ flexDirection: 'row', justifyContent: 'space-between' }}>
            <P style={{ fontWeight: '800', flex: 1 }}>{w.title}</P>
            <Badge text={w.is_approved ? (w.is_on_maintenance_hold ? 'ON_HOLD' : 'ACTIVE') : 'UNDER_REVIEW'} />
          </View>
          <Muted>{[w.municipality, w.district].filter(Boolean).join(', ')}</Muted>
          <Row label="Occupied" value={`${Number(w.occupied_sqft || 0).toLocaleString('en-IN')} / ${Number(w.total_sqft || 0).toLocaleString('en-IN')} sq.ft (${Math.round(w.occupancy_percent || 0)}%)`} />
          {w.places && w.places.places ? <Row label="Pallet places leased" value={`${count(w.places.places_leased)} / ${count(w.places.places)}`} /> : null}
          <Row label="Rate" value={`${money(w.monthly_rate_per_sqft)} / sq.ft`} />
          {(w.unit_prices || []).map((o) => <Row key={o.unit} label="" value={o.price_text} />)}
          <Row label="Earning now" value={money(w.realized_monthly_yield_npr)} strong />
          {w.assigned_incharge_name ? <Row label="In-charge" value={w.assigned_incharge_name} /> : null}
          {w.admin_notes ? <Muted>KTM-WDC: {w.admin_notes}</Muted> : null}
          <View style={{ flexDirection: 'row', gap: 8 }}>
            <Button small kind="light" style={{ flex: 1 }} title="Add photos" onPress={() => addPhotos(w.id, q.reload)} />
            <Button small style={{ flex: 1 }} title="Manage" onPress={() => push('ManageListing', { title: w.title, listing: w, onDone: q.reload })} />
          </View>
        </Card>
      ))}
    </Screen>
  );
}

async function addPhotos(id, done) {
  const url = await choosePhoto({ category: 'WAREHOUSE_PHOTO' });
  if (!url) return;
  try {
    const d = await post(`/api/warehouses/${id}/media`, { photo_urls: [url] });
    Alert.alert('Added', d.message || 'Photo added.');
    done();
  } catch (e) { Alert.alert('Could not add photo', e.message); }
}

function LeasesTab() {
  const q = useLoad(() => get('/api/warehouses/owner-leases'));
  const list = q.data || [];
  return (
    <Screen onRefresh={q.reload} refreshing={q.loading}>
      <LoadState q={q} empty={!list.length} emptyText="No tenants yet." />
      {list.map((l) => (
        <Card key={l.id || l.booking_id}>
          <View style={{ flexDirection: 'row', justifyContent: 'space-between' }}>
            <P style={{ fontWeight: '800', flex: 1 }}>{l.lease_ref || l.lease_number}</P>
            <Badge text={l.status} />
          </View>
          <Muted>{l.warehouse_title}</Muted>
          <Facts pairs={[
            ['Space', spaceText(l)],
            ['You receive each month', money(l.net_bank_deposit_npr || l.monthly_rent_disbursement)],
            ['Lease starts', l.lease_start_date || '-'],
            ['Lease ends', l.lease_end_date || '-'],
          ]} />
        </Card>
      ))}
    </Screen>
  );
}

function PayoutsTab() {
  const q = useLoad(() => get('/api/warehouses/my-payouts'));
  const list = q.data || [];
  return (
    <Screen onRefresh={q.reload} refreshing={q.loading}>
      <Muted style={{ marginBottom: 10 }}>KTM-WDC pays your share to your bank after the tenant's rent is received.</Muted>
      <LoadState q={q} empty={!list.length} emptyText="No payouts yet." />
      {list.map((p, i) => (
        <Card key={`${p.lease_number}-${i}`}>
          <View style={{ flexDirection: 'row', justifyContent: 'space-between' }}>
            <P style={{ fontWeight: '800', flex: 1 }}>{p.warehouse_title}</P>
            <Badge text={p.payout_status} />
          </View>
          <Row label="Lease" value={p.lease_number} />
          {p.space_text ? <Row label="Space" value={p.space_text} /> : null}
          <Row label="Gross rent" value={money(p.monthly_gross_rent)} />
          <Row label="To your bank" value={money(p.net_bank_deposit_npr)} strong />
          <Row label="Via" value={p.settlement_channel} />
        </Card>
      ))}
    </Screen>
  );
}

function OwnerMore() {
  const { push } = useApp();
  return (
    <Menu rows={[
      { icon: 'users', title: 'My staff & zones', text: 'People who run your buildings', onPress: () => push('PartnerHome', { title: 'My staff & zones' }) },
      { icon: 'wallet', title: 'Loading charges', text: 'Your prices and the payments received', onPress: () => push('LoadingPrices', { title: 'Loading charges' }) },
      { icon: 'tools', title: 'Facility health', text: 'Repairs, in-charge shifts, checks', onPress: () => push('FacilityHealth', { title: 'Facility health' }) },
    ]} />
  );
}

// Used until the server's own list has loaded.
const SPACE_TYPES = [
  { value: 'COVERED_GODOWN', label: 'Godown' },
  { value: 'COMMERCIAL_SHUTTER', label: 'Shutter / shop' },
  { value: 'RESIDENTIAL_BASEMENT', label: 'Basement' },
  { value: 'WALLED_LAND_PLOT', label: 'Walled land' },
];

const AMENITIES = [
  ['has_cctv', 'CCTV'], ['has_three_phase_power', '3-phase power'], ['has_security_guard', 'Guard'],
  ['has_fire_safety', 'Fire safety'], ['has_forklift_access', 'Forklift access'], ['has_cold_storage', 'Cold storage'],
];

export function NewListing({ onCreated, listing }) {
  const { pop, lang } = useApp();
  const types = useLoad(() => get('/api/warehouses/space-types'));
  const typeOptions = types.data ? types.data.map((x) => ({ value: x.value, label: lang === 'ne' ? x.label_ne : x.label })) : SPACE_TYPES;
  const L = listing || {};
  const str = (v) => (v === undefined || v === null ? '' : String(v));
  const [f, setF] = useState({
    title: str(L.title), space_type: L.space_type || 'COVERED_GODOWN', total_sqft: str(L.total_sqft),
    monthly_rate_per_sqft: str(L.monthly_rate_per_sqft), district: L.district || 'Kathmandu',
    municipality: str(L.municipality), ward_no: str(L.ward_no), neighborhood_landmark: str(L.neighborhood_landmark),
    ceiling_height_ft: str(L.clear_ceiling_height_ft), road_access_ft: str(L.road_access_width_ft || L.road_access_ft),
  });
  const [flags, setFlags] = useState(() => {
    const init = {};
    AMENITIES.forEach(([k]) => { if (L[k]) init[k] = true; });
    return init;
  });
  const [photos, setPhotos] = useState(listing ? [] : []);
  const [busy, setBusy] = useState(false);
  const set = (k) => (v) => setF((cur) => ({ ...cur, [k]: v }));
  const n = (v) => { const x = parseFloat(String(v || '').replace(/,/g, '')); return Number.isFinite(x) ? x : undefined; };

  async function submit() {
    if (!f.title.trim() || !n(f.total_sqft) || !n(f.monthly_rate_per_sqft) || !f.municipality.trim()) {
      return Alert.alert('Missing details', 'Fill in title, size, rate and municipality.');
    }
    setBusy(true);
    try {
      const send = listing ? (body) => put(`/api/warehouses/${listing.id}/owner-edit`, body) : (body) => post('/api/warehouses/list-space', body);
      const d = await send({
        ...f,
        latitude: L.latitude || undefined, longitude: L.longitude || undefined,
        total_sqft: n(f.total_sqft), input_unit: 'SQFT', input_value: n(f.total_sqft),
        monthly_rate_per_sqft: n(f.monthly_rate_per_sqft), base_rate_per_sqft: n(f.monthly_rate_per_sqft),
        ceiling_height_ft: n(f.ceiling_height_ft), road_access_ft: n(f.road_access_ft), road_access_width_ft: n(f.road_access_ft),
        ...flags,
        photo_urls: photos, cover_photo_url: photos[0] || undefined,
      });
      Alert.alert('Submitted', d.message || 'KTM-WDC will inspect and approve your space.');
      if (onCreated) onCreated();
      pop();
    } catch (e) {
      Alert.alert('Could not submit', e.message);
    } finally {
      setBusy(false);
    }
  }

  return (
    <Screen>
      <Card>
        <Field label="Listing title *" value={f.title} onChangeText={set('title')} placeholder="e.g. Dry godown near Balaju chowk" autoCapitalize="sentences" />
        <Choice label="Type of space" value={f.space_type} onChange={set('space_type')} options={typeOptions} />
        <Field label="Total size (sq.ft) *" value={f.total_sqft} onChangeText={set('total_sqft')} keyboardType="numeric" />
        <Field label="Rent per sq.ft per month (Rs.) *" value={f.monthly_rate_per_sqft} onChangeText={set('monthly_rate_per_sqft')} keyboardType="numeric" />
      </Card>
      <Card>
        <H2>Location</H2>
        <Field label="District" value={f.district} onChangeText={set('district')} autoCapitalize="words" />
        <Field label="Municipality *" value={f.municipality} onChangeText={set('municipality')} autoCapitalize="words" />
        <Field label="Ward no." value={f.ward_no} onChangeText={set('ward_no')} keyboardType="number-pad" />
        <Field label="Nearby landmark" value={f.neighborhood_landmark} onChangeText={set('neighborhood_landmark')} autoCapitalize="sentences" />
      </Card>
      <Card>
        <H2>Details</H2>
        <Field label="Ceiling height (ft)" value={f.ceiling_height_ft} onChangeText={set('ceiling_height_ft')} keyboardType="numeric" />
        <Field label="Road width at gate (ft)" value={f.road_access_ft} onChangeText={set('road_access_ft')} keyboardType="numeric" />
        <View style={{ flexDirection: 'row', flexWrap: 'wrap', gap: 8 }}>
          {AMENITIES.map(([k, label]) => (
            <Pressable key={k} onPress={() => setFlags((c) => ({ ...c, [k]: !c[k] }))} style={{
              borderWidth: 1, borderColor: flags[k] ? C.primary : C.inputBorder, backgroundColor: flags[k] ? C.primary : C.inputBg,
              borderRadius: 999, paddingHorizontal: 12, paddingVertical: 7,
            }}>
              <Text style={{ color: flags[k] ? C.primaryFg : C.text, fontWeight: '600', fontSize: 13 }}>{flags[k] ? '✓ ' : ''}{label}</Text>
            </Pressable>
          ))}
        </View>
      </Card>
      <Card>
        <H2>Photos</H2>
        <Muted style={{ marginBottom: 8 }}>The first photo is the cover. Add the gate, inside and the road.</Muted>
        {photos.map((p, i) => (
          <PhotoField key={p} value={p} onChange={(v) => setPhotos((cur) => (v ? cur.map((x, j) => (j === i ? v : x)) : cur.filter((_, j) => j !== i)))} category="WAREHOUSE_PHOTO" />
        ))}
        {photos.length < 8 && <PhotoField label={photos.length ? 'Another photo' : 'Cover photo'} value="" onChange={(v) => v && setPhotos((cur) => [...cur, v])} category="WAREHOUSE_PHOTO" />}
      </Card>
      <Button title={listing ? 'Save changes' : 'Submit for approval'} onPress={submit} loading={busy} />
    </Screen>
  );
}
