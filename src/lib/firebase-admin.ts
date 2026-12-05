import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { getApps, initializeApp, cert, type App } from 'firebase-admin/app';
import { getAuth, type Auth } from 'firebase-admin/auth';

const __filename = fileURLToPath(import.meta.url);
const __dirname = path.dirname(__filename);

function loadFirebaseProjectId(): string | undefined {
  if (process.env.FIREBASE_PROJECT_ID) {
    return process.env.FIREBASE_PROJECT_ID.trim();
  }
  const candidates = [
    path.resolve(__dirname, '..', '..', 'firebase-applet-config.json'),
    path.resolve(__dirname, '..', '..', '..', 'firebase-applet-config.json'),
    path.resolve(process.cwd(), 'firebase-applet-config.json'),
  ];
  for (const candidate of candidates) {
    if (fs.existsSync(candidate)) {
      try {
        const parsed = JSON.parse(fs.readFileSync(candidate, 'utf-8')) as { projectId?: string };
        if (parsed.projectId) return parsed.projectId;
      } catch {
        // ignore malformed config
      }
    }
  }
  return undefined;
}

function getFirebaseAdminApp(): App {
  if (getApps().length > 0) {
    return getApps()[0]!;
  }
  const saJson = (process.env.FIREBASE_SERVICE_ACCOUNT_KEY || '').trim();
  if (saJson) {
    try {
      return initializeApp({ credential: cert(JSON.parse(saJson)) });
    } catch (err) {
      console.error('FIREBASE_SERVICE_ACCOUNT_KEY is invalid, falling back to projectId-only init:', err);
    }
  }
  const projectId = loadFirebaseProjectId();
  return initializeApp(projectId ? { projectId } : {});
}

let cachedAuth: Auth | null = null;

/** Lazily initialised so a Firebase misconfiguration can never crash the serverless cold start. */
export function getAdminAuth(): Auth {
  if (!cachedAuth) {
    cachedAuth = getAuth(getFirebaseAdminApp());
  }
  return cachedAuth;
}

export const adminAuth = {
  verifyIdToken: (token: string, checkRevoked?: boolean) => getAdminAuth().verifyIdToken(token, checkRevoked),
};
