import React, { useState } from 'react';
import { Alert, View } from 'react-native';
import { post } from '../../api/client';
import { useApp } from '../../context';
import { APP_TITLE } from '../../config';
import { Badge, Button, Card, Field, H2, Muted, Row, Screen, Section } from '../../ui/kit';
import { PhotoField } from '../../ui/photo';
import { LangSwitch } from '../auth/shared';

const PHOTO_PATH = {
  user: '/api/auth/profile-photo',
  driver: '/api/fleet/driver/profile-photo',
  operator: '/api/equipment/operator/profile-photo',
  guard: '/api/guard/profile-photo',
};

export default function Profile() {
  const { session, t, updateUser, signOut, push } = useApp();
  const user = session.user || {};
  const role = user.user_role;
  const isAccount = session.kind === 'user' && role !== 'warehouse_incharge';
  const [savingPhoto, setSavingPhoto] = useState(false);

  async function savePhoto(url) {
    setSavingPhoto(true);
    try {
      const d = await post(PHOTO_PATH[session.kind] || PHOTO_PATH.user, { photo_url: url || '' });
      await updateUser({ profile_photo_url: d.profile_photo_url || null });
    } catch (e) {
      Alert.alert('Could not save photo', e.message);
    } finally {
      setSavingPhoto(false);
    }
  }

  return (
    <Screen>
      <Card>
        <H2>{user.full_name || '-'}</H2>
        {user.email ? <Row label={t('email')} value={user.email} /> : null}
        {user.phone_number ? <Row label={t('phone')} value={user.phone_number} /> : null}
        {isAccount ? (
          <View style={{ flexDirection: 'row', justifyContent: 'space-between', alignItems: 'center', marginTop: 6 }}>
            <Muted>{t('kycStatus')}</Muted>
            <Badge text={user.kyc_status || 'PENDING_SUBMISSION'} />
          </View>
        ) : null}
        <View style={{ marginTop: 14 }}>
          <PhotoField
            label={t('yourPhoto')}
            value={user.profile_photo_url}
            onChange={savePhoto}
            category="PROFILE_PHOTO"
            round
            hint={savingPhoto ? 'Saving...' : 'Helps clients and staff recognise you. Optional.'}
          />
        </View>
      </Card>

      {isAccount && (
        <Button title={t('kyc')} kind="amber" onPress={() => push('Kyc', { title: t('kyc') })} />
      )}
      {session.kind === 'user' && (
        <Button title={t('notifications')} kind="light" onPress={() => push('Notifications', { title: t('notifications') })} style={{ marginTop: 10 }} />
      )}

      {role === 'warehouse_incharge' && <InchargePin />}
      {session.kind === 'user' && <ChangePassword />}

      <Section title={t('language')}><View style={{ marginTop: 4 }}><LangSwitch /></View></Section>

      <Button title={t('signOut')} kind="danger" onPress={signOut} style={{ marginTop: 10 }} />
      <DeleteAccount />
      <Muted style={{ textAlign: 'center', marginTop: 16 }}>{APP_TITLE} · v1.0.0</Muted>
    </Screen>
  );
}

/* G1: change password (email accounts and in-charges) */
function ChangePassword() {
  const [open, setOpen] = useState(false);
  const [cur, setCur] = useState('');
  const [nw, setNw] = useState('');
  const [nw2, setNw2] = useState('');
  const [busy, setBusy] = useState(false);
  async function save() {
    if (nw.length < 8) return Alert.alert('Password', 'The new password needs at least 8 characters.');
    if (nw !== nw2) return Alert.alert('Password', 'The two new passwords do not match.');
    setBusy(true);
    try {
      const d = await post('/api/auth/change-password', { current_password: cur, new_password: nw, confirm_password: nw2 });
      Alert.alert('Saved', d.message || 'Password changed.');
      setOpen(false); setCur(''); setNw(''); setNw2('');
    } catch (e) {
      Alert.alert('Could not change', e.message);
    } finally {
      setBusy(false);
    }
  }
  if (!open) return <Button title="Change password" kind="light" onPress={() => setOpen(true)} style={{ marginTop: 10 }} />;
  return (
    <Card style={{ marginTop: 14 }}>
      <H2>Change password</H2>
      <Field label="Current password" value={cur} onChangeText={setCur} secureTextEntry autoCapitalize="none" />
      <Field label="New password" value={nw} onChangeText={setNw} secureTextEntry autoCapitalize="none" hint="At least 8 characters." />
      <Field label="New password again" value={nw2} onChangeText={setNw2} secureTextEntry autoCapitalize="none" />
      <View style={{ flexDirection: 'row', gap: 8 }}>
        <Button title="Cancel" kind="light" onPress={() => setOpen(false)} style={{ flex: 1 }} />
        <Button title="Save" onPress={save} loading={busy} style={{ flex: 1 }} />
      </View>
    </Card>
  );
}

/* G2: delete account (Google Play requires this). Staff and company drivers are removed by their manager. */
function DeleteAccount() {
  const { session, signOut } = useApp();
  const user = session.user || {};
  const isUser = session.kind === 'user' && user.user_role !== 'warehouse_incharge';
  const isSelfDriver = session.kind === 'driver' && user.is_independent;
  const [open, setOpen] = useState(false);
  const [secret, setSecret] = useState('');
  const [word, setWord] = useState('');
  const [busy, setBusy] = useState(false);
  if (!isUser && !isSelfDriver) {
    return <Muted style={{ textAlign: 'center', marginTop: 14 }}>To remove your account, ask your {session.kind === 'driver' ? 'fleet manager' : session.kind === 'operator' ? 'machine owner' : session.kind === 'guard' ? 'supervisor' : 'KTM-WDC admin'}.</Muted>;
  }
  async function go() {
    setBusy(true);
    try {
      const d = isUser
        ? await post('/api/auth/delete-account', { password: secret, confirm: word.trim() })
        : await post('/api/fleet/independent/delete-account', { pin: secret.trim(), confirm: word.trim() });
      Alert.alert('Account closed', d.message);
      signOut();
    } catch (e) {
      Alert.alert('Could not close account', e.message);
    } finally {
      setBusy(false);
    }
  }
  if (!open) return <Button title="Delete my account" kind="ghost" onPress={() => setOpen(true)} style={{ marginTop: 14 }} />;
  return (
    <Card style={{ marginTop: 14 }}>
      <H2>Delete my account</H2>
      <Muted style={{ marginBottom: 10 }}>
        Your sign-in is closed and your name, email, phone and photo are removed. Bills and invoices are kept because the tax law needs them.
        You cannot undo this. Finish any active lease, unpaid bill, stored goods or trip first.
      </Muted>
      <Field label={isUser ? 'Your password' : 'Your PIN'} value={secret} onChangeText={setSecret} secureTextEntry autoCapitalize="none" keyboardType={isUser ? 'default' : 'number-pad'} />
      <Field label="Type DELETE to confirm" value={word} onChangeText={setWord} autoCapitalize="characters" />
      <View style={{ flexDirection: 'row', gap: 8 }}>
        <Button title="Cancel" kind="light" onPress={() => setOpen(false)} style={{ flex: 1 }} />
        <Button title="Delete forever" kind="danger" onPress={go} loading={busy} disabled={word.trim().toUpperCase() !== 'DELETE' || !secret} style={{ flex: 1 }} />
      </View>
    </Card>
  );
}

function InchargePin() {
  const [password, setPassword] = useState('');
  const [pin, setPin] = useState('');
  const [busy, setBusy] = useState(false);
  async function save() {
    setBusy(true);
    try {
      const d = await post('/api/incharge/set-pin', { current_password: password, pin: pin.trim() });
      Alert.alert('Saved', d.message);
      setPassword('');
      setPin('');
    } catch (e) {
      Alert.alert('Could not save', e.message);
    } finally {
      setBusy(false);
    }
  }
  return (
    <Card style={{ marginTop: 14 }}>
      <H2>Change my app PIN</H2>
      <Field label="Website password" value={password} onChangeText={setPassword} secureTextEntry autoCapitalize="none" />
      <Field label="New PIN (4-6 digits)" value={pin} onChangeText={setPin} keyboardType="number-pad" secureTextEntry maxLength={6} />
      <Button title="Save PIN" onPress={save} loading={busy} />
    </Card>
  );
}
