// Keeps the box being typed in above the phone's keyboard, in both apps.
// New Android phones no longer shrink the page when the keyboard opens, so the app makes the room itself.
//   <KeyboardRoom>  once around the whole app (App.js) and once inside every pop-up window that has a form
//   <KeyScroll>     a ScrollView that also brings the box being typed in into view
//   useKeyboardOpen true while the keyboard is up
// The room is measured (how much of this box the keyboard really covers), so a phone that does shrink the page
// by itself gets no second gap.
import React, { useCallback, useEffect, useRef, useState } from 'react';
import { Keyboard, Platform, ScrollView, TextInput, View } from 'react-native';

const SHOW = Platform.OS === 'ios' ? 'keyboardWillShow' : 'keyboardDidShow';
const HIDE = Platform.OS === 'ios' ? 'keyboardWillHide' : 'keyboardDidHide';

let rooms = []; // the last one is the window in front: only it makes room
let roomNo = 0;

export function useKeyboardOpen() {
  const [open, setOpen] = useState(false);
  useEffect(() => {
    const a = Keyboard.addListener(SHOW, () => setOpen(true));
    const b = Keyboard.addListener(HIDE, () => setOpen(false));
    return () => { a.remove(); b.remove(); };
  }, []);
  return open;
}

export function KeyboardRoom({ children, style }) {
  const box = useRef(null);
  const top = useRef(null); // where the keyboard starts on the screen; null = closed
  const [room, setRoom] = useState(0);

  const id = useRef(0);
  const measure = useCallback(() => {
    if (top.current === null || rooms[rooms.length - 1] !== id.current || !box.current) { setRoom(0); return; }
    box.current.measureInWindow((x, y, w, h) => {
      if (top.current === null || !h) return;
      setRoom(Math.min(h, Math.max(0, Math.round(y + h - top.current))));
    });
  }, []);

  useEffect(() => {
    roomNo += 1;
    id.current = roomNo;
    rooms.push(id.current);
    const a = Keyboard.addListener(SHOW, (e) => {
      const at = e && e.endCoordinates;
      top.current = at && at.height > 0 ? at.screenY : null;
      measure();
    });
    const b = Keyboard.addListener(HIDE, () => { top.current = null; setRoom(0); });
    return () => { a.remove(); b.remove(); rooms = rooms.filter((r) => r !== id.current); };
  }, [measure]);

  return <View ref={box} onLayout={measure} style={[{ flex: 1 }, style, room ? { paddingBottom: room } : null]}>{children}</View>;
}

const typingIn = () => {
  const st = TextInput.State || {};
  if (st.currentlyFocusedInput) return st.currentlyFocusedInput();
  return st.currentlyFocusedField ? st.currentlyFocusedField() : null;
};

export function KeyScroll({ children, onScroll, onLayout, ...rest }) {
  const ref = useRef(null);
  const at = useRef(0);
  const open = useRef(false);
  const timer = useRef(null);

  const bring = useCallback(() => {
    const input = typingIn();
    const sc = ref.current;
    if (!open.current || !input || !sc || !input.measureInWindow || !sc.measureInWindow) return;
    sc.measureInWindow((sx, sy, sw, sh) => {
      if (!sh) return; // a page lying under another one
      input.measureInWindow((ix, iy, iw, ih) => {
        const below = iy + ih + 24 - (sy + sh);
        const above = iy - 34 - sy; // the label over the box stays in view too
        const move = below > 0 ? Math.min(below, Math.max(0, above)) : Math.min(0, above);
        if (Math.abs(move) > 2) sc.scrollTo({ y: Math.max(0, at.current + move), animated: true });
      });
    });
  }, []);
  const soon = useCallback(() => { clearTimeout(timer.current); timer.current = setTimeout(bring, 120); }, [bring]);

  useEffect(() => {
    const a = Keyboard.addListener(SHOW, () => { open.current = true; soon(); });
    const b = Keyboard.addListener(HIDE, () => { open.current = false; });
    return () => { a.remove(); b.remove(); clearTimeout(timer.current); };
  }, [soon]);

  return (
    <ScrollView
      ref={ref}
      keyboardShouldPersistTaps="handled"
      scrollEventThrottle={32}
      {...rest}
      onScroll={(e) => { at.current = e.nativeEvent.contentOffset.y; if (onScroll) onScroll(e); }}
      onLayout={(e) => { if (open.current) soon(); if (onLayout) onLayout(e); }}
    >
      {children}
    </ScrollView>
  );
}
