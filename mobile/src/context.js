import { createContext, useContext } from 'react';
import { translate } from './i18n';

// session, lang, setLang, signOut, updateUser, push(screenName, props), pop()
export const AppContext = createContext(null);

export function useApp() {
  return useContext(AppContext);
}

export function useT() {
  const ctx = useContext(AppContext);
  const lang = ctx ? ctx.lang : 'en';
  return (key) => translate(lang, key);
}
