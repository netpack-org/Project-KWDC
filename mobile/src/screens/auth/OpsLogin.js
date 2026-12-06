import React, { useState } from 'react';
import { Alert, Image, Pressable, Text, View } from 'react-native';
import { post } from '../../api/client';
import { useApp } from '../../context';
import { APP_SUBTITLE, APP_TITLE } from '../../config';
import { Button, C, Choice, Field, H1, Muted, Screen } from '../../ui/kit';
import { LangSwitch, ServerSettings } from './shared';

const KINDS = {
  driver: { login: '/api/fleet/driver/login', forgot: '/api/fleet/driver/forgot-pin', reset: '/api/fleet/driver/reset-pin-otp' },
  operator: { login: '/api/equipment/operator/login', forgot: '/api/equipment/operator/forgot-pin', reset: '/api/equipment/operator/reset-pin-otp' },
  incharge: { login: '/api/incharge/pin-login' },
};

export default function OpsLogin() {
  const { t, signIn } = useApp();
  const [kind, setKind] = useState('driver');
  const [mode, setMode] = useState('signin'); // signin | forgot | reset
  const [phone, setPhone] = useState('');
  const [pin, setPin] = useState('');
  const [code, setCode] = useState('');
  const [busy, setBusy] = useState(false);

  async function wrap(fn) {
    setBusy(true);
    try { await fn(); } catch (e) { Alert.alert('Problem', e.message); } finally { setBusy(false); }
  }

  const doSignIn = () => wrap(async () => {
    if (!phone.trim() || !pin.trim()) throw new Error('Enter your mobile number and PIN.');
    const d = await post(KINDS[kind].login, { phone_number: phone.trim(), pin: pin.trim() });
    let user;
    if (kind === 'driver') {
      const dr = d.driver || d;
      user = { ...dr, user_role: 'driver' };
    } else if (kind === 'operator') {
      user = { ...(d.operator || {}), user_role: 'equipment_operator' };
    } else {
      user = { user_id: d.user_id, full_name: d.full_name, email: d.email, phone_number: d.phone_number, user_role: d.user_role, profile_photo_url: d.profile_photo_url };
    }
    await signIn({ token: d.access_token, kind: kind === 'incharge' ? 'user' : kind, user });
  });

  const doForgot = () => wrap(async () => {
    if (!phone.trim()) throw new Error('Enter your mobile number first.');
    const d = await post(KINDS[kind].forgot, { phone_number: phone.trim() });
    Alert.alert('Code sent', d.message || 'A reset code was sent by SMS / to your manager.');
    setMode('reset');
  });

  const doReset = () => wrap(async () => {
    const d = await post(KINDS[kind].reset, { phone_number: phone.trim(), otp_code: code.trim(), new_pin: pin.trim(), confirm_pin: pin.trim() });
    Alert.alert('Done', d.message || 'PIN changed. Please sign in.');
    setPin('');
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
      <Choice
        label={t('iAmA')}
        value={kind}
        onChange={(k) => { setKind(k); setMode('signin'); }}
        options={[{ value: 'driver', label: t('driver') }, { value: 'incharge', label: t('incharge') }, { value: 'operator', label: t('operator') }]}
      />

      {mode === 'signin' && (
        <View>
          <Field label={t('phone')} value={phone} onChangeText={setPhone} keyboardType="phone-pad" placeholder="98XXXXXXXX" />
          <Field label={t('pin')} value={pin} onChangeText={setPin} keyboardType="number-pad" secureTextEntry maxLength={6} />
          <Button title={t('signIn')} onPress={doSignIn} loading={busy} />
          {kind === 'incharge'
            ? <Muted style={{ textAlign: 'center', marginTop: 14 }}>Forgot your PIN? Ask the KTM-WDC admin to set a new one.</Muted>
            : <Link text={t('forgotPin')} onPress={() => setMode('forgot')} />}
          {kind === 'driver' && <Muted style={{ textAlign: 'center', marginTop: 4 }}>Your fleet manager gives you your PIN when they add you.</Muted>}
        </View>
      )}

      {mode === 'forgot' && (
        <View>
          <Field label={t('phone')} value={phone} onChangeText={setPhone} keyboardType="phone-pad" />
          <Button title={t('sendCode')} onPress={doForgot} loading={busy} />
          <Link text={`‹ ${t('back')}`} onPress={() => setMode('signin')} />
        </View>
      )}

      {mode === 'reset' && (
        <View>
          <Field label={t('otpCode')} value={code} onChangeText={setCode} keyboardType="number-pad" maxLength={6} />
          <Field label={`New ${t('pin')} (4-6 digits)`} value={pin} onChangeText={setPin} keyboardType="number-pad" secureTextEntry maxLength={6} />
          <Button title={t('save')} onPress={doReset} loading={busy} />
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
