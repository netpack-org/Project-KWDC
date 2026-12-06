import React, { useEffect, useState } from 'react';
import { Alert, Image, Pressable, Text, View } from 'react-native';
import { get, getApiBaseUrl, setApiBaseUrl } from '../../api/client';
import { useApp } from '../../context';
import { Button, C, Choice, Field, Muted } from '../../ui/kit';
import { APP_SUBTITLE, APP_TITLE, IS_OPS } from '../../config';

/** Logo block at the top of the sign-in screens (white for the Client app, navy for the Ops app). */
export function BrandHeader({ tagline }) {
  return (
    <View style={{ alignItems: 'center', marginBottom: 22 }}>
      <View style={{
        width: 96, height: 96, borderRadius: 28, alignItems: 'center', justifyContent: 'center', marginBottom: 12,
        backgroundColor: IS_OPS ? C.navy2 : '#fff7ed', borderWidth: 2, borderColor: C.amber,
      }}>
        <Image source={require('../../../assets/logo-mark.png')} style={{ width: 64, height: 64 }} />
      </View>
      <Text style={{ fontSize: 26, fontWeight: '900', color: C.text, letterSpacing: 0.5 }}>{APP_TITLE}</Text>
      <Text style={{ fontSize: 12, fontWeight: '800', color: C.amber, letterSpacing: 2, marginTop: 2 }}>{APP_SUBTITLE.toUpperCase()}</Text>
      {tagline ? <Muted style={{ textAlign: 'center', marginTop: 8 }}>{tagline}</Muted> : null}
    </View>
  );
}

export function Link({ text, onPress }) {
  return (
    <Pressable onPress={onPress} style={{ paddingVertical: 12, alignItems: 'center' }}>
      <Text style={{ color: IS_OPS ? C.amber : C.blue, fontWeight: '700' }}>{text}</Text>
    </Pressable>
  );
}

export function LangSwitch() {
  const { lang, setLang, t } = useApp();
  return (
    <Choice
      label={t('language')}
      value={lang}
      onChange={setLang}
      options={[{ value: 'en', label: 'English' }, { value: 'ne', label: 'नेपाली' }]}
    />
  );
}

/** Hidden "advanced" box to point the app at a test server. Normal users never need it. */
export function ServerSettings() {
  const { t } = useApp();
  const [open, setOpen] = useState(false);
  const [url, setUrl] = useState('');
  useEffect(() => { getApiBaseUrl().then(setUrl); }, []);
  async function save() {
    const clean = await setApiBaseUrl(url);
    setUrl(clean);
    try {
      const h = await get('/health');
      Alert.alert('Connected', `${clean}\nServer: ${h.status || 'OK'}`);
    } catch (e) {
      Alert.alert('Saved, but not reachable', `${clean}\n\n${e.message}`);
    }
  }
  async function reset() {
    setUrl(await setApiBaseUrl(''));
  }
  return (
    <View style={{ marginTop: 28 }}>
      <Pressable onPress={() => setOpen(!open)}><Text style={{ color: C.muted, textAlign: 'center', fontSize: 12 }}>{t('serverSettings')} {open ? '▲' : '▼'}</Text></Pressable>
      {open && (
        <View style={{ marginTop: 10 }}>
          <Field value={url} onChangeText={setUrl} autoCapitalize="none" keyboardType="url" />
          <Muted style={{ marginBottom: 6 }}>Leave as https://ktmwdc.vercel.app unless KTM-WDC support tells you otherwise.</Muted>
          <View style={{ flexDirection: 'row', gap: 8 }}>
            <Button small kind="light" title="Default" onPress={reset} style={{ flex: 1 }} />
            <Button small title="Save & test" onPress={save} style={{ flex: 1 }} />
          </View>
        </View>
      )}
    </View>
  );
}
