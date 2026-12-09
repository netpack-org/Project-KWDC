import React, { useState } from 'react';
import { Alert, View } from 'react-native';
import { post } from '../../api/client';
import { useApp } from '../../context';
import { Banner, Button, C, Choice, Field, H2, Muted, Screen } from '../../ui/kit';
import { PhotoField } from '../../ui/photo';
import { BrandHeader, LangSwitch, Link, ServerSettings } from './shared';

// One sign-in for everyone: the server works out from the mobile number + PIN whether this is a
// driver, machine operator, warehouse in-charge or security guard.

const VEHICLES = [
  { value: 'TWO_WHEELER', label: 'Bike / scooter' },
  { value: 'THREE_WHEELER', label: 'Tempo' },
  { value: 'MINI_TRUCK', label: 'Mini truck' },
  { value: 'MEDIUM_PICKUP', label: 'Pickup' },
  { value: 'SIX_WHEELER', label: '6-wheel truck' },
  { value: 'TEN_WHEELER', label: '10-wheel truck' },
];

function driverSession(d) {
  const dr = d.driver || d;
  return { token: d.access_token, kind: 'driver', user: { ...dr, user_role: 'driver' } };
}

export default function OpsLogin() {
  const { t, signIn } = useApp();
  const [kind, setKind] = useState(null);      // set by the server (or picked, if one number has two accounts)
  const [choices, setChoices] = useState(null); // [{kind, label}] when the number + PIN fit more than one account
  const [mode, setMode] = useState('signin'); // signin | forgot | reset | signup | signupCode
  const [phone, setPhone] = useState('');
  const [pin, setPin] = useState('');
  const [code, setCode] = useState('');
  const [busy, setBusy] = useState(false);

  async function wrap(fn) {
    setBusy(true);
    try { await fn(); } catch (e) { Alert.alert('Problem', e.message); } finally { setBusy(false); }
  }

  const doSignIn = (picked) => wrap(async () => {
    if (!phone.trim() || !pin.trim()) throw new Error('Enter your mobile number and PIN.');
    let d;
    try {
      d = await post('/api/ops/login', { phone_number: phone.trim(), pin: pin.trim(), kind: picked || undefined });
    } catch (e) {
      if (/6-digit code/i.test(e.message)) { setMode('signupCode'); }
      throw e;
    }
    if (d.choices) { setChoices(d.choices); return; }
    setChoices(null);
    const kind = d.kind;
    if (kind === 'driver') { await signIn(driverSession(d)); return; }
    if (kind === 'guard') { await signIn({ token: d.access_token, kind: 'guard', user: { ...d.guard, user_role: 'security_guard' } }); return; }
    let user;
    if (kind === 'operator') {
      user = { ...(d.operator || {}), user_role: 'equipment_operator' };
    } else {
      user = { user_id: d.user_id, full_name: d.full_name, email: d.email, phone_number: d.phone_number, user_role: d.user_role, profile_photo_url: d.profile_photo_url };
    }
    await signIn({ token: d.access_token, kind: kind === 'incharge' ? 'user' : kind, user });
  });

  const doForgot = () => wrap(async () => {
    if (!phone.trim()) throw new Error('Enter your mobile number first.');
    const d = await post('/api/ops/forgot-pin', { phone_number: phone.trim() });
    setKind(d.kind);
    Alert.alert('Code sent', d.message || 'A reset code was sent by SMS / to your manager.');
    setMode('reset');
  });

  const doReset = () => wrap(async () => {
    const d = await post('/api/ops/reset-pin', { phone_number: phone.trim(), otp_code: code.trim(), new_pin: pin.trim(), confirm_pin: pin.trim(), kind: kind || undefined });
    Alert.alert('Done', d.message || 'PIN changed. Please sign in.');
    setPin('');
    setCode('');
    setMode('signin');
  });

  const doVerifySignup = () => wrap(async () => {
    if (code.trim().length !== 6) throw new Error('Enter the 6-digit code from your email.');
    if (!pin.trim()) throw new Error('Enter the PIN you chose.');
    const d = await post('/api/fleet/independent/verify', { phone_number: phone.trim(), otp_code: code.trim(), pin: pin.trim() });
    await signIn(driverSession(d));
  });

  if (mode === 'signup') {
    return (
      <IndependentSignup
        onBack={() => setMode('signin')}
        onSent={(ph, p) => { setPhone(ph); setPin(p); setCode(''); setMode('signupCode'); }}
      />
    );
  }

  return (
    <Screen style={{ paddingTop: 36 }}>
      <BrandHeader tagline="Drivers, riders, in-charges, guards and machine operators: sign in with your mobile number and PIN." />
      <LangSwitch />

      {mode === 'signupCode' ? (
        <View>
          <H2>Finish sign-up</H2>
          <Muted style={{ marginBottom: 12 }}>Enter the 6-digit code we emailed you, and the PIN you chose.</Muted>
          <Field label={t('phone')} value={phone} onChangeText={setPhone} keyboardType="phone-pad" />
          <Field label={t('otpCode')} value={code} onChangeText={setCode} keyboardType="number-pad" maxLength={6} />
          <Field label={t('pin')} value={pin} onChangeText={setPin} keyboardType="number-pad" secureTextEntry maxLength={6} />
          <Button title={t('verify')} kind="amber" onPress={doVerifySignup} loading={busy} />
          <Link text="Send the code again" onPress={() => wrap(async () => {
            const d = await post('/api/fleet/independent/resend-code', { phone_number: phone.trim() });
            Alert.alert('Sent', d.message);
          })} />
          <Link text={`‹ ${t('back')}`} onPress={() => setMode('signin')} />
        </View>
      ) : null}

      {mode === 'signin' && (
        <View>
          <Field label={t('phone')} value={phone} onChangeText={(v) => { setPhone(v); setChoices(null); }} keyboardType="phone-pad" placeholder="98XXXXXXXX" />
          <Field label={t('pin')} value={pin} onChangeText={(v) => { setPin(v); setChoices(null); }} keyboardType="number-pad" secureTextEntry maxLength={6} />
          {choices ? (
            <View style={{ marginBottom: 8 }}>
              <Muted style={{ marginBottom: 8 }}>This number has more than one account. Which one do you want to use now?</Muted>
              {choices.map((c) => (
                <Button key={c.kind} title={c.label} kind="light" onPress={() => doSignIn(c.kind)} loading={busy} />
              ))}
            </View>
          ) : (
            <Button title={t('signIn')} kind="amber" onPress={() => doSignIn()} loading={busy} />
          )}
          <Link text={t('forgotPin')} onPress={() => setMode('forgot')} />
          <Muted style={{ textAlign: 'center', marginTop: 4, marginBottom: 4 }}>Guards and in-charges: your supervisor or the KTM-WDC admin sets a new PIN.</Muted>
          {(
            <View style={{ marginTop: 6, padding: 14, borderRadius: 14, borderWidth: 1, borderColor: C.border, backgroundColor: C.card }}>
              <Muted style={{ marginBottom: 4 }}>Driving for a fleet company? Your manager gives you your PIN.</Muted>
              <Muted style={{ marginBottom: 8 }}>Own your bike, tempo or truck? Sign up yourself and get jobs directly.</Muted>
              <Button title="Sign up as an independent driver" kind="light" onPress={() => setMode('signup')} />
            </View>
          )}
        </View>
      )}

      {mode === 'forgot' && (
        <View>
          <Field label={t('phone')} value={phone} onChangeText={setPhone} keyboardType="phone-pad" />
          <Button title={t('sendCode')} kind="amber" onPress={doForgot} loading={busy} />
          <Link text={`‹ ${t('back')}`} onPress={() => setMode('signin')} />
        </View>
      )}

      {mode === 'reset' && (
        <View>
          <Field label={t('otpCode')} value={code} onChangeText={setCode} keyboardType="number-pad" maxLength={6} />
          <Field label={`New ${t('pin')} (4-6 digits)`} value={pin} onChangeText={setPin} keyboardType="number-pad" secureTextEntry maxLength={6} />
          <Button title={t('save')} kind="amber" onPress={doReset} loading={busy} />
          <Link text={`‹ ${t('back')}`} onPress={() => setMode('signin')} />
        </View>
      )}

      <ServerSettings />
    </Screen>
  );
}

/** Independent driver / rider with their own vehicle signs up in one go. */
function IndependentSignup({ onBack, onSent }) {
  const [f, setF] = useState({ vehicle_category: 'TWO_WHEELER' });
  const [busy, setBusy] = useState(false);
  const set = (k) => (v) => setF((cur) => ({ ...cur, [k]: v }));

  async function submit() {
    const need = [
      ['full_name', 'your full name'], ['phone_number', 'your mobile number'], ['email', 'your email'],
      ['pin', 'a PIN'], ['license_number', 'your licence number'], ['license_photo_front_url', 'a licence photo'],
      ['citizenship_no', 'your citizenship number'], ['id_doc_front_url', 'a citizenship photo'],
      ['vehicle_license_plate', 'the number plate'], ['vehicle_model_name', 'the vehicle model'],
      ['bluebook_number', 'the bluebook number'], ['bluebook_photo_url', 'a bluebook photo'],
    ];
    const missing = need.find(([k]) => !String(f[k] || '').trim());
    if (missing) { Alert.alert('Missing', `Please add ${missing[1]}.`); return; }
    if (f.pin !== f.pin2) { Alert.alert('PIN', 'The two PINs do not match.'); return; }
    setBusy(true);
    try {
      const body = { ...f };
      delete body.pin2;
      body.email = String(body.email).trim().toLowerCase();
      if (body.payload_capacity_kg) body.payload_capacity_kg = Number(body.payload_capacity_kg);
      const d = await post('/api/fleet/independent/signup', body);
      Alert.alert('Check your email', d.message);
      onSent(body.phone_number.trim(), body.pin);
    } catch (e) {
      Alert.alert('Could not sign up', e.message);
    } finally {
      setBusy(false);
    }
  }

  return (
    <Screen style={{ paddingTop: 24 }}>
      <H2>Independent driver sign-up</H2>
      <Muted style={{ marginBottom: 12 }}>For people who drive their own bike, tempo or truck. KTM-WDC checks your papers before you get jobs.</Muted>

      <Banner kind="info">1. About you</Banner>
      <PhotoField label="Your photo (optional)" value={f.profile_photo_url} onChange={set('profile_photo_url')} category="KYC" round />
      <Field label="Full name" value={f.full_name} onChangeText={set('full_name')} autoCapitalize="words" />
      <Field label="Mobile number" value={f.phone_number} onChangeText={set('phone_number')} keyboardType="phone-pad" placeholder="98XXXXXXXX" />
      <Field label="Email" value={f.email} onChangeText={set('email')} keyboardType="email-address" autoCapitalize="none" hint="We send a 6-digit code here." />
      <Field label="Choose a PIN (4-6 digits)" value={f.pin} onChangeText={set('pin')} keyboardType="number-pad" secureTextEntry maxLength={6} hint="Not 1234 or all the same number." />
      <Field label="Type the PIN again" value={f.pin2} onChangeText={set('pin2')} keyboardType="number-pad" secureTextEntry maxLength={6} />

      <Banner kind="info">2. Licence and citizenship</Banner>
      <Field label="Driving licence number" value={f.license_number} onChangeText={set('license_number')} autoCapitalize="characters" />
      <PhotoField label="Licence photo (front)" value={f.license_photo_front_url} onChange={set('license_photo_front_url')} category="KYC" />
      <Field label="Citizenship number" value={f.citizenship_no} onChangeText={set('citizenship_no')} />
      <PhotoField label="Citizenship photo (front)" value={f.id_doc_front_url} onChange={set('id_doc_front_url')} category="KYC" />

      <Banner kind="info">3. Your vehicle</Banner>
      <Choice label="Vehicle type" value={f.vehicle_category} onChange={set('vehicle_category')} options={VEHICLES} />
      <Field label="Number plate" value={f.vehicle_license_plate} onChangeText={set('vehicle_license_plate')} autoCapitalize="characters" placeholder="BA 2 PA 1234" />
      <Field label="Model" value={f.vehicle_model_name} onChangeText={set('vehicle_model_name')} placeholder="e.g. Honda Shine, Tata Ace" />
      <Field label="Load it can carry (kg, optional)" value={f.payload_capacity_kg} onChangeText={set('payload_capacity_kg')} keyboardType="numeric" />
      <Field label="Bluebook number" value={f.bluebook_number} onChangeText={set('bluebook_number')} />
      <PhotoField label="Bluebook photo" value={f.bluebook_photo_url} onChange={set('bluebook_photo_url')} category="KYC" />

      <Button title="Sign up" kind="amber" onPress={submit} loading={busy} />
      <Link text="‹ Back to sign in" onPress={onBack} />
    </Screen>
  );
}
