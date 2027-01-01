import React, { useCallback, useEffect, useMemo, useState } from 'react';
import { AppState, BackHandler, Image, Pressable, StyleSheet, View } from 'react-native';
import { Text, loadFonts } from './src/ui/text';
import { SafeAreaProvider, SafeAreaView } from 'react-native-safe-area-context';
import AsyncStorage from '@react-native-async-storage/async-storage';
import { StatusBar } from 'expo-status-bar';
import { AppContext, ShowingContext } from './src/context';
import { translate } from './src/i18n';
import { IS_OPS, APP_TITLE } from './src/config';
import { clearSession, get, getLang, loadSession, saveSession, setLangStored, setUnauthorizedHandler, getApiBaseUrl } from './src/api/client';
import { Avatar, Button, C, H2, Muted, PageTop, applyScheme, setKitLang, tr, themed } from './src/ui/kit';
import { Icon } from './src/ui/icons';
import { KeyboardRoom } from './src/ui/keyboard';
import { SCREENS, homeFor, roleLabel } from './src/screens/registry';
import { forgetPush, onNotificationTap, registerPush } from './src/notify';
import { routeFor } from './src/screens/common/Notifications';
import { useAppUpdate } from './src/updates';

export default function App() {
  return (
    <SafeAreaProvider>
      <Root />
    </SafeAreaProvider>
  );
}

let layerNo = 0;
const layer = (name, props) => { layerNo += 1; return { id: layerNo, name, props }; };

/** One page. Pages under the top one stay as they were (same tab, same scroll) but are hidden and do not load. */
function Layer({ on, children }) {
  return (
    <ShowingContext.Provider value={on}>
      <View style={on ? { flex: 1 } : { display: 'none' }}>{children}</View>
    </ShowingContext.Provider>
  );
}

function Root() {
  const [booting, setBooting] = useState(true);
  const [session, setSession] = useState(null);
  const [lang, setLang] = useState('en');
  const [stack, setStack] = useState([]); // [{name, props}]
  const [tabRequest, setTabRequest] = useState(null); // {key, at}: a notification asks the home screen to show a tab
  const [homeTab, setHomeTab] = useState(null); // the bottom tab now showing
  const [dark, setDarkState] = useState(false); // Menu > Dark look (off unless the person turns it on)
  applyScheme(session ? dark : false);
  setKitLang(lang);

  useEffect(() => {
    (async () => {
      await getApiBaseUrl();
      const [s, l, d] = await Promise.all([loadSession(), getLang(), AsyncStorage.getItem('kwdc_dark').catch(() => null), loadFonts()]);
      setDarkState(d === '1');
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

  const push = useCallback((name, props = {}) => setStack((st) => [...st, layer(name, props)]), []);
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
    if (booting) return undefined;
    if (!session) { forgetPush(); return undefined; } // just signed out, or a sign-out without internet is finished now
    registerPush(session);
    return onNotificationTap((data) => {
      if (!data) return;
      if (!IS_OPS && ['freight', 'assist', 'pass'].includes(data.kind) && data.id) {
        setStack([layer('Track', { title: data.ref || '', kind: data.kind, id: data.id })]);
      } else if (['rating', 'newtrip', 'job'].includes(data.kind) && session.kind === 'driver') {
        setStack([]);
        setTabRequest({ key: data.kind === 'job' ? 'jobs' : 'trip', at: Date.now() });
      } else if (session.kind === 'driver') { // messages about the owner's account, for a driver with their own truck
        setStack([]);
        setTabRequest({ key: /COMMISSION|PAYOUT|PAYMENT|DEPOSIT/.test(data.event_type || '') ? 'earn' : 'jobs', at: Date.now() });
      } else if (session.kind === 'guard' || session.kind === 'operator') {
        setStack([]);
      } else if (session.kind === 'user') {
        const to = routeFor(session.user && session.user.user_role, data); // straight to the page it is about
        if (to && to.tab) setTabRequest({ key: to.tab, at: Date.now() });
        setStack(!to || to.screen ? [to ? layer(to.screen, { title: translate(lang, to.title) || to.title }) : layer('Notifications', { title: translate(lang, 'notifications') })] : []);
      }
    });
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [signedIn, booting]);

  // KTM-WDC may approve the KYC (or change the name or photo) while this phone is signed in, so the account
  // details kept on the phone are checked again when the app opens, comes back to the front, and every minute.
  useEffect(() => {
    if (!session || session.kind !== 'user') return undefined;
    let alive = true;
    const check = () => get('/api/auth/me').then((d) => {
      if (!alive) return;
      setSession((cur) => {
        if (!cur || !cur.user || cur.kind !== 'user') return cur;
        const fresh = { kyc_status: d.kyc_status, is_verified: d.is_verified, full_name: d.full_name, profile_photo_url: d.profile_photo_url };
        if (Object.keys(fresh).every((k) => (cur.user[k] ?? null) === (fresh[k] ?? null))) return cur;
        const next = { ...cur, user: { ...cur.user, ...fresh } };
        saveSession(next);
        return next;
      });
    }).catch(() => {});
    check();
    const timer = setInterval(check, 60000);
    const sub = AppState.addEventListener('change', (st) => { if (st === 'active') check(); });
    return () => { alive = false; clearInterval(timer); sub.remove(); };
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
    dark,
    setDark: (on) => { setDarkState(!!on); AsyncStorage.setItem('kwdc_dark', on ? '1' : '0').catch(() => {}); },
    setHomeTab,
    signOut,
    push,
    pop,
    tabRequest,
    openTab: (key) => setTabRequest({ key, at: Date.now() }),
  }), [session, lang, dark, signOut, push, pop, tabRequest]);

  if (booting) {
    return (
      <View style={[styles.center, { backgroundColor: '#fff' }]}>
        <Image source={require('./assets/logo-mark.png')} style={{ width: 84, height: 84 }} />
      </View>
    );
  }

  const onMenu = homeTab === 'more' || homeTab === 'me';
  let body;
  if (!session) {
    const Login = SCREENS[IS_OPS ? 'OpsLogin' : 'ClientLogin'];
    body = <Login />;
  } else {
    const Home = homeFor(session);
    const user = session.user || {};
    const menuTab = Home && Home.menuTab;
    body = (
      <View style={{ flex: 1 }}>
        <Layer on={!stack.length}>
        {onMenu ? null : <View style={styles.header}>
          <Pressable onPress={() => (menuTab ? ctx.openTab(menuTab) : push('Profile'))} hitSlop={8} accessibilityRole="button" accessibilityLabel="Profile">
            <Avatar url={user.profile_photo_url} name={user.full_name} size={50} />
          </Pressable>
          <View style={{ flex: 1 }}>
            <Text style={styles.headerName} numberOfLines={1}>{`${lang === 'ne' ? 'नमस्ते' : 'Namaste'} ${String(user.full_name || '').split(' ')[0]} 👋`}</Text>
            <Text style={styles.headerRole} numberOfLines={1}>{tr(roleLabel(session, lang))}</Text>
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
              <Icon name="bell" size={23} />
              {unread > 0 ? <View style={styles.bellBadge}><Text style={styles.bellText}>{unread > 99 ? '99+' : unread}</Text></View> : null}
            </Pressable>
          ) : null}
        </View>}
        {Home ? <Home /> : <Unsupported />}
        </Layer>
        {stack.map((p, i) => {
          const Comp = SCREENS[p.name];
          return (
            <Layer key={p.id} on={i === stack.length - 1}>
              {Comp && Comp.ownHeader ? null : <PageTop title={p.props.title || ''} onBack={pop} />}
              {Comp ? <Comp {...p.props} /> : <Muted>Screen not found.</Muted>}
            </Layer>
          );
        })}
      </View>
    );
  }

  const top = stack[stack.length - 1];
  const navyTop = !session || (top ? !!(SCREENS[top.name] && SCREENS[top.name].ownHeader) : onMenu);
  return (
    <AppContext.Provider value={ctx}>
      <SafeAreaView style={{ flex: 1, backgroundColor: navyTop ? C.navy : C.bg }} edges={['top']}>
        <StatusBar style={navyTop || dark ? 'light' : 'dark'} />
        {appUpdate.ready ? (
          <Pressable onPress={appUpdate.restart} style={styles.updateBar} accessibilityRole="button">
            <Text style={styles.updateText}>{lang === 'ne' ? 'नयाँ संस्करण तयार छ' : 'New version ready'}</Text>
            <Text style={styles.updateBtn}>{lang === 'ne' ? 'रिस्टार्ट गर्नुहोस्' : 'Restart'}</Text>
          </Pressable>
        ) : null}
        <SafeAreaView style={{ flex: 1, backgroundColor: session ? C.card : '#fdecc8' }} edges={['bottom']}>
          <KeyboardRoom style={{ backgroundColor: C.bg }}>{body}</KeyboardRoom>
        </SafeAreaView>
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
  updateBtn: { color: '#fff', backgroundColor: '#0f172a', fontWeight: '800', fontSize: 13, paddingHorizontal: 12, paddingVertical: 6, borderRadius: 16, overflow: 'hidden' },
  center: { flex: 1, alignItems: 'center', justifyContent: 'center' },
  header: { flexDirection: 'row', alignItems: 'center', gap: 12, backgroundColor: C.bg, paddingHorizontal: 18, paddingTop: 14, paddingBottom: 12 },
  headerName: { color: C.text, fontSize: 20, fontWeight: '500' },
  headerRole: { color: C.muted, fontSize: 14.5, marginTop: 1 },
  bell: { width: 46, height: 46, borderRadius: 23, borderWidth: 1, borderColor: C.border, backgroundColor: C.card, alignItems: 'center', justifyContent: 'center' },
  langBtn: { borderWidth: 1, borderColor: C.border, backgroundColor: C.card, borderRadius: 23, paddingHorizontal: 14, height: 46, justifyContent: 'center' },
  langText: { color: C.text, fontSize: 14, fontWeight: '500' },
  bellBadge: { position: 'absolute', top: -3, right: -3, minWidth: 18, height: 18, borderRadius: 9, backgroundColor: '#ef4444', alignItems: 'center', justifyContent: 'center', paddingHorizontal: 4 },
  bellText: { color: '#fff', fontSize: 10, fontWeight: '900' },
}));
