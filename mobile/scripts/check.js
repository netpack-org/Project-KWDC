// Builds the JavaScript of both apps for Android without a phone, to catch mistakes early.
//   npm run check
const { spawnSync } = require('child_process');
const path = require('path');

let failed = false;
for (const variant of ['client', 'ops']) {
  const out = path.join(__dirname, '..', '.expo-check', variant);
  console.log(`\n=== Checking ${variant} app ===`);
  const r = spawnSync('npx', ['expo', 'export', '--platform', 'android', '--output-dir', out, '--clear'], {
    env: { ...process.env, EXPO_PUBLIC_APP_VARIANT: variant, CI: '1' },
    stdio: 'inherit',
    shell: true,
  });
  if (r.status !== 0) { failed = true; console.log(`*** ${variant} app FAILED ***`); }
}
console.log(failed ? '\nSome checks failed.' : '\nBoth apps compiled OK.');
process.exit(failed ? 1 : 0);
