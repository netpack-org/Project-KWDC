import React, { useCallback, useEffect, useMemo, useState } from 'react';
import { ActivityIndicator, BackHandler, Image, Pressable, StyleSheet, Text, View, useColorScheme } from 'react-native';
import { SafeAreaProvider, SafeAreaView } from 'react-native-safe-area-context';
import { StatusBar } from 'expo-status-bar';
import { AppContext } from './src/context';
import { translate } from './src/i18n';
import { IS_OPS, APP_TITLE } from './src/config';
import { clearSession, get, getLang, loadSession, saveSession, setLangStored, setUnauthorizedHandler, getApiBaseUrl } from './src/api/client';
import { Avatar, Button, C, H2, Muted, applyScheme, setKitLang, tr, themed } from './src/ui/kit';
import { SCREENS, homeFor, roleLabel } from './src/screens/registry';
import { onNotificationTap, registerPush } from './src/notify';
import { useAppUpdate } from './src/updates';

export default function App() {
  return (
    <SafeAreaProvider>
      <Root />
    </SafeAreaProvider>
  );
}

function Root() {
  const [booting, setBooting] = useState(true);
  const [session, setSession] = useState(null);
  const [lang, setLang] = useState('en');
  const [stack, setStack] = useState([]); // [{name, props}]
  const [tabRequest, setTabRequest] = useState(null); // {key, at}: a notification asks the home screen to show a tab
  const phoneScheme = useColorScheme();
  // Sign-in screens always use the brand look (Client app white, Ops app navy).
  // After sign-in the app follows the phone's light / dark setting.
  applyScheme(session ? phoneScheme === 'dark' : IS_OPS);
  setKitLang(lang);

  useEffect(() => {
    (async () => {
      await getApiBaseUrl();
      const [s, l] = await Promise.all([loadSession(), getLang()]);
      setSession(s);
      setLang(l);
      setBooting(false);
    })();
  }, []);

  const signOut = useCallback(async () => {
    await clearSession();
    setStack([]);
    setSession(null);
  }, []);

  useEffect(() => {
    setUnauthorizedHandler(() => { signOut(); });
  }, [signOut]);

  const push = useCallback((name, props = {}) => setStack((st) => [...st, { name, props }]), []);
  const appUpdate = useAppUpdate();

  // G3: unread notification count for the bell in the header (email accounts and in-charges).
  const [unread, setUnread] = useState(0);
  useEffect(() => {
    if (!session || session.kind !== 'user') { setUnread(0); return undefined; }
    let alive = true;
    const load = () => get('/api/warehouses/notifications', { unread_only: true })
      .then((d) => { if (alive) setUnread(Number(d.unread_count) || 0); })
      .catch(() => {});
    load();
    const timer = setInterval(load, 60000);
    return () => { alive = false; clearInterval(timer); };
  }, [session, stack.length]);
  const pop = useCallback(() => setStack((st) => st.slice(0, -1)), []);

  // Push notifications: register this phone, and open the right screen when one is tapped.
  const signedIn = session ? `${session.kind}-${(session.user && session.user.id) || ''}` : '';
  useEffect(() => {
    if (!session) return undefined;
    registerPush(session);
    return onNotificationTap((data) => {
      if (!data) return;
      if (!IS_OPS && ['freight', 'assist', 'pass'].includes(data.kind) && data.id) {
        setStack([{ name: 'Track', props: { title: data.ref || '', kind: data.kind, id: data.id } }]);
      } else if (data.kind === 'rating') {
        setStack([]);
        setTabRequest({ key: 'trip', at: Date.now() });
      } else if (session.kind === 'user') {
        setStack([{ name: 'Notifications', props: { title: translate(lang, 'notifications') } }]);
      }
    });
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [signedIn]);

  useEffect(() => {
    const sub = BackHandler.addEventListener('hardwareBackPress', () => {
      if (stack.length) { pop(); return true; }
      return false;
    });
    return () => sub.remove();
  }, [stack.length, pop]);

  const ctx = useMemo(() => ({
    session,
    lang,
    t: (k) => translate(lang, k),
    setLang: async (l) => { setLang(l); await setLangStored(l); },
    signIn: async (s) => { await saveSession(s); setStack([]); setSession(s); },
    updateUser: async (patch) => {
      setSession((cur) => {
        if (!cur) return cur;
        const next = { ...cur, user: { ...cur.user, ...patch } };
        saveSession(next);
        return next;
      });
    },
    signOut,
    push,
    pop,
    tabRequest,
    openTab: (key) => setTabRequest({ key, at: Date.now() }),
  }), [session, lang, signOut, push, pop, tabRequest]);

  if (booting) {
    return (
      <View style={[styles.center, { backgroundColor: IS_OPS ? C.navy : '#fff' }]}>
        <Image source={require('./assets/logo-mark.png')} style={{ width: 72, height: 72, marginBottom: 16 }} />
        <ActivityIndicator color={C.amber} />
      </View>
    );
  }

  let body;
  if (!session) {
    const Login = SCREENS[IS_OPS ? 'OpsLogin' : 'ClientLogin'];
    body = <Login />;
  } else if (stack.length) {
    const top = stack[stack.length - 1];
    const Comp = SCREENS[top.name];
    body = (
      <View style={{ flex: 1 }}>
        <View style={styles.subHeader}>
          <Pressable onPress={pop} hitSlop={12} style={styles.backBtn}><Text style={styles.backText}>‹ {translate(lang, 'back')}</Text></Pressable>
          <Text style={styles.subTitle} numberOfLines={1}>{tr(top.props.title || '')}</Text>
        </View>
        {Comp ? <Comp {...top.props} /> : <Muted>Screen not found.</Muted>}
      </View>
    );
  } else {
    const Home = homeFor(session);
    const user = session.user || {};
    body = (
      <View style={{ flex: 1 }}>
        <View style={styles.header}>
          <Image source={require('./assets/logo-mark.png')} style={{ width: 30, height: 30, marginRight: 10 }} />
          <View style={{ flex: 1 }}>
            <Text style={styles.headerName} numberOfLines={1}>{user.full_name || APP_TITLE}</Text>
            <Text style={styles.headerRole} numberOfLines={1}>{roleLabel(session, lang)}</Text>
          </View>
          {IS_OPS ? (
            <Pressable
              onPress={async () => { const l = lang === 'ne' ? 'en' : 'ne'; setLang(l); await setLangStored(l); }}
              hitSlop={8} style={styles.langBtn} accessibilityLabel="Switch language"
            >
              <Text style={styles.langText}>{lang === 'ne' ? 'EN' : 'नेपाली'}</Text>
            </Pressable>
          ) : null}
          {session.kind === 'user' ? (
            <Pressable onPress={() => push('Notifications', { title: translate(lang, 'notifications') })} hitSlop={8} style={styles.bell}>
              <Text style={{ fontSize: 20 }}>🔔</Text>
              {unread > 0 ? <View style={styles.bellBadge}><Text style={styles.bellText}>{unread > 99 ? '99+' : unread}</Text></View> : null}
            </Pressable>
          ) : null}
          <Pressable onPress={() => push('Profile', { title: translate(lang, 'profile') })} hitSlop={8}>
            <Avatar url={user.profile_photo_url} name={user.full_name} size={38} />
          </Pressable>
        </View>
        {Home ? <Home /> : <Unsupported />}
      </View>
    );
  }

  return (
    <AppContext.Provider value={ctx}>
      <SafeAreaView style={{ flex: 1, backgroundColor: C.navy }} edges={['top', 'bottom']}>
        <StatusBar style="light" />
        {appUpdate.ready ? (
          <Pressable onPress={appUpdate.restart} style={styles.updateBar} accessibilityRole="button">
            <Text style={styles.updateText}>{lang === 'ne' ? 'नयाँ संस्करण तयार छ' : 'New version ready'}</Text>
            <Text style={styles.updateBtn}>{lang === 'ne' ? 'रिस्टार्ट गर्नुहोस्' : 'Restart'}</Text>
          </Pressable>
        ) : null}
        <View style={{ flex: 1, backgroundColor: C.bg }}>{body}</View>
      </SafeAreaView>
    </AppContext.Provider>
  );
}

function Unsupported() {
  const { signOut, session } = React.useContext(AppContext);
  const role = session && session.user ? session.user.user_role : '';
  return (
    <View style={{ padding: 24 }}>
      <H2>This account works on the website</H2>
      <Muted style={{ marginBottom: 16 }}>
        {role === 'warehouse_incharge'
          ? 'Warehouse in-charges use the KTM-WDC Ops app (phone + PIN).'
          : 'Please use https://ktmwdc.vercel.app for this account type.'}
      </Muted>
      <Button title="Sign out" onPress={signOut} />
    </View>
  );
}

const styles = themed(() => StyleSheet.create({
  updateBar: { flexDirection: 'row', alignItems: 'center', justifyContent: 'space-between', backgroundColor: '#f59e0b', paddingHorizontal: 16, paddingVertical: 10 },
  updateText: { color: '#0f172a', fontWeight: '800', fontSize: 14 },
  updateBtn: { color: '#fff', backgroundColor: '#0f172a', fontWeight: '800', fontSize: 13, paddingHorizontal: 12, paddingVertical: 6, borderRadius: 8, overflow: 'hidden' },
  center: { flex: 1, alignItems: 'center', justifyContent: 'center' },
  header: { flexDirection: 'row', alignItems: 'center', backgroundColor: C.navy, paddingHorizontal: 14, paddingVertical: 10 },
  headerName: { color: '#fff', fontSize: 16, fontWeight: '800' },
  headerRole: { color: C.amber, fontSize: 11, fontWeight: '800', marginTop: 2, letterSpacing: 0.5 },
  subHeader: { flexDirection: 'row', alignItems: 'center', backgroundColor: C.navy, paddingHorizontal: 12, paddingVertical: 12 },
  backBtn: { paddingRight: 12 },
  backText: { color: C.amber, fontSize: 16, fontWeight: '800' },
  subTitle: { color: '#fff', fontSize: 16, fontWeight: '800', flex: 1 },
  bell: { marginRight: 14, padding: 2 },
  langBtn: { marginRight: 12, borderWidth: 1, borderColor: C.amber, borderRadius: 10, paddingHorizontal: 10, minHeight: 34, justifyContent: 'center' },
  langText: { color: C.amber, fontSize: 13, fontWeight: '900' },
  bellBadge: { position: 'absolute', top: -4, right: -8, minWidth: 18, height: 18, borderRadius: 9, backgroundColor: '#ef4444', alignItems: 'center', justifyContent: 'center', paddingHorizontal: 4 },
  bellText: { color: '#fff', fontSize: 10, fontWeight: '900' },
}));
