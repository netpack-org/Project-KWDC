import React, { useEffect, useState } from 'react';
import { Alert, View } from 'react-native';
import { get, post, saveSession } from '../../api/client';
import { useApp } from '../../context';
import { Choice } from '../../ui/kit';
import { forgetBiometric, offerBiometric, readBiometric, savedBiometric } from '../../biometric';
import { AuthButton, AuthField, AuthShell, Link, LinkLine } from './shared';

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

  const [bio, setBio] = useState(null); // the account saved for fingerprint / face sign-in on this phone
  useEffect(() => { savedBiometric().then(setBio); }, []);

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
    let d;
    try {
      d = await post('/api/auth/login', { email: cleanEmail, password });
    } catch (e) {
      if (!e.data || !e.data.needs_code) throw e;
      setCode('');
      setMode('verify');       // the email was never confirmed: the code page comes first
      Alert.alert('Confirm your email', e.message);
      return;
    }
    await offerBiometric(cleanEmail, d.full_name, { email: cleanEmail, password });
    await finish(d);
  });

  const doBiometric = () => wrap(async () => {
    try {
      const login = await readBiometric();
      if (login) await finish(await post('/api/auth/login', login));
    } catch (e) {
      if (e.data && e.data.needs_code) {
        setEmail(e.data.email);
        setMode('verify');
        throw e;
      }
      if (e.status === 401) { // the password was changed since
        await forgetBiometric();
        setBio(null);
        throw new Error('Your password was changed. Please sign in once by typing it.');
      }
      setBio(await savedBiometric());
      throw e;
    }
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

  const toSignIn = () => setMode('signin');
  const [title, text] = {
    signin: ['Let’s sign you in 👋', 'Please enter your email and password'],
    register: ['Create your account', 'Warehouses, trucks and machinery — one account.'],
    verify: ['Check your email', `Enter the 6-digit code we sent to ${cleanEmail}.`],
    forgot: ['Forgot your password?', 'We send a 6-digit code to your email.'],
    reset: ['Choose a new password', `Enter the 6-digit code we sent to ${cleanEmail}.`],
  }[mode];
  const emailField = <AuthField label={t('email')} value={email} onChangeText={setEmail} keyboardType="email-address" autoCapitalize="none" autoComplete="email" />;
  const codeField = <AuthField label={t('otpCode')} value={code} onChangeText={setCode} keyboardType="number-pad" maxLength={6} />;

  return (
    <AuthShell key={mode} title={title} text={text} onBack={mode === 'signin' ? undefined : toSignIn}>
      {mode === 'signin' && (
        <View>
          {emailField}
          <AuthField label={t('password')} value={password} onChangeText={setPassword} secret autoCapitalize="none" autoComplete="password" />
          <Link right text={t('forgotPassword')} onPress={() => setMode('forgot')} />
          <AuthButton title={t('signIn')} onPress={doSignIn} loading={busy} bio={bio} onBiometric={doBiometric} />
          <LinkLine text="Don’t have an account?" link="Register now" onPress={() => setMode('register')} />
        </View>
      )}

      {mode === 'register' && (
        <View>
          <Choice label={t('iAmA')} value={role} onChange={setRole} options={ROLES.map((r) => ({ value: r, label: t(`role_${r}`) }))} />
          <AuthField label={t('fullName')} value={fullName} onChangeText={setFullName} autoCapitalize="words" />
          <AuthField label={t('company')} value={company} onChangeText={setCompany} autoCapitalize="words" required={false} />
          {emailField}
          <AuthField label={t('phone')} value={phone} onChangeText={setPhone} keyboardType="phone-pad" />
          <AuthField label={t('password')} value={password} onChangeText={setPassword} secret autoCapitalize="none" hint="At least 8 characters." />
          <AuthButton title={t('register')} onPress={doRegister} loading={busy} />
          <LinkLine text="Already have an account?" link={t('signIn')} onPress={toSignIn} />
        </View>
      )}

      {mode === 'verify' && (
        <View>
          {codeField}
          <AuthButton title={t('verify')} onPress={doVerify} loading={busy} />
          <Link text="Send the code again" onPress={() => wrap(async () => {
            const d = await post('/api/auth/resend-otp', { email: cleanEmail });
            Alert.alert('Sent', d.message || 'A new code was sent.');
          })} />
        </View>
      )}

      {mode === 'forgot' && (
        <View>
          {emailField}
          <AuthButton title={t('sendCode')} onPress={doForgot} loading={busy} />
        </View>
      )}

      {mode === 'reset' && (
        <View>
          {codeField}
          <AuthField label={t('newPassword')} value={password} onChangeText={setPassword} secret autoCapitalize="none" hint="At least 8 characters." />
          <AuthButton title={t('resetPassword')} onPress={doReset} loading={busy} />
        </View>
      )}
    </AuthShell>
  );
}
