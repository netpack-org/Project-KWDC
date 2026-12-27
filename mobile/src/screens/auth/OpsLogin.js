import React, { useEffect, useState } from 'react';
import { Alert, View } from 'react-native';
import { post } from '../../api/client';
import { useApp } from '../../context';
import { Banner, Button, Choice, Field, Muted } from '../../ui/kit';
import { PhotoField } from '../../ui/photo';
import { forgetBiometric, offerBiometric, readBiometric, savedBiometric } from '../../biometric';
import { AuthButton, AuthField, AuthShell, Link, LinkLine } from './shared';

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

  const [bio, setBio] = useState(null); // the account saved for fingerprint / face sign-in on this phone
  useEffect(() => { savedBiometric().then(setBio); }, []);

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
    const who = d.driver || d.guard || d.operator || d;
    await offerBiometric(`${d.kind}:${phone.trim()}`, who.full_name, { phone_number: phone.trim(), pin: pin.trim(), kind: d.kind });
    await enter(d);
  });

  const doBiometric = () => wrap(async () => {
    try {
      const login = await readBiometric();
      if (login) await enter(await post('/api/ops/login', login));
    } catch (e) {
      if (e.status === 401) { // the PIN was changed since
        await forgetBiometric();
        setBio(null);
        throw new Error('Your PIN was changed. Please sign in once by typing it.');
      }
      setBio(await savedBiometric());
      throw e;
    }
  });

  async function enter(d) {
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
  }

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

  const toSignIn = () => { setChoices(null); setMode('signin'); };
  const [title, text] = {
    signin: ['Let’s sign you in 👋', 'Please enter your mobile number and PIN'],
    signupCode: ['Finish sign-up', 'Enter the 6-digit code we emailed you, and the PIN you chose.'],
    forgot: ['Forgot your PIN?', 'Guards and in-charges: your supervisor or the KTM-WDC admin sets a new PIN.'],
    reset: ['Choose a new PIN', 'Enter the 6-digit code and your new PIN.'],
  }[mode];
  const phoneField = <AuthField label={t('phone')} value={phone} onChangeText={(v) => { setPhone(v); setChoices(null); }} keyboardType="phone-pad" />;
  const pinField = <AuthField label={mode === 'reset' ? 'New PIN (4-6 digits)' : t('pin')} value={pin} onChangeText={(v) => { setPin(v); setChoices(null); }} keyboardType="number-pad" secret maxLength={6} />;
  const codeField = <AuthField label={t('otpCode')} value={code} onChangeText={setCode} keyboardType="number-pad" maxLength={6} />;

  return (
    <AuthShell key={mode} title={title} text={text} onBack={mode === 'signin' ? undefined : toSignIn}>
      {mode === 'signin' && (
        <View>
          {phoneField}
          {pinField}
          {choices ? (
            <View style={{ marginBottom: 8 }}>
              <Muted style={{ marginBottom: 8 }}>This number has more than one account. Which one do you want to use now?</Muted>
              {choices.map((c) => (
                <Button key={c.kind} title={c.label} kind="light" onPress={() => doSignIn(c.kind)} loading={busy} />
              ))}
            </View>
          ) : (
            <View>
              <Link right text={t('forgotPin')} onPress={() => setMode('forgot')} />
              <AuthButton title={t('signIn')} onPress={() => doSignIn()} loading={busy} bio={bio} onBiometric={doBiometric} />
            </View>
          )}
          <LinkLine text="Own your bike, tempo or truck?" link="Register as a driver" onPress={() => setMode('signup')} />
          <Muted style={{ textAlign: 'center' }}>Driving for a fleet company? Your manager gives you your PIN.</Muted>
        </View>
      )}

      {mode === 'signupCode' && (
        <View>
          {phoneField}
          {codeField}
          {pinField}
          <AuthButton title={t('verify')} onPress={doVerifySignup} loading={busy} />
          <Link text="Send the code again" onPress={() => wrap(async () => {
            const d = await post('/api/fleet/independent/resend-code', { phone_number: phone.trim() });
            Alert.alert('Sent', d.message);
          })} />
        </View>
      )}

      {mode === 'forgot' && (
        <View>
          {phoneField}
          <AuthButton title={t('sendCode')} onPress={doForgot} loading={busy} />
        </View>
      )}

      {mode === 'reset' && (
        <View>
          {codeField}
          {pinField}
          <AuthButton title={t('save')} onPress={doReset} loading={busy} />
        </View>
      )}
    </AuthShell>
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
    <AuthShell title="Independent driver sign-up" text="For people who drive their own bike, tempo or truck. KTM-WDC checks your papers before you get jobs." onBack={onBack}>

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

      <AuthButton title="Sign up" onPress={submit} loading={busy} />
    </AuthShell>
  );
}
