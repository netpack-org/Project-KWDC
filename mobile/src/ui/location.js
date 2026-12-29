import { Alert } from 'react-native';
import * as Location from 'expo-location';

/** For an SOS: only a position the phone can give at once. Never asks a question, never waits more than 3 seconds. */
export async function getHereFast() {
  const quick = async () => {
    const perm = await Location.getForegroundPermissionsAsync();
    if (!perm.granted) return null;
    const last = await Location.getLastKnownPositionAsync({ maxAge: 10 * 60 * 1000 }).catch(() => null);
    const fix = last || await Location.getCurrentPositionAsync({ accuracy: Location.Accuracy.Balanced });
    return fix ? { lat: fix.coords.latitude, lng: fix.coords.longitude } : null;
  };
  return Promise.race([quick().catch(() => null), new Promise((resolve) => setTimeout(() => resolve(null), 3000))]);
}

/** One GPS reading { lat, lng, accuracy } or null (no permission / no fix within 15 s). */
export async function getHere({ ask = true } = {}) {
  try {
    const perm = await Location.requestForegroundPermissionsAsync();
    if (!perm.granted) {
      if (ask) Alert.alert('Location needed', 'Please allow location for KTM-WDC Ops in your phone settings.');
      return null;
    }
    const fix = await Promise.race([
      Location.getCurrentPositionAsync({ accuracy: Location.Accuracy.Balanced }),
      new Promise((resolve) => setTimeout(() => resolve(null), 15000)),
    ]);
    if (!fix) {
      const last = await Location.getLastKnownPositionAsync();
      if (!last) return null;
      return { lat: last.coords.latitude, lng: last.coords.longitude, accuracy: last.coords.accuracy };
    }
    return { lat: fix.coords.latitude, lng: fix.coords.longitude, accuracy: fix.coords.accuracy };
  } catch {
    return null;
  }
}
