// The app's own letters (DM Sans). Every screen takes Text and TextInput from here, not from react-native.
// Nepali words keep the phone's own Nepali letters, because DM Sans has none.
import React, { createContext, useContext } from 'react';
import { StyleSheet, Text as RNText, TextInput as RNTextInput } from 'react-native';

const REGULAR = 'DMSans-Regular';
const MEDIUM = 'DMSans-Medium';
const SEMI = 'DMSans-SemiBold';
let ready = false;

/** Loads the letters once at start. If a phone cannot, the app simply uses the phone's letters. */
export async function loadFonts() {
  try {
    const Font = require('expo-font');
    await Promise.race([
      Font.loadAsync({
        [REGULAR]: require('../../assets/fonts/DMSans_400Regular.ttf'),
        [MEDIUM]: require('../../assets/fonts/DMSans_500Medium.ttf'),
        [SEMI]: require('../../assets/fonts/DMSans_600SemiBold.ttf'),
      }).then(() => { ready = true; }),
      new Promise((resolve) => { setTimeout(resolve, 4000); }),
    ]);
  } catch (e) { /* the phone's own letters are used */ }
}

const NEPALI = /[\u0900-\u097F]/;
function hasNepali(x) {
  if (typeof x === 'string') return NEPALI.test(x);
  if (Array.isArray(x)) return x.some(hasNepali);
  return false;
}

/** Turns a weight into one of our three letters. Heavy weights are drawn calmer (semi-bold at most). */
function letters(weight, nepali) {
  const w = weight === 'bold' ? 700 : Number(weight) || 400;
  if (!ready || nepali) return { fontWeight: w >= 700 ? '700' : w >= 500 ? '600' : '400' };
  return { fontFamily: w >= 700 ? SEMI : w >= 500 ? MEDIUM : REGULAR, fontWeight: 'normal' };
}

const Inside = createContext(false); // a Text inside a Text keeps the outer letters unless it sets its own weight

export function Text({ style, children, ...props }) {
  const inside = useContext(Inside);
  const flat = StyleSheet.flatten(style) || {};
  const own = inside && flat.fontWeight === undefined && !hasNepali(children) ? null : letters(flat.fontWeight, hasNepali(children));
  return (
    <Inside.Provider value>
      <RNText {...props} style={[style, own]}>{children}</RNText>
    </Inside.Provider>
  );
}

export function TextInput({ style, ...props }) {
  const flat = StyleSheet.flatten(style) || {};
  return <RNTextInput {...props} style={[style, letters(flat.fontWeight, hasNepali(props.value) || (!props.value && hasNepali(props.placeholder)))]} />;
}
