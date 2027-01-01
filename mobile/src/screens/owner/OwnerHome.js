import React, { useState } from 'react';
import { Alert, Image, Linking, Pressable, View } from 'react-native';
import { Text } from '../../ui/text';
import { absoluteUrl, get, post, put } from '../../api/client';
import Menu from '../common/Menu';
import { useApp } from '../../context';
import { Facts } from '../../ui/brand';
import {
  Badge, Banner, Button, C, Card, Choice, Field, H2, LoadState, Muted, P, Row, Screen, Tabs, money, tr, useLive, useLoad,
} from '../../ui/kit';
import { addPhotos, pickVideo } from '../../ui/photo';
import { PhotoStrip, VideoRows, photoLinks } from '../../ui/gallery';
import { MapPick } from '../../ui/mappick';
import { Icon } from '../../ui/icons';
import OwnerToday, { KycCard } from './OwnerToday';
import RentAdvice, { LONG_RATES, LongRates, ownerRates } from './RentAdvice';
import { n as count, spaceText } from '../../ui/space';

export default function OwnerHome() {
  const { t } = useApp();
  return (
    <Tabs tabs={[
      { key: 'home', label: t('today'), render: () => <OwnerToday /> },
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
  useLive(q.reload, 30);
  return (
    <Screen onRefresh={q.reload} refreshing={q.loading}>
      <KycCard status={session.user.kyc_status} />
      <Button kind="amber" title="+ List a new space" onPress={() => push('NewListing', { title: 'List a new space', onCreated: q.reload })} style={{ marginBottom: 12 }} />
      {list.some((w) => w.run_by_partner) ? <Button title="My staff & zones" onPress={() => push('PartnerHome', { title: 'My staff & zones' })} style={{ marginBottom: 12 }} /> : null}
      <LoadState q={q} empty={!list.length} emptyText="You have no listings yet." />
      {list.map((w) => (
        <Card key={w.id}>
          <PhotoStrip urls={photoLinks(w)} height={150} style={{ marginBottom: 10 }} onPress={() => push('ListingPhotos', { title: 'Photos and videos', listingId: w.id })} />
          <View style={{ flexDirection: 'row', justifyContent: 'space-between' }}>
            <P style={{ fontWeight: '800', flex: 1 }}>{w.title}</P>
            <Badge text={w.is_approved ? (w.is_on_maintenance_hold ? 'ON_HOLD' : 'ACTIVE') : 'UNDER_REVIEW'} />
          </View>
          <Muted>{[w.municipality, w.district].filter(Boolean).join(', ')}</Muted>
          <Row label="Occupied" value={`${Number(w.occupied_sqft || 0).toLocaleString('en-IN')} / ${Number(w.total_sqft || 0).toLocaleString('en-IN')} sq.ft (${Math.round(w.occupancy_percent || 0)}%)`} />
          {w.places && w.places.places ? <Row label="Pallet places leased" value={`${count(w.places.places_leased)} / ${count(w.places.places)}`} /> : null}
          <Row label="Rent for 1 month" value={`${money(w.monthly_rate_per_sqft)} / sq.ft`} />
          {w.owner_rates ? <Row label="3 months, 6 months, 1 year" value={LONG_RATES.map(([k]) => w.owner_rates[k] || '-').join(' / ')} /> : null}
          {(w.unit_prices || []).map((o) => <Row key={o.unit} label="" value={o.price_text} />)}
          <Row label="Earning now" value={money(w.realized_monthly_yield_npr)} strong />
          <InchargeLine name={w.assigned_incharge_name} phone={w.assigned_incharge_phone} />
          {w.admin_notes ? <Muted>KTM-WDC: {w.admin_notes}</Muted> : null}
          <View style={{ flexDirection: 'row', gap: 8 }}>
            <Button small kind="light" style={{ flex: 1 }} title={(w.photos || []).length ? 'Photos and videos' : 'Add photos'} onPress={() => push('ListingPhotos', { title: 'Photos and videos', listingId: w.id })} />
            <Button small style={{ flex: 1 }} title="Manage" onPress={() => push('ManageListing', { title: w.title, listing: w, onDone: q.reload })} />
          </View>
        </Card>
      ))}
    </Screen>
  );
}

/** Who looks after the warehouse, with a button to call them. */
function InchargeLine({ name, phone }) {
  if (!name) return null;
  const number = String(phone || '').replace(/[^+0-9]/g, '');
  return (
    <View style={{ flexDirection: 'row', alignItems: 'center', gap: 12, paddingVertical: 8 }}>
      <View style={{ flex: 1 }}><Muted>In-charge</Muted><P style={{ marginBottom: 0 }}>{name}</P></View>
      {number ? <Button small kind="light" title="📞 Call" onPress={() => { Linking.openURL(`tel:${number}`); }} /> : null}
    </View>
  );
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
            ['Rent before 10% fee', money(l.monthly_rent_disbursement)],
            ['Lease starts', l.lease_start_date || '-'],
            ['Lease ends', l.lease_end_date || '-'],
          ]} />
          <InchargeLine name={l.assigned_incharge_name} phone={l.assigned_incharge_phone} />
        </Card>
      ))}
    </Screen>
  );
}

function PayoutsTab() {
  const q = useLoad(() => get('/api/warehouses/my-payouts'));
  const sum = useLoad(() => get('/api/app/owner-today'));
  const m = sum.data && sum.data.money;
  const list = q.data || [];
  return (
    <Screen onRefresh={() => Promise.all([q.reload(), sum.reload()])} refreshing={q.loading}>
      {m && m.rent_total_npr > 0 ? (
        <Card>
          <H2>All rent so far</H2>
          <Row label="Rent received from clients" value={money(m.rent_total_npr)} />
          <Row label="KTM-WDC fee (10%)" value={money(m.fee_total_npr)} />
          <Row label="Paid to you" value={money(m.paid_total_npr)} strong />
          <Row label="Coming to you" value={money(m.waiting_npr)} />
          <Row label="House rent tax (10%)" value={money(m.rent_tax_npr)} />
          <Muted>The tax is shown for your own records. It is not taken out of the amounts above.</Muted>
        </Card>
      ) : null}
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

/** The saved map point; the city-centre point the server fills in by itself does not count. */
function realPoint(w) {
  const lat = Number(w.latitude);
  const lng = Number(w.longitude);
  return lat && lng && !(lat === 27.7172 && lng === 85.324) ? { lat, lng } : null;
}

export function NewListing({ onCreated, listing }) {
  const { pop, push, lang } = useApp();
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
  const [sharedPick, setShared] = useState(listing ? !!L.is_shared : null);
  const shared = sharedPick === null ? f.space_type === 'RACKED_WAREHOUSE' : sharedPick;     // racks are usually shared, a godown usually not
  const [own, setOwn] = useState(() => (L.owner_rates ? Object.fromEntries(LONG_RATES.filter(([k]) => L.owner_rates[k]).map(([k]) => [k, String(L.owner_rates[k])])) : {}));
  const [discount, setDiscount] = useState(null);
  const [photos, setPhotos] = useState([]);
  const [videos, setVideos] = useState([]);
  const [point, setPoint] = useState(realPoint(L));
  const [say, setSay] = useState('');
  const [busy, setBusy] = useState(false);
  const set = (k) => (v) => setF((cur) => ({ ...cur, [k]: v }));
  const n = (v) => { const x = parseFloat(String(v || '').replace(/,/g, '')); return Number.isFinite(x) ? x : undefined; };

  async function morePhotos() {
    const links = await addPhotos({ category: 'WAREHOUSE_PHOTO', onUp: (i, all) => setSay(`${tr('Sending photo')} ${i + 1} / ${all}`) });
    setSay('');
    setPhotos((cur) => [...cur, ...links]);
  }
  async function moreVideo() {
    try {
      const link = await pickVideo({ onUp: (p) => setSay(`${tr('Sending video')} ${p}%`) });
      if (link) setVideos((cur) => [...cur, link]);
    } catch (e) { Alert.alert('Could not add the video', e.message); } finally { setSay(''); }
  }

  async function submit() {
    if (!f.title.trim() || !n(f.total_sqft) || !n(f.monthly_rate_per_sqft) || !f.municipality.trim()) {
      return Alert.alert('Missing details', 'Fill in title, size, rate and municipality.');
    }
    setBusy(true);
    try {
      const send = listing ? (body) => put(`/api/warehouses/${listing.id}/owner-edit`, body) : (body) => post('/api/warehouses/list-space', body);
      const d = await send({
        ...f, is_shared: shared,
        latitude: (point && point.lat) || undefined, longitude: (point && point.lng) || undefined,
        total_sqft: n(f.total_sqft), input_unit: 'SQFT', input_value: n(f.total_sqft),
        monthly_rate_per_sqft: n(f.monthly_rate_per_sqft), base_rate_per_sqft: n(f.monthly_rate_per_sqft), owner_rates: ownerRates(n(f.monthly_rate_per_sqft), own, discount),
        ceiling_height_ft: n(f.ceiling_height_ft), road_access_ft: n(f.road_access_ft), road_access_width_ft: n(f.road_access_ft),
        ...Object.fromEntries(AMENITIES.map(([k]) => [k, !!flags[k]])),
        ...(listing ? {} : { photo_urls: photos, cover_photo_url: photos[0] || undefined, video_urls: videos }),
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
        <Choice label="Who can lease it?" value={shared} onChange={setShared} options={[{ value: false, label: 'One client leases all of it' }, { value: true, label: 'Shared by several clients' }]} />
        <Field label="Total size (sq.ft) *" value={f.total_sqft} onChangeText={set('total_sqft')} keyboardType="numeric" />
        <Field label="Rent for 1 month, per sq.ft (Rs.) *" value={f.monthly_rate_per_sqft} onChangeText={set('monthly_rate_per_sqft')} keyboardType="numeric" />
        <RentAdvice type={f.space_type} district={f.district} sqft={n(f.total_sqft)} rent={n(f.monthly_rate_per_sqft)} onUse={set('monthly_rate_per_sqft')} onDiscount={setDiscount} />
        <LongRates rent={n(f.monthly_rate_per_sqft)} own={own} onChange={setOwn} discount={discount} />
      </Card>
      <Card>
        <H2>Location</H2>
        <Field label="District" value={f.district} onChangeText={set('district')} autoCapitalize="words" />
        <Field label="Municipality *" value={f.municipality} onChangeText={set('municipality')} autoCapitalize="words" />
        <Field label="Ward no." value={f.ward_no} onChangeText={set('ward_no')} keyboardType="number-pad" />
        <Field label="Nearby landmark" value={f.neighborhood_landmark} onChangeText={set('neighborhood_landmark')} autoCapitalize="sentences" />
        <MapPick point={point} near={[f.neighborhood_landmark, f.municipality, f.district].map((x) => x.trim()).filter(Boolean).join(', ')} onChange={setPoint} />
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
        <H2>Photos and videos</H2>
        {listing ? (
          <Button kind="light" title="See and change photos" onPress={() => push('ListingPhotos', { title: 'Photos and videos', listingId: listing.id })} />
        ) : (
          <View>
            <Muted style={{ marginBottom: 10 }}>The first photo is the cover. Add the gate, inside and the road.</Muted>
            <View style={{ flexDirection: 'row', flexWrap: 'wrap', gap: 10, marginBottom: photos.length ? 12 : 0 }}>
              {photos.map((p) => (
                <View key={p}>
                  <Image source={{ uri: absoluteUrl(p) }} style={{ width: 88, height: 88, borderRadius: 14, backgroundColor: C.border }} />
                  <Pressable onPress={() => setPhotos((cur) => cur.filter((x) => x !== p))} hitSlop={8} accessibilityRole="button" accessibilityLabel="Remove photo"
                    style={{ position: 'absolute', right: 4, top: 4, borderRadius: 14, backgroundColor: C.card, padding: 4 }}>
                    <Icon name="trash" size={18} color={C.red} />
                  </Pressable>
                </View>
              ))}
            </View>
            <Button kind="light" title="📷 Add photos" onPress={morePhotos} disabled={!!say} />
            <View style={{ height: 12 }} />
            <VideoRows urls={videos} onRemove={(u) => setVideos((cur) => cur.filter((x) => x !== u))} />
            <Button kind="light" title="Add a video" onPress={moreVideo} disabled={!!say} style={{ marginTop: videos.length ? 12 : 0 }} />
            {say ? <Muted style={{ textAlign: 'center', marginTop: 10 }}>{say}</Muted> : null}
          </View>
        )}
      </Card>
      <Button title={listing ? 'Save changes' : 'Submit for approval'} onPress={submit} loading={busy} disabled={!!say} />
    </Screen>
  );
}
