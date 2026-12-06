// Starts Expo for one of the two apps, on Windows, macOS or Linux.
//   npm run client   -> App 1 (KTM-WDC: Client & Partner)
//   npm run ops      -> App 2 (KTM-WDC Field Ops & Driver)
const { spawn } = require('child_process');

const variant = process.argv[2] === 'ops' ? 'ops' : 'client';
const extra = process.argv.slice(3);
const env = { ...process.env, EXPO_PUBLIC_APP_VARIANT: variant };
console.log(`Starting the ${variant === 'ops' ? 'KTM-WDC Ops (App 2)' : 'KTM-WDC Client & Partner (App 1)'} app...`);
const child = spawn('npx', ['expo', 'start', '--clear', ...extra], { env, stdio: 'inherit', shell: true });
child.on('exit', (code) => process.exit(code || 0));
