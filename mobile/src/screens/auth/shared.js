import React, { useEffect, useState } from 'react';
import { Alert, BackHandler, Image, KeyboardAvoidingView, Platform, Pressable, ScrollView, View } from 'react-native';
import { Text, TextInput } from '../../ui/text';
import Svg, { Circle, Path } from 'react-native-svg';
import { get, getApiBaseUrl, setApiBaseUrl } from '../../api/client';
import { useApp } from '../../context';
import { Button, C, Choice, Field, Muted, tr } from '../../ui/kit';
import { APP_SUBTITLE, APP_TITLE } from '../../config';

const ROUND = 34;

/**
 * The sign-in page look: navy top with the logo, a white rounded card over it, soft waves at the bottom.
 * onBack shows the arrow (and is used by the phone's own back button).
 */
export function AuthShell({ title, text, onBack, children }) {
  const { lang, setLang } = useApp();
  useEffect(() => {
    if (!onBack) return undefined;
    const sub = BackHandler.addEventListener('hardwareBackPress', () => { onBack(); return true; });
    return () => sub.remove();
  }, [onBack]);
  return (
    <KeyboardAvoidingView style={{ flex: 1, backgroundColor: '#fffdf8' }} behavior={Platform.OS === 'ios' ? 'padding' : undefined}>
      <ScrollView contentContainerStyle={{ flexGrow: 1 }} keyboardShouldPersistTaps="handled" bounces={false}>
        <View style={{ position: 'absolute', top: 0, left: 0, right: 0, height: 430, backgroundColor: C.navy, overflow: 'hidden' }}>
          <Backdrop />
        </View>
        <View style={{ position: 'absolute', bottom: 0, left: 0, right: 0, height: 170 }} pointerEvents="none">
          <Svg width="100%" height="100%" viewBox="0 0 400 170" preserveAspectRatio="none">
            <Path d="M0 60 C 90 10 170 10 250 50 S 360 70 400 45 V170 H0 Z" fill="#fef6e4" />
            <Path d="M0 100 C 80 120 140 70 220 82 S 340 125 400 100 V170 H0 Z" fill="#fdecc8" />
          </Svg>
        </View>

        <View style={{ flexDirection: 'row', justifyContent: 'space-between', alignItems: 'center', paddingHorizontal: 16, paddingTop: 12, minHeight: 56 }}>
          {onBack ? (
            <Pressable onPress={onBack} hitSlop={12} accessibilityRole="button" accessibilityLabel="Back" style={{ width: 40, height: 40, justifyContent: 'center' }}>
              <Svg width={26} height={26} viewBox="0 0 24 24"><Path d="M15 4 L7 12 L15 20" stroke="#fff" strokeWidth={2.6} strokeLinecap="round" strokeLinejoin="round" fill="none" /></Svg>
            </Pressable>
          ) : <View style={{ width: 40 }} />}
          <Pressable onPress={() => setLang(lang === 'ne' ? 'en' : 'ne')} hitSlop={8} accessibilityRole="button" accessibilityLabel="Switch language"
            style={{ borderWidth: 1, borderColor: 'rgba(255,255,255,0.45)', borderRadius: 999, paddingHorizontal: 14, minHeight: 36, justifyContent: 'center' }}>
            <Text style={{ color: '#fff', fontWeight: '700', fontSize: 13 }}>{lang === 'ne' ? 'English' : 'नेपाली'}</Text>
          </Pressable>
        </View>

        <View style={{ alignItems: 'center', marginTop: 4, marginBottom: 24 }}>
          <Image source={require('../../../assets/logo-mark.png')} style={{ width: 68, height: 68, marginBottom: 6 }} />
          <Text style={{ fontSize: 26, fontWeight: '900', color: '#fff', letterSpacing: 0.5 }}>{APP_TITLE}</Text>
          <Text style={{ fontSize: 11, fontWeight: '800', color: C.amber, letterSpacing: 2, marginTop: 2 }}>{APP_SUBTITLE.toUpperCase()}</Text>
        </View>

        <View style={{
          marginHorizontal: 20, backgroundColor: '#fff', borderRadius: ROUND, paddingHorizontal: 20, paddingTop: 28, paddingBottom: 24, minHeight: 400,
          elevation: 6, shadowColor: '#0f172a', shadowOpacity: 0.12, shadowRadius: 18, shadowOffset: { width: 0, height: 8 },
        }}>
          <Text style={{ fontSize: 23, fontWeight: '800', color: C.text, textAlign: 'center' }}>{tr(title)}</Text>
          {text ? <Text style={{ fontSize: 15, lineHeight: 22, color: C.muted, textAlign: 'center', marginTop: 8 }}>{tr(text)}</Text> : null}
          <View style={{ height: 24 }} />
          {children}
        </View>
        <View style={{ paddingHorizontal: 24, paddingBottom: 36 }}><ServerSettings /></View>
      </ScrollView>
    </KeyboardAvoidingView>
  );
}

/** Faint warehouse, box and truck drawings behind the logo. */
function Backdrop() {
  const p = { stroke: '#fff', strokeOpacity: 0.09, strokeWidth: 3, fill: 'none', strokeLinejoin: 'round', strokeLinecap: 'round' };
  return (
    <Svg width="100%" height="100%" viewBox="0 0 400 430" preserveAspectRatio="xMidYMid slice">
      <Path {...p} d="M-20 190 V130 L45 95 L110 130 V190 M5 190 V148 H85 V190 M5 162 H85 M5 176 H85" />
      <Path {...p} d="M300 120 L335 102 L370 120 V160 L335 178 L300 160 Z M300 120 L335 138 L370 120 M335 138 V178" />
      <Path {...p} d="M285 300 H365 V350 H285 Z M365 318 H392 L408 334 V350 H365" />
      <Path {...p} d="M60 40 L82 29 L104 40 V65 L82 76 L60 65 Z M60 40 L82 51 L104 40 M82 51 V76" />
    </Svg>
  );
}

/** Tall box with the label inside; the label moves up when the box is used. secret adds the "show" eye. */
export function AuthField({ label, value, onChangeText, secret, hint, required = true, ...props }) {
  const [focus, setFocus] = useState(false);
  const [show, setShow] = useState(false);
  const up = focus || !!value;
  return (
    <View style={{ marginBottom: 14 }}>
      <View style={{ height: 60, borderRadius: 14, borderWidth: focus ? 2 : 1, borderColor: focus ? C.navy : '#dbe2ea', backgroundColor: '#fff', justifyContent: 'center' }}>
        <Text pointerEvents="none" style={{ position: 'absolute', left: focus ? 15 : 16, top: up ? 8 : 19, fontSize: up ? 12 : 16, color: C.muted }}>
          {tr(label)}{required ? <Text style={{ color: '#dc2626' }}> *</Text> : null}
        </Text>
        <TextInput
          accessibilityLabel={String(tr(label))}
          value={value} onChangeText={onChangeText} secureTextEntry={!!secret && !show}
          onFocus={() => setFocus(true)} onBlur={() => setFocus(false)}
          style={{ height: 58, paddingTop: 20, paddingBottom: 4, paddingLeft: focus ? 15 : 16, paddingRight: secret ? 56 : 16, fontSize: 16, color: C.text }}
          {...props}
        />
        {secret ? (
          <Pressable onPress={() => setShow(!show)} accessibilityRole="button" accessibilityLabel={show ? 'Hide' : 'Show'}
            style={{ position: 'absolute', right: 4, top: 4, width: 50, height: 50, alignItems: 'center', justifyContent: 'center' }}>
            <Svg width={24} height={24} viewBox="0 0 24 24">
              <Path d="M2 12 C5 6.5 8.5 4.5 12 4.5 S19 6.5 22 12 C19 17.5 15.5 19.5 12 19.5 S5 17.5 2 12 Z" stroke="#475569" strokeWidth={1.8} fill="none" strokeLinejoin="round" />
              <Circle cx={12} cy={12} r={3} stroke="#475569" strokeWidth={1.8} fill="none" />
              {show ? <Path d="M4 20 L20 4" stroke="#475569" strokeWidth={1.8} strokeLinecap="round" /> : null}
            </Svg>
          </Pressable>
        ) : null}
      </View>
      {hint ? <Text style={{ fontSize: 12, color: C.muted, marginTop: 4, marginLeft: 4 }}>{tr(hint)}</Text> : null}
    </View>
  );
}

/** The big round-ended button; bio ({finger, face}) adds the fingerprint / face button next to it. */
export function AuthButton({ title, onPress, loading, bio, onBiometric }) {
  return (
    <View style={{ flexDirection: 'row', alignItems: 'center', gap: 14, marginTop: 8 }}>
      <Button title={title} onPress={onPress} loading={loading} style={{ flex: 1, height: 58, borderRadius: 29, marginTop: 0 }} />
      {bio ? (
        <Pressable onPress={onBiometric} disabled={loading} accessibilityRole="button" accessibilityLabel="Sign in with fingerprint or face"
          style={({ pressed }) => ({ flexDirection: 'row', gap: 8, height: 60, minWidth: 60, paddingHorizontal: 13, borderRadius: 30, borderWidth: 1.5, borderColor: C.navy, backgroundColor: '#fef6e4', alignItems: 'center', justifyContent: 'center', opacity: loading || pressed ? 0.6 : 1 })}>
          {bio.finger ? <Fingerprint /> : null}
          {bio.face ? <Face /> : null}
        </Pressable>
      ) : null}
    </View>
  );
}

const INK = { stroke: '#0f172a', strokeWidth: 1.5, fill: 'none', strokeLinecap: 'round', strokeLinejoin: 'round' };

function Fingerprint() {
  return (
    <Svg width={32} height={32} viewBox="0 0 24 24">
      <Path {...INK} d="M6.5 4.2 C9.8 2.3 14.2 2.3 17.5 4.2" />
      <Path {...INK} d="M3.5 9.5 C5.2 6.8 8.3 5 12 5 S18.8 6.8 20.5 9.5" />
      <Path {...INK} d="M5 16.5 C4.2 12 7 8 12 8 S19.8 11.6 19 14.4 C18.4 16.2 15.6 16 15.4 13.8 C15.2 11.8 14 11 12 11 C9.6 11 8.2 12.8 8.5 15.2 C8.8 17.6 9.8 19.6 11.4 21" />
      <Path {...INK} d="M12 14 C12 17 13.6 19 16.6 19.2" />
    </Svg>
  );
}

function Face() {
  return (
    <Svg width={32} height={32} viewBox="0 0 24 24">
      <Path {...INK} d="M3 8 V5 A2 2 0 0 1 5 3 H8 M16 3 H19 A2 2 0 0 1 21 5 V8 M21 16 V19 A2 2 0 0 1 19 21 H16 M8 21 H5 A2 2 0 0 1 3 19 V16" />
      <Path {...INK} d="M8.5 8.5 V10.5 M15.5 8.5 V10.5 M12.2 8.5 V13 H11 M8.8 15.6 C10.6 17.2 13.4 17.2 15.2 15.6" />
    </Svg>
  );
}

export function Link({ text, onPress, right }) {
  return (
    <Pressable onPress={onPress} accessibilityRole="button" style={{ paddingVertical: 12, alignItems: right ? 'flex-end' : 'center' }}>
      <Text style={{ color: C.text, fontWeight: '700', fontSize: 15 }}>{tr(text)}</Text>
    </Pressable>
  );
}

/** "Don't have an account? Register now" */
export function LinkLine({ text, link, onPress }) {
  return (
    <Pressable onPress={onPress} accessibilityRole="button" style={{ paddingVertical: 14, marginTop: 14 }}>
      <Text style={{ color: C.muted, fontSize: 15, textAlign: 'center' }}>{tr(text)} <Text style={{ color: C.text, fontWeight: '800' }}>{tr(link)}</Text></Text>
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
    <View style={{ marginTop: 20 }}>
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
