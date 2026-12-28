// Phone notifications.
// 1. Push: the server sends a message for every app notification and every freight step
//    (works in the installed app once the Firebase key is set up in EAS; Expo Go cannot get push on Android).
// 2. Trip progress in the notification bar: while the app is open it keeps one notification per live trip
//    updated, e.g. "▓▓▓▓░ On the road", so the client can follow it from the notification bar.
import { Platform } from 'react-native';
import * as Notifications from 'expo-notifications';
import Constants from 'expo-constants';
import { post } from './api/client';

let ready = false;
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

/** Ask for permission and tell the server this phone's push address. Silent if anything is missing. */
export async function registerPush(session) {
  if (!session || session.kind === 'operator' || session.kind === 'guard') return;
  await initNotifications();
  if (!(await allowed())) return;
  try {
    const extra = (Constants.expoConfig && Constants.expoConfig.extra) || {};
    const projectId = (extra.eas && extra.eas.projectId) || (Constants.easConfig && Constants.easConfig.projectId);
    if (!projectId) return; // not set up on expo.dev yet: local notifications still work
    const { data: token } = await Notifications.getExpoPushTokenAsync({ projectId });
    const path = session.kind === 'driver' ? '/api/app/driver/push-token' : '/api/app/push-token';
    await post(path, { token, app: extra.appVariant || null, platform: Platform.OS });
  } catch (e) { /* Expo Go on Android, or no internet: skip */ }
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
