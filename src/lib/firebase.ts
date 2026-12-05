import { initializeApp, getApps } from 'firebase/app';
import { getAuth, GoogleAuthProvider, signInWithPopup, signOut } from 'firebase/auth';
import firebaseConfig from '../../firebase-applet-config.json' with { type: 'json' };

const app = getApps().length ? getApps()[0]! : initializeApp(firebaseConfig);
const auth = getAuth(app);
const provider = new GoogleAuthProvider();
provider.setCustomParameters({ prompt: 'select_account' });

async function signInWithGoogle(): Promise<{ idToken: string }> {
  const result = await signInWithPopup(auth, provider);
  const idToken = await result.user.getIdToken();
  return { idToken };
}

async function signOutGoogle(): Promise<void> {
  await signOut(auth);
}

declare global {
  interface Window {
    KwdcFirebaseAuth?: {
      signInWithGoogle: () => Promise<{ idToken: string }>;
      signOutGoogle: () => Promise<void>;
    };
  }
}

if (typeof window !== 'undefined') {
  window.KwdcFirebaseAuth = {
    signInWithGoogle,
    signOutGoogle,
  };
}

export { auth, signInWithGoogle, signOutGoogle };
