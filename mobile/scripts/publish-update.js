// Sends a new version of the app's screens to phones that already have the APK (no reinstall).
//   npm run update:client   -> App 1 (KTM-WDC: Client & Partner)
//   npm run update:ops      -> App 2 (KTM-WDC Field Ops & Driver)
//   npm run update:both     -> both apps
// Optional: add a note, e.g.  npm run update:client -- "New stock screens"
// Phones download it the next time the app opens and show "New version ready - Restart".
const { spawnSync } = require('child_process');

const variant = process.argv[2] === 'ops' ? 'ops' : 'client';
const channel = process.argv.includes('--production') ? 'production' : 'preview';
const note = process.argv.slice(3).filter((a) => a !== '--production').join(' ') || `Update ${new Date().toISOString().slice(0, 16).replace('T', ' ')}`;
const env = { ...process.env, EXPO_PUBLIC_APP_VARIANT: variant, EXPO_PUBLIC_API_URL: process.env.EXPO_PUBLIC_API_URL || 'https://ktmwdc.vercel.app' };

console.log(`Sending an update to the ${variant === 'ops' ? 'KTM-WDC Ops (App 2)' : 'KTM-WDC Client & Partner (App 1)'} app, channel "${channel}"...`);
const r = spawnSync('npx', ['eas-cli@latest', 'update', '--channel', channel, '--environment', channel, '--platform', 'android', '--message', JSON.stringify(note), '--non-interactive'],
  { env, stdio: 'inherit', shell: true });
process.exit(r.status || 0);
