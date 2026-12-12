// Over-the-air updates (EAS Update).
// When the app opens, and each time it comes back to the front (at most every 30 minutes), it asks Expo
// for a newer version of the screens. If one is found it downloads quietly and the app shows a
// "New version ready - Restart" bar. Nothing happens in Expo Go / development, or before the
// project is linked on expo.dev.
import { useCallback, useEffect, useRef, useState } from 'react';
import { AppState } from 'react-native';
import * as Updates from 'expo-updates';

const MIN_GAP_MS = 30 * 60 * 1000;

export function useAppUpdate() {
  const [ready, setReady] = useState(false);
  const busy = useRef(false);
  const lastCheck = useRef(0);

  const check = useCallback(async (force) => {
    if (!Updates.isEnabled || __DEV__ || busy.current || ready) return;
    if (!force && Date.now() - lastCheck.current < MIN_GAP_MS) return;
    busy.current = true;
    lastCheck.current = Date.now();
    try {
      const res = await Updates.checkForUpdateAsync();
      if (res.isAvailable) {
        const got = await Updates.fetchUpdateAsync();
        if (got.isNew) setReady(true);
      }
    } catch (e) {
      // No internet or Expo not reachable: try again next time.
    } finally {
      busy.current = false;
    }
  }, [ready]);

  useEffect(() => {
    check(true);
    const sub = AppState.addEventListener('change', (st) => { if (st === 'active') check(false); });
    return () => sub.remove();
  }, [check]);

  const restart = useCallback(async () => {
    try { await Updates.reloadAsync(); } catch (e) { setReady(false); }
  }, []);

  return { ready, restart };
}
