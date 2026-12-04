import crypto from 'node:crypto';

const appEnv = (process.env.APP_ENV || 'development').trim().toLowerCase();
const runtimeSecretKey = (process.env.SECRET_KEY || '').trim() || crypto.randomBytes(32).toString('hex');
const allowDemoShortcuts =
  process.env.ALLOW_DEMO_SHORTCUTS !== undefined
    ? process.env.ALLOW_DEMO_SHORTCUTS.trim().toLowerCase() === 'true'
    : appEnv !== 'production';

const allowedOrigins = (process.env.ALLOWED_ORIGINS || '')
  .split(',')
  .map((o) => o.trim())
  .filter(Boolean);

export const config = {
  PORT: Number(process.env.PORT || 3000),
  HOST: '0.0.0.0',
  APP_NAME: process.env.APP_NAME || 'Kathmandu Warehousing & Distribution Center (KTM-WDC)',
  APP_ENV: appEnv,
  SECRET_KEY: runtimeSecretKey,
  ACCESS_TOKEN_EXPIRE_MINUTES: Number(process.env.ACCESS_TOKEN_EXPIRE_MINUTES || 1440),
  ALLOW_DEMO_SHORTCUTS: allowDemoShortcuts,
  ALLOWED_ORIGINS: allowedOrigins,
  VAT_RATE: Number(process.env.VAT_RATE || 0.13),
  MIN_ADMIN_MARGIN: Number(process.env.MIN_ADMIN_MARGIN || 0.10),
  MAX_ADMIN_MARGIN: Number(process.env.MAX_ADMIN_MARGIN || 0.15),
  SPACE_BLOCK_PERCENT: Number(process.env.SPACE_BLOCK_PERCENT || 0.10),
  KWDC_IDLE_HOLDING_LIABILITY: Number(process.env.KWDC_IDLE_HOLDING_LIABILITY || 0.0),
  BREVO_API_KEY: process.env.BREVO_API_KEY || '',
  BREVO_SENDER_EMAIL: process.env.BREVO_SENDER_EMAIL || 'noreply@kwdc.com.np',
  BREVO_SENDER_NAME: process.env.BREVO_SENDER_NAME || 'KTM-WDC',
  GOOGLE_MAPS_API_KEY: (
    process.env.GOOGLE_MAPS_API_KEY ||
    process.env.VITE_GOOGLE_MAPS_API_KEY ||
    ''
  ).trim(),
};
