import React, { useState } from 'react';
import { Alert, View } from 'react-native';
import { loadSession, post, saveSession } from '../../api/client';
import { useApp } from '../../context';
import { forgetBiometric } from '../../biometric';
import { registerPush } from '../../notify';
import { Badge, Button, Card, Field, Muted, Row, Screen } from '../../ui/kit';
import { PhotoField } from '../../ui/photo';
import Menu from './Menu';

const PHOTO_PATH = {
  user: '/api/auth/profile-photo',
  driver: '/api/fleet/driver/profile-photo',
  operator: '/api/equipment/operator/profile-photo',
  guard: '/api/guard/profile-photo',
};

/** The Menu page opened by tapping the photo (used where the app has no Menu tab). */
export default function Profile() {
  const { pop } = useApp();
  return <Menu title="Profile" onBack={pop} />;
}
Profile.ownHeader = true;

export function MyDetails() {
  const { session, t, updateUser } = useApp();
  const user = session.user || {};
  const isAccount = session.kind === 'user' && user.user_role !== 'warehouse_incharge';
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
        <PhotoField
          label={t('yourPhoto')}
          value={user.profile_photo_url}
          onChange={savePhoto}
          category="PROFILE_PHOTO"
          round
          hint={savingPhoto ? 'Saving...' : 'Helps clients and staff recognise you. Optional.'}
        />
      </Card>
      <Card>
        <Row label={t('fullName')} value={user.full_name} />
        {user.email ? <Row label={t('email')} value={user.email} /> : null}
        {user.phone_number ? <Row label={t('phone')} value={user.phone_number} /> : null}
        {isAccount ? (
          <View style={{ flexDirection: 'row', justifyContent: 'space-between', alignItems: 'center', marginTop: 6 }}>
            <Muted>{t('kycStatus')}</Muted>
            <Badge text={user.kyc_status || 'PENDING_SUBMISSION'} />
          </View>
        ) : null}
      </Card>
    </Screen>
  );
}

/* G1: change password (email accounts and in-charges) */
export function ChangePassword() {
  const { pop } = useApp();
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
      const now = await loadSession(); // the old sign-in ended with the old password
      if (now && d.access_token) await saveSession({ ...now, token: d.access_token });
      if (now) registerPush(now); // a new password also ends the old phone sign-ups for notifications
      await forgetBiometric(); // the saved sign-in no longer fits
      Alert.alert('Saved', d.message || 'Password changed.');
      pop();
    } catch (e) {
      Alert.alert('Could not change', e.message);
    } finally {
      setBusy(false);
    }
  }
  return (
    <Screen><Card>
      <Field label="Current password" value={cur} onChangeText={setCur} secureTextEntry autoCapitalize="none" />
      <Field label="New password" value={nw} onChangeText={setNw} secureTextEntry autoCapitalize="none" hint="At least 8 characters." />
      <Field label="New password again" value={nw2} onChangeText={setNw2} secureTextEntry autoCapitalize="none" />
      <View style={{ flexDirection: 'row', gap: 8 }}>
        <Button title="Cancel" kind="light" onPress={pop} style={{ flex: 1 }} />
        <Button title="Save" onPress={save} loading={busy} style={{ flex: 1 }} />
      </View>
    </Card></Screen>
  );
}

/* G2: delete account (Google Play requires this). Staff and company drivers are removed by their manager. */
export function DeleteAccount() {
  const { session, signOut, pop } = useApp();
  const user = session.user || {};
  const isUser = session.kind === 'user' && user.user_role !== 'warehouse_incharge';
  const [secret, setSecret] = useState('');
  const [word, setWord] = useState('');
  const [busy, setBusy] = useState(false);
  async function go() {
    setBusy(true);
    try {
      const d = isUser
        ? await post('/api/auth/delete-account', { password: secret, confirm: word.trim() })
        : await post('/api/fleet/independent/delete-account', { pin: secret.trim(), confirm: word.trim() });
      await forgetBiometric();
      Alert.alert('Account closed', d.message);
      signOut();
    } catch (e) {
      Alert.alert('Could not close account', e.message);
    } finally {
      setBusy(false);
    }
  }
  return (
    <Screen><Card>
      <Muted style={{ marginBottom: 10 }}>
        Your sign-in is closed and your name, email, phone and photo are removed. Bills and invoices are kept because the tax law needs them.
        You cannot undo this. Finish any active lease, unpaid bill, stored goods or trip first.
      </Muted>
      <Field label={isUser ? 'Your password' : 'Your PIN'} value={secret} onChangeText={setSecret} secureTextEntry autoCapitalize="none" keyboardType={isUser ? 'default' : 'number-pad'} />
      <Field label="Type DELETE to confirm" value={word} onChangeText={setWord} autoCapitalize="characters" />
      <View style={{ flexDirection: 'row', gap: 8 }}>
        <Button title="Cancel" kind="light" onPress={pop} style={{ flex: 1 }} />
        <Button title="Delete forever" kind="danger" onPress={go} loading={busy} disabled={word.trim().toUpperCase() !== 'DELETE' || !secret} style={{ flex: 1 }} />
      </View>
    </Card></Screen>
  );
}

export function ChangePin() {
  const { pop } = useApp();
  const [password, setPassword] = useState('');
  const [pin, setPin] = useState('');
  const [busy, setBusy] = useState(false);
  async function save() {
    setBusy(true);
    try {
      const d = await post('/api/incharge/set-pin', { current_password: password, pin: pin.trim() });
      await forgetBiometric();
      Alert.alert('Saved', d.message);
      pop();
    } catch (e) {
      Alert.alert('Could not save', e.message);
    } finally {
      setBusy(false);
    }
  }
  return (
    <Screen><Card>
      <Field label="Website password" value={password} onChangeText={setPassword} secureTextEntry autoCapitalize="none" />
      <Field label="New PIN (4-6 digits)" value={pin} onChangeText={setPin} keyboardType="number-pad" secureTextEntry maxLength={6} />
      <Button title="Save PIN" onPress={save} loading={busy} />
    </Card></Screen>
  );
}
