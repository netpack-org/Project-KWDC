// One codebase, two apps. Which one is built is chosen by EXPO_PUBLIC_APP_VARIANT:
//   client (default) -> "KTM-WDC: Client & Partner"   np.com.ktmwdc.app
//   ops              -> "KTM-WDC Field Ops & Driver"  np.com.ktmwdc.ops
// The Play Store listing name is typed in the Play Console; "name" below is the label under the icon.
const VARIANT = process.env.EXPO_PUBLIC_APP_VARIANT === 'ops' ? 'ops' : 'client';
const API_URL = process.env.EXPO_PUBLIC_API_URL || 'https://ktmwdc.vercel.app';

const VARIANTS = {
  client: {
    name: 'KTM-WDC',
    slug: 'ktm-wdc',
    scheme: 'ktmwdc',
    id: 'np.com.ktmwdc.app',
    background: '#ffffff',
    statusBar: 'dark',
  },
  ops: {
    name: 'KTM-WDC Ops',
    slug: 'ktm-wdc-ops',
    scheme: 'ktmwdcops',
    id: 'np.com.ktmwdc.ops',
    background: '#0f172a',
    statusBar: 'light',
  },
};

const v = VARIANTS[VARIANT];

// Each app is its own project on expo.dev. After "eas init" prints a project ID, paste it into eas-projects.json.
let easIds = {};
try { easIds = require('./eas-projects.json'); } catch (e) { easIds = {}; }
const extraEas = easIds[VARIANT] ? { eas: { projectId: easIds[VARIANT] } } : {};

// Over-the-air updates (EAS Update): screen and button changes reach installed apps without a new APK.
// "runtimeVersion" follows "version": raise version (1.0.0 -> 1.1.0) only when a NEW APK is needed
// (new permission, new native module, new icon/name); an old APK never gets code it cannot run.
const updates = easIds[VARIANT]
  ? { url: `https://u.expo.dev/${easIds[VARIANT]}`, checkAutomatically: 'ON_LOAD', fallbackToCacheTimeout: 0 }
  : { enabled: false };

const plugins = [
  ['expo-image-picker', {
    photosPermission: 'KTM-WDC uses your photos to upload KYC documents, your profile photo and listing / delivery photos.',
    cameraPermission: 'KTM-WDC uses the camera to take KYC, delivery and machinery photos and to scan gate-pass QR codes.',
  }],
  ['expo-camera', {
    cameraPermission: 'KTM-WDC uses the camera to scan gate-pass QR codes and take photos.',
  }],
  'expo-secure-store',
  ['expo-local-authentication', { faceIDPermission: 'KTM-WDC uses Face ID so you can sign in without typing.' }],
  'expo-status-bar',
  'expo-updates',
  // sos_alarm.wav is the sound of the "sos" channel in src/notify.js. The icon is white on see-through, as Android wants.
  ['expo-notifications', { color: '#f59e0b', icon: './assets/notification-icon.png', sounds: ['./assets/sos_alarm.wav'] }],
];
if (VARIANT === 'ops') {
  plugins.push(['expo-location', {
    locationWhenInUsePermission: 'KTM-WDC Ops shares your location with the client only while a trip is active.',
  }]);
}

module.exports = {
  expo: {
    name: v.name,
    slug: v.slug,
    scheme: v.scheme,
    version: '1.1.0', // 1.1.0 (2026-12-31): Firebase for phone notifications, needs a new APK
    orientation: 'portrait',
    userInterfaceStyle: 'automatic',
    icon: `./assets/${VARIANT}/icon.png`,
    splash: {
      image: `./assets/${VARIANT}/splash.png`,
      resizeMode: 'contain',
      backgroundColor: v.background,
    },
    plugins,
    updates,
    runtimeVersion: { policy: 'appVersion' },
    android: {
      package: v.id,
      versionCode: 2,
      googleServicesFile: './google-services.json', // one Firebase project (ktm-wdc) for both apps; not a secret
      adaptiveIcon: {
        foregroundImage: `./assets/${VARIANT}/adaptive-icon.png`,
        backgroundColor: v.background,
      },
      permissions: VARIANT === 'ops'
        ? ['CAMERA', 'ACCESS_COARSE_LOCATION', 'ACCESS_FINE_LOCATION', 'VIBRATE', 'POST_NOTIFICATIONS']
        : ['CAMERA', 'VIBRATE', 'POST_NOTIFICATIONS'],
      blockedPermissions: ['android.permission.ACCESS_BACKGROUND_LOCATION', 'android.permission.RECORD_AUDIO'],
    },
    ios: {
      bundleIdentifier: v.id,
      supportsTablet: false,
    },
    extra: {
      appVariant: VARIANT,
      apiUrl: API_URL,
      ...extraEas,
    },
  },
};
