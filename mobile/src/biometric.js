import { Alert } from 'react-native';
import AsyncStorage from '@react-native-async-storage/async-storage';
import { requireOptionalNativeModule } from 'expo';
import { APP_VARIANT } from './config';

// Sign in with fingerprint or face. The sign-in details are kept encrypted in the phone's own secure storage
// (Android Keystore / iOS Keychain) and are read only after the phone has recognised its owner. They leave the phone
// only as a normal sign-in. Apps installed before this was added lack these phone parts: there it stays switched off.
const ready = !!(requireOptionalNativeModule('ExpoSecureStore') && requireOptionalNativeModule('ExpoLocalAuthentication'));
const Store = ready ? require('expo-secure-store') : null;
const Auth = ready ? require('expo-local-authentication') : null;

const KEY = `kwdc_${APP_VARIANT}_biometric`;
const INFO = `${KEY}_info`; // {id, name}: whose sign-in is saved (not secret)
const DECLINED = `${KEY}_no`; // the account that answered "No"

/** {finger, face}: what this phone can use now, or null (no such hardware, nothing set up, or an older app). */
export async function biometricKinds() {
  if (!ready) return null;
  try {
    if (!(await Auth.isEnrolledAsync())) return null;
    const kinds = await Auth.supportedAuthenticationTypesAsync();
    const face = kinds.includes(Auth.AuthenticationType.FACIAL_RECOGNITION) || kinds.includes(Auth.AuthenticationType.IRIS);
    return { face, finger: kinds.includes(Auth.AuthenticationType.FINGERPRINT) || !face };
  } catch (e) { return null; }
}

/** The phone's own fingerprint / face window. 'weak' also accepts the face unlock of ordinary Android phones. */
async function recognise() {
  const r = await Auth.authenticateAsync({
    promptMessage: 'KTM-WDC', cancelLabel: 'Cancel', disableDeviceFallback: true, biometricsSecurityLevel: 'weak',
  });
  if (r.success) return true;
  if (r.error === 'lockout') throw new Error('Too many tries. Please sign in by typing.');
  return false;
}

/** {id, name, finger, face} of the saved sign-in, or null. */
export async function savedBiometric() {
  const kinds = await biometricKinds();
  if (!kinds) return null;
  try {
    const info = JSON.parse(await AsyncStorage.getItem(INFO));
    return info ? { ...info, ...kinds } : null;
  } catch (e) { return null; }
}

export async function forgetBiometric() {
  await AsyncStorage.multiRemove([INFO, DECLINED]);
  if (Store) await Store.deleteItemAsync(KEY).catch(() => {});
}

/** After a normal sign-in: asks once per account. login = the details to use next time. */
export async function offerBiometric(id, name, login) {
  if (!(await biometricKinds())) return;
  const saved = await savedBiometric();
  if ((saved && saved.id === id) || (await AsyncStorage.getItem(DECLINED)) === id) return;
  const yes = await new Promise((resolve) => {
    Alert.alert('Use fingerprint or face next time?', saved
      ? 'This phone will then open this account, instead of the one saved before.'
      : 'Sign in faster, without typing. Only turn this on if this is your own phone.', [
      { text: 'No', style: 'cancel', onPress: () => resolve(false) },
      { text: 'Yes', onPress: () => resolve(true) },
    ], { cancelable: false });
  });
  if (!yes) { await AsyncStorage.setItem(DECLINED, id); return; }
  try {
    if (!(await recognise())) return;
    await Store.setItemAsync(KEY, JSON.stringify(login), { keychainAccessible: Store.WHEN_UNLOCKED_THIS_DEVICE_ONLY });
    await AsyncStorage.setItem(INFO, JSON.stringify({ id, name }));
  } catch (e) { /* nothing is saved; asked again at the next typed sign-in */ }
}

/** Shows the fingerprint / face window. Returns the saved sign-in details, or null when the person cancelled. */
export async function readBiometric() {
  if (!(await recognise())) return null;
  const raw = await Store.getItemAsync(KEY).catch(() => null);
  if (!raw) {
    await forgetBiometric();
    throw new Error('Please sign in once by typing. Then you can turn fingerprint or face on again.');
  }
  return JSON.parse(raw);
}
