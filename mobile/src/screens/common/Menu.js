// The Menu page of both apps: curved top with the person's photo, then everything that is not a daily task.
// rows: the extra rows of this kind of account. facts: two-column details under the name.
import React, { useEffect, useState } from 'react';
import { Alert, Image, Linking, Pressable, View } from 'react-native';
import { Text } from '../../ui/text';
import { useApp } from '../../context';
import { biometricKinds, forgetBiometric, savedBiometric } from '../../biometric';
import { APP_TITLE, IS_OPS } from '../../config';
import { registerPush } from '../../notify';
import { Avatar, Button, C, Card, Screen, confirm, tr } from '../../ui/kit';
import { Facts, Gradient, ListGroup } from '../../ui/brand';
import { Icon } from '../../ui/icons';

const KYC_WORDS = { VERIFIED: 'Verified', SUBMITTED: 'Being checked', UNDER_REVIEW: 'Being checked', REJECTED: 'Send again' };

export default function Menu({ title = 'Menu', rows = [], facts, onBack }) {
  const { session, t, push, signOut, lang, setLang, dark, setDark } = useApp();
  const user = session.user || {};
  const role = user.user_role;
  const isUser = session.kind === 'user';
  const isAccount = isUser && role !== 'warehouse_incharge';
  const bio = useBiometric();
  const phone = usePhoneAlerts(session);
  const canDelete = isAccount || (session.kind === 'driver' && user.is_independent);

  async function leave() {
    if (await confirm('Sign out?', 'You will need to sign in again on this phone.')) signOut();
  }

  return (
    <Screen style={{ padding: 0, paddingBottom: 40 }}>
      <View style={{ height: 170 }}>
        <Gradient curve />
        <View style={{ flexDirection: 'row', alignItems: 'center', gap: 8, paddingHorizontal: 18, paddingTop: 20 }}>
          {onBack ? (
            <Pressable onPress={onBack} hitSlop={14} accessibilityRole="button" accessibilityLabel="Back"><Icon name="left" size={24} width={2.4} color="#fff" /></Pressable>
          ) : null}
          <Text style={{ fontSize: 23, fontWeight: '500', color: '#fff' }}>{tr(title)}</Text>
        </View>
      </View>
      <View style={{ alignItems: 'center', marginTop: -84, marginBottom: 24, paddingHorizontal: 18 }}>
        <Pressable onPress={() => push('MyDetails', { title: 'My details' })} accessibilityRole="button" accessibilityLabel="My details">
          <View style={{ borderRadius: 64, borderWidth: 4, borderColor: C.bg }}><Avatar url={user.profile_photo_url} name={user.full_name} size={116} /></View>
          <View style={{ position: 'absolute', right: 2, bottom: 4, width: 36, height: 36, borderRadius: 18, backgroundColor: C.card, borderWidth: 1, borderColor: C.border, alignItems: 'center', justifyContent: 'center' }}>
            <Icon name="camera" size={19} />
          </View>
        </Pressable>
        <Text style={{ fontSize: 22, fontWeight: '500', color: C.text, marginTop: 12, textAlign: 'center' }}>{user.full_name || '-'}</Text>
        <Text style={{ fontSize: 16, color: C.muted, marginTop: 2 }}>{user.phone_number || user.email || ''}</Text>
      </View>

      <View style={{ paddingHorizontal: 20 }}>
        {facts ? <Card style={{ marginBottom: 24, paddingTop: 0 }}><Facts pairs={facts} /></Card> : null}

        <ListGroup title="General" rows={[
          ...rows,
          isAccount && { icon: 'doc', title: 'My KYC information', text: 'Your papers and their status', value: KYC_WORDS[user.kyc_status] || 'Not sent', onPress: () => push('Kyc', { title: t('kyc') }) },
          { icon: 'user', title: 'My details', text: 'Name, mobile number and photo', onPress: () => push('MyDetails', { title: 'My details' }) },
          isUser && { icon: 'bell', title: 'Notifications', text: 'Messages from KTM-WDC', onPress: () => push('Notifications', { title: t('notifications') }) },
        ]} />

        <ListGroup title="Security" rows={[
          isUser && { icon: 'key', title: 'Change password', text: 'Choose a new password', onPress: () => push('ChangePassword', { title: 'Change password' }) },
          role === 'warehouse_incharge' && { icon: 'key', title: 'Change my app PIN', text: 'The PIN you type to sign in here', onPress: () => push('ChangePin', { title: 'Change my app PIN' }) },
          bio.can && { icon: bio.can.finger ? 'finger' : 'face', title: 'Fingerprint or face sign-in', text: 'Sign in without typing', on: bio.on, onChange: bio.change },
        ]} />

        <ListGroup title="App" rows={[
          { icon: 'globe', title: 'Language', text: 'English or Nepali', value: lang === 'ne' ? 'नेपाली' : 'English', onPress: () => setLang(lang === 'ne' ? 'en' : 'ne') },
          { icon: 'bell', title: 'Phone notifications', text: phone.text, value: phone.value, onPress: phone.press },
          { icon: 'moon', title: 'Dark look', text: 'Easier on the eyes at night', on: dark, onChange: setDark },
        ]} />

        <ListGroup title="Help and account" rows={[
          !IS_OPS && { icon: 'info', title: 'Open the full website', text: 'All reports and settings', onPress: () => Linking.openURL('https://ktmwdc.vercel.app/login') },
          { icon: 'shield', title: 'Privacy policy', text: 'What we keep and who can see it', onPress: () => Linking.openURL('https://ktmwdc.vercel.app/privacy') },
          canDelete && { icon: 'trash', title: 'Delete my account', text: 'Close your account for good', danger: true, onPress: () => push('DeleteAccount', { title: 'Delete my account' }) },
        ]} />

        <Button title={t('signOut')} kind="danger" onPress={leave} style={{ alignSelf: 'center', width: '66%', height: 56, marginTop: 8 }} />

        <View style={{ alignItems: 'center', marginTop: 34 }}>
          <Image source={require('../../../assets/logo-mark.png')} style={{ width: 54, height: 54 }} />
          <Text style={{ fontSize: 17, fontWeight: '700', color: C.text, marginTop: 6 }}>{APP_TITLE}</Text>
          <Text style={{ fontSize: 13, color: C.muted, marginTop: 4 }}>{`v1.1.0 · © ${new Date().getFullYear()} KTM-WDC`}</Text>
          {canDelete ? null : (
            <Text style={{ fontSize: 13, color: C.muted, marginTop: 10, textAlign: 'center' }}>
              {tr(`To remove your account, ask your ${session.kind === 'driver' ? 'fleet manager' : session.kind === 'operator' ? 'machine owner' : session.kind === 'guard' ? 'supervisor' : 'KTM-WDC admin'}.`)}
            </Text>
          )}
        </View>
      </View>
      {IS_OPS ? <View style={{ height: 60 }} /> : null}
    </Screen>
  );
}

const ALERTS = {
  on: { value: 'On', text: 'Messages arrive also when the app is closed' },
  blocked: { value: 'Off', text: 'Not allowed on this phone. Tap to open settings' },
  off: { value: 'Off', text: 'Could not connect. Tap to try again' },
};

/** Do messages reach this phone while the app is closed? */
function usePhoneAlerts(session) {
  const [state, setState] = useState(null);
  const check = () => registerPush(session).then(setState);
  useEffect(() => { check(); }, []); // eslint-disable-line react-hooks/exhaustive-deps
  return { ...(ALERTS[state] || { value: '...', text: 'Checking' }), press: () => (state === 'blocked' ? Linking.openSettings() : check()) };
}

/** Fingerprint / face switch: can is null on phones (or older installed apps) that cannot do it. */
function useBiometric() {
  const [can, setCan] = useState(null);
  const [on, setOn] = useState(false);
  useEffect(() => { biometricKinds().then(setCan); savedBiometric().then((x) => setOn(!!x)); }, []);
  async function change() {
    await forgetBiometric();
    setOn(false);
    Alert.alert('Fingerprint or face sign-in', on ? 'Turned off on this phone.' : 'Sign out and sign in once by typing. The app then asks to use your fingerprint or face.');
  }
  return { can, on, change };
}
