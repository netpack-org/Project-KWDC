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

      <Section title={t('language')}><View style={{ marginTop: 4 }}><LangSwitch /></View></Section>

      <Button title={t('signOut')} kind="danger" onPress={signOut} style={{ marginTop: 10 }} />
      <Muted style={{ textAlign: 'center', marginTop: 16 }}>{APP_TITLE} · v1.0.0</Muted>
    </Screen>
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
