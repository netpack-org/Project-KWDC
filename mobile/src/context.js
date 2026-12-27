import { createContext, useContext } from 'react';
import { translate } from './i18n';

// session, lang, setLang, signOut, updateUser, push(screenName, props), pop()
export const AppContext = createContext(null);

export function useApp() {
  return useContext(AppContext);
}

/** false while another page lies on top of this one. */
export const ShowingContext = createContext(true);
export function useShowing() { return useContext(ShowingContext); }

export function useT() {
  const ctx = useContext(AppContext);
  const lang = ctx ? ctx.lang : 'en';
  return (key) => translate(lang, key);
}
