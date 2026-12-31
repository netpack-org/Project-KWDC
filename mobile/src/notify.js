// Phone notifications.
// 1. Push: the server sends a message for every app notification and every freight step
//    (needs the installed app with google-services.json; Expo Go cannot get push on Android).
//    An SOS comes on its own channel: alarm sound at alarm volume, also when the ringer is off.
// 2. Trip progress in the notification bar: while the app is open it keeps one notification per live trip
//    updated, e.g. "▓▓▓▓░ On the road", so the client can follow it from the notification bar.
import { Platform } from 'react-native';
import * as Notifications from 'expo-notifications';
import Constants from 'expo-constants';
import AsyncStorage from '@react-native-async-storage/async-storage';
import { api, post } from './api/client';
import { APP_VARIANT } from './config';

let ready = false;
let myToken = null; // this phone's push address, once the server has it
let line = Promise.resolve(); // sign-in and sign-out wait for each other, so a slow sign-out never undoes the next sign-in
const inLine = (job) => { const p = line.then(job); line = p.catch(() => {}); return p; };
const TOKEN_KEY = `kwdc_${APP_VARIANT}_push_token`;
const shownStep = {}; // "freight-12" -> last step shown

export async function initNotifications() {
  if (ready) return;
  ready = true;
  try {
    Notifications.setNotificationHandler({
      handleNotification: async (n) => {
        const trip = n && n.request && n.request.content && n.request.content.data && n.request.content.data.trip;
        // A booking is announced by the open app itself (showNewJob); its push must not ring a second time.
        const twice = n && n.request && n.request.content && (n.request.content.data || {}).kind === 'job' && n.request.trigger && n.request.trigger.type === 'push';
        if (twice) return { shouldShowBanner: false, shouldShowList: false, shouldPlaySound: false, shouldSetBadge: false };
        return { shouldShowBanner: !trip, shouldShowList: true, shouldPlaySound: !trip, shouldSetBadge: false };
      },
    });
    if (Platform.OS === 'android') {
      await Notifications.setNotificationChannelAsync('default', {
        name: 'Alerts', importance: Notifications.AndroidImportance.HIGH, vibrationPattern: [0, 200], lightColor: '#f59e0b',
      });
      await Notifications.setNotificationChannelAsync('sos', {
        name: 'SOS emergency', importance: Notifications.AndroidImportance.MAX, sound: 'sos_alarm.wav',
        audioAttributes: { usage: Notifications.AndroidAudioUsage.ALARM, contentType: Notifications.AndroidAudioContentType.SONIFICATION },
        vibrationPattern: [0, 800, 300, 800, 300, 800, 300, 800], lightColor: '#dc2626', bypassDnd: true,
        lockscreenVisibility: Notifications.AndroidNotificationVisibility.PUBLIC,
      });
      await Notifications.setNotificationChannelAsync('trips', {
        name: 'Live trips', importance: Notifications.AndroidImportance.DEFAULT, sound: null, vibrationPattern: [0, 60],
      });
    }
  } catch (e) { /* notifications not available on this phone */ }
}

async function allowed() {
  try {
    const cur = await Notifications.getPermissionsAsync();
    if (cur.granted) return true;
    if (!cur.canAskAgain) return false;
    return (await Notifications.requestPermissionsAsync()).granted;
  } catch (e) { return false; }
}

const PATHS = { driver: '/api/app/driver/push-token', guard: '/api/app/guard/push-token', operator: '/api/app/operator/push-token' };

/** Ask for permission and tell the server this phone's push address. Returns 'on', 'blocked' (not allowed) or 'off'. */
export const registerPush = (session) => inLine(() => register(session));

async function register(session) {
  if (!session) return 'off';
  await initNotifications();
  if (!(await allowed())) return 'blocked';
  try {
    const extra = (Constants.expoConfig && Constants.expoConfig.extra) || {};
    const projectId = (extra.eas && extra.eas.projectId) || (Constants.easConfig && Constants.easConfig.projectId);
    if (!projectId) return 'off'; // not set up on expo.dev yet: local notifications still work
    const { data: token } = await Notifications.getExpoPushTokenAsync({ projectId });
    await post(PATHS[session.kind] || '/api/app/push-token', { token, app: extra.appVariant || null, platform: Platform.OS });
    myToken = token;
    await AsyncStorage.setItem(TOKEN_KEY, token);
    return 'on';
  } catch (e) { return 'off'; /* Expo Go on Android, or no internet: tried again when the app opens */ }
}

/** Signing out: this phone gets no more messages meant for the person who leaves, and old ones leave the bar.
 *  Without internet it is tried again the next time the app opens signed out. */
export const forgetPush = () => inLine(forget);

async function forget() {
  Notifications.dismissAllNotificationsAsync().catch(() => {});
  Object.keys(shownStep).forEach((k) => delete shownStep[k]);
  try {
    const token = myToken || (await AsyncStorage.getItem(TOKEN_KEY));
    if (!token) return;
    await api('/api/app/push-token/forget', { method: 'POST', body: { token }, auth: false, timeoutMs: 8000 });
    myToken = null;
    await AsyncStorage.removeItem(TOKEN_KEY);
  } catch (e) { /* tried again later */ }
}

const bar = (step, total) => '▓'.repeat(Math.max(0, Math.min(step, total))) + '░'.repeat(Math.max(0, total - Math.min(step, total)));

/** Keep one notification per live move up to date in the phone's notification bar. */
export async function showTripProgress(m) {
  if (!m) return;
  const key = `${m.kind}-${m.id}`;
  const step = Math.min(m.step, m.steps_total);
  if (shownStep[key] === step) return;
  const first = shownStep[key] === undefined;
  shownStep[key] = step;
  if (first && m.done) return; // do not announce old finished trips when the app opens
  if (!(await allowed())) return;
  try {
    await Notifications.scheduleNotificationAsync({
      identifier: `trip-${key}`,
      content: {
        title: `${m.ref} · ${m.headline}`,
        body: `${bar(step, m.steps_total)}  ${[m.title, m.vehicle_plate].filter(Boolean).join(' · ')}`,
        data: { kind: m.kind, id: m.id, ref: m.ref, trip: true },
        sticky: !m.done,
        autoDismiss: !!m.done,
      },
      trigger: Platform.OS === 'android' ? { channelId: 'trips' } : null,
    });
  } catch (e) { /* ignore */ }
}

/** A client picked this driver's vehicle: ring once per booking while the app is open. */
export async function showNewJob(j, text) {
  await initNotifications();
  if (!(await allowed())) return;
  try {
    await Notifications.scheduleNotificationAsync({
      identifier: `job-${j.id}`,
      content: { title: text, body: `${j.order_number} · ${j.pickup_address}`, data: { kind: 'job', id: j.id } },
      trigger: Platform.OS === 'android' ? { channelId: 'default' } : null,
    });
  } catch (e) { /* ignore */ }
}

/** Calls handler(data) when the user taps a notification (also the one that opened the app). */
export function onNotificationTap(handler) {
  let sub = null;
  try {
    sub = Notifications.addNotificationResponseReceivedListener((r) => handler((r.notification.request.content || {}).data || {}));
    Notifications.getLastNotificationResponseAsync().then((r) => {
      if (r) handler((r.notification.request.content || {}).data || {});
    }).catch(() => {});
  } catch (e) { /* ignore */ }
  return () => { if (sub) sub.remove(); };
}
