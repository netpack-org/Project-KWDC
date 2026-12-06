import React, { useState } from 'react';
import { Alert, Image, Pressable, Text, View } from 'react-native';
import { get, post, saveSession } from '../../api/client';
import { useApp } from '../../context';
import { APP_SUBTITLE, APP_TITLE } from '../../config';
import { Button, C, Choice, Field, H1, Muted, Screen } from '../../ui/kit';
import { LangSwitch, ServerSettings } from './shared';

const ROLES = ['commercial_client', 'property_owner', 'equipment_owner', 'fleet_partner'];

function userFromToken(d) {
  return {
    user_id: d.user_id,
    full_name: d.full_name,
    email: d.email,
    user_role: d.user_role,
    kyc_status: d.kyc_status,
    is_verified: d.is_verified,
    fleet_operator_type: d.fleet_operator_type,
  };
}

export default function ClientLogin() {
  const { t, signIn } = useApp();
  const [mode, setMode] = useState('signin'); // signin | register | verify | forgot | reset
  const [email, setEmail] = useState('');
  const [password, setPassword] = useState('');
  const [fullName, setFullName] = useState('');
  const [company, setCompany] = useState('');
  const [phone, setPhone] = useState('');
  const [role, setRole] = useState('commercial_client');
  const [code, setCode] = useState('');
  const [busy, setBusy] = useState(false);

  const cleanEmail = email.trim().toLowerCase();

  async function wrap(fn) {
    setBusy(true);
    try { await fn(); } catch (e) { Alert.alert('Problem', e.message); } finally { setBusy(false); }
  }

  async function finish(d) {
    const sess = { token: d.access_token, kind: 'user', user: userFromToken(d) };
    await saveSession(sess); // lets the next call use the new token
    try {
      const me = await get('/api/auth/me');
      sess.user.profile_photo_url = me.profile_photo_url;
      sess.user.fleet_operator_type = me.fleet_operator_type;
    } catch (e) { /* photo is not important for sign-in */ }
    await signIn(sess);
  }

  const doSignIn = () => wrap(async () => {
    if (!cleanEmail || !password) throw new Error('Enter your email and password.');
    const d = await post('/api/auth/login', { email: cleanEmail, password });
    await finish(d);
  });

  const doRegister = () => wrap(async () => {
    if (!fullName.trim() || !cleanEmail || !phone.trim()) throw new Error('Fill in your name, email and mobile number.');
    if (password.length < 8) throw new Error('Password must be at least 8 characters.');
    const d = await post('/api/auth/register', {
      role, full_name: fullName.trim(), company_name: company.trim() || undefined, email: cleanEmail,
      phone_number: phone.trim(), operating_location: 'Kathmandu Valley', password, confirm_password: password,
    });
    Alert.alert('Code sent', d.message || 'We sent a 6-digit code to your email.');
    setMode('verify');
  });

  const doVerify = () => wrap(async () => {
    if (code.trim().length !== 6) throw new Error('Enter the 6-digit code from your email.');
    const d = await post('/api/auth/verify-otp', { email: cleanEmail, otp_code: code.trim() });
    await finish(d);
  });

  const doForgot = () => wrap(async () => {
    if (!cleanEmail) throw new Error('Enter your email first.');
    const d = await post('/api/auth/forgot-password', { email: cleanEmail });
    Alert.alert('Code sent', d.message || 'Check your email for the reset code.');
    setMode('reset');
  });

  const doReset = () => wrap(async () => {
    if (password.length < 8) throw new Error('New password must be at least 8 characters.');
    const d = await post('/api/auth/reset-password', { email: cleanEmail, otp_code: code.trim(), new_password: password, confirm_password: password });
    Alert.alert('Done', d.message || 'Password changed. Please sign in.');
    setPassword('');
    setCode('');
    setMode('signin');
  });

  return (
    <Screen style={{ paddingTop: 30 }}>
      <View style={{ alignItems: 'center', marginBottom: 20 }}>
        <Image source={require('../../../assets/logo-mark.png')} style={{ width: 72, height: 72, marginBottom: 10 }} />
        <H1 style={{ marginBottom: 0 }}>{APP_TITLE}</H1>
        <Muted>{APP_SUBTITLE}</Muted>
      </View>
      <LangSwitch />

      {mode === 'signin' && (
        <View>
          <Field label={t('email')} value={email} onChangeText={setEmail} keyboardType="email-address" autoCapitalize="none" autoComplete="email" />
          <Field label={t('password')} value={password} onChangeText={setPassword} secureTextEntry autoCapitalize="none" />
          <Button title={t('signIn')} onPress={doSignIn} loading={busy} />
          <Link text={t('forgotPassword')} onPress={() => setMode('forgot')} />
          <View style={{ height: 1, backgroundColor: C.border, marginVertical: 18 }} />
          <Muted style={{ textAlign: 'center', marginBottom: 6 }}>New to KTM-WDC?</Muted>
          <Button title={t('register')} kind="amber" onPress={() => setMode('register')} />
        </View>
      )}

      {mode === 'register' && (
        <View>
          <Choice label={t('iAmA')} value={role} onChange={setRole} options={ROLES.map((r) => ({ value: r, label: t(`role_${r}`) }))} />
          <Field label={t('fullName')} value={fullName} onChangeText={setFullName} autoCapitalize="words" />
          <Field label={t('company')} value={company} onChangeText={setCompany} autoCapitalize="words" />
          <Field label={t('email')} value={email} onChangeText={setEmail} keyboardType="email-address" autoCapitalize="none" />
          <Field label={t('phone')} value={phone} onChangeText={setPhone} keyboardType="phone-pad" placeholder="98XXXXXXXX" />
          <Field label={t('password')} value={password} onChangeText={setPassword} secureTextEntry autoCapitalize="none" hint="At least 8 characters." />
          <Button title={t('register')} onPress={doRegister} loading={busy} />
          <Link text={`‹ ${t('back')}`} onPress={() => setMode('signin')} />
        </View>
      )}

      {mode === 'verify' && (
        <View>
          <Muted style={{ marginBottom: 12 }}>Enter the 6-digit code we sent to {cleanEmail}.</Muted>
          <Field label={t('otpCode')} value={code} onChangeText={setCode} keyboardType="number-pad" maxLength={6} />
          <Button title={t('verify')} onPress={doVerify} loading={busy} />
          <Link text="Send the code again" onPress={() => wrap(async () => {
            const d = await post('/api/auth/resend-otp', { email: cleanEmail });
            Alert.alert('Sent', d.message || 'A new code was sent.');
          })} />
        </View>
      )}

      {mode === 'forgot' && (
        <View>
          <Field label={t('email')} value={email} onChangeText={setEmail} keyboardType="email-address" autoCapitalize="none" />
          <Button title={t('sendCode')} onPress={doForgot} loading={busy} />
          <Link text={`‹ ${t('back')}`} onPress={() => setMode('signin')} />
        </View>
      )}

      {mode === 'reset' && (
        <View>
          <Field label={t('otpCode')} value={code} onChangeText={setCode} keyboardType="number-pad" maxLength={6} />
          <Field label={t('newPassword')} value={password} onChangeText={setPassword} secureTextEntry autoCapitalize="none" />
          <Button title={t('resetPassword')} onPress={doReset} loading={busy} />
          <Link text={`‹ ${t('back')}`} onPress={() => setMode('signin')} />
        </View>
      )}

      <ServerSettings />
    </Screen>
  );
}

function Link({ text, onPress }) {
  return (
    <Pressable onPress={onPress} style={{ paddingVertical: 12, alignItems: 'center' }}>
      <Text style={{ color: C.blue, fontWeight: '700' }}>{text}</Text>
    </Pressable>
  );
}
