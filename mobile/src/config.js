// Set at build/start time (see app.config.js, eas.json and scripts/start.js).
export const APP_VARIANT = process.env.EXPO_PUBLIC_APP_VARIANT === 'ops' ? 'ops' : 'client';
export const IS_OPS = APP_VARIANT === 'ops';
export const DEFAULT_API_URL = (process.env.EXPO_PUBLIC_API_URL || 'https://ktmwdc.vercel.app').replace(/\/+$/, '');
export const APP_TITLE = IS_OPS ? 'KTM-WDC Ops' : 'KTM-WDC';
export const APP_SUBTITLE = IS_OPS ? 'Field Ops & Driver' : 'Client & Partner';
