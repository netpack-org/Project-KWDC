import React, { useEffect, useState } from 'react';
import { Alert, Pressable, Text, View } from 'react-native';
import { get, getApiBaseUrl, setApiBaseUrl } from '../../api/client';
import { useApp } from '../../context';
import { Button, C, Choice, Field, Muted } from '../../ui/kit';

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
