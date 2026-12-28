// Warehouse photos and walkthrough videos: a strip to swipe, a full-screen viewer, and a video player.
import React, { useRef, useState } from 'react';
import { Image, Linking, Modal, Pressable, ScrollView, View, useWindowDimensions } from 'react-native';
import { WebView } from 'react-native-webview';
import { SafeAreaView } from 'react-native-safe-area-context';
import { Text } from './text';
import { absoluteUrl } from '../api/client';
import { C, tr } from './kit';
import { Icon } from './icons';

const urlOf = (p) => (typeof p === 'string' ? p : p && p.url);
/** Photo links of a warehouse in the order they are shown (cover first). */
export function photoLinks(w) {
  const all = ((w && w.photos) || []).map(urlOf).filter(Boolean);
  const cover = w && w.cover_photo_url;
  return cover ? [cover, ...all.filter((u) => u !== cover)] : all;
}

/** Big photos to swipe through, with "2 / 5" in the corner. Tap one to see it full screen (or onPress). */
export function PhotoStrip({ urls = [], height = 190, onPress, style }) {
  const [width, setWidth] = useState(0);
  const [at, setAt] = useState(0);
  const [open, setOpen] = useState(null);
  if (!urls.length) return null;
  const page = (e) => { if (width) setAt(Math.max(0, Math.min(urls.length - 1, Math.round(e.nativeEvent.contentOffset.x / width)))); };
  return (
    <View style={[{ height, borderRadius: 16, overflow: 'hidden', backgroundColor: C.border }, style]} onLayout={(e) => setWidth(e.nativeEvent.layout.width)}>
      {width ? (
        <ScrollView horizontal pagingEnabled nestedScrollEnabled showsHorizontalScrollIndicator={false} onScroll={page} scrollEventThrottle={64}>
          {urls.map((u, i) => (
            <Pressable key={u} onPress={() => (onPress ? onPress(i) : setOpen(i))} accessibilityRole="button" accessibilityLabel={`Photo ${i + 1}`}>
              <Image source={{ uri: absoluteUrl(u) }} style={{ width, height }} resizeMode="cover" />
            </Pressable>
          ))}
        </ScrollView>
      ) : null}
      {urls.length > 1 ? <View style={pill}><Text style={pillText}>{`${Math.min(at, urls.length - 1) + 1} / ${urls.length}`}</Text></View> : null}
      <PhotoViewer urls={urls} index={open} onClose={() => setOpen(null)} />
    </View>
  );
}
const pill = { position: 'absolute', right: 10, bottom: 10, backgroundColor: 'rgba(15,23,42,0.75)', borderRadius: 12, paddingHorizontal: 10, paddingVertical: 4 };
const pillText = { color: '#fff', fontSize: 12.5, fontWeight: '600' };

function Top({ text, onClose }) {
  return (
    <View style={{ flexDirection: 'row', alignItems: 'center', justifyContent: 'space-between', paddingHorizontal: 16, paddingVertical: 10 }}>
      <Text style={{ color: '#fff', fontSize: 15 }}>{text}</Text>
      <Pressable onPress={onClose} hitSlop={14} accessibilityRole="button" accessibilityLabel="Close" style={{ paddingHorizontal: 16, paddingVertical: 9, borderRadius: 20, backgroundColor: 'rgba(255,255,255,0.18)' }}>
        <Text style={{ color: '#fff', fontWeight: '600' }}>{tr('Close')}</Text>
      </Pressable>
    </View>
  );
}

/** Full-screen photos. index = the photo to start with, null = closed. actions(i) may draw buttons under the photo. */
export function PhotoViewer({ urls = [], index, onClose, actions }) {
  const { width } = useWindowDimensions();
  const ref = useRef(null);
  const [at, setAt] = useState(null);
  const now = Math.min(at === null ? index || 0 : at, Math.max(0, urls.length - 1));
  const close = () => { setAt(null); onClose(); };
  if (index === null || index === undefined || !urls.length) return null;
  return (
    <Modal visible animationType="fade" onRequestClose={close} statusBarTranslucent>
      <SafeAreaView style={{ flex: 1, backgroundColor: '#0b1120' }}>
        <Top text={`${now + 1} / ${urls.length}`} onClose={close} />
        <ScrollView
          ref={ref} horizontal pagingEnabled showsHorizontalScrollIndicator={false} style={{ flex: 1 }} scrollEventThrottle={64}
          onLayout={() => ref.current && ref.current.scrollTo({ x: now * width, animated: false })}
          onScroll={(e) => setAt(Math.max(0, Math.min(urls.length - 1, Math.round(e.nativeEvent.contentOffset.x / width))))}
        >
          {urls.map((u) => <Image key={u} source={{ uri: absoluteUrl(u) }} style={{ width, height: '100%' }} resizeMode="contain" />)}
        </ScrollView>
        {actions ? <View style={{ padding: 16, flexDirection: 'row', gap: 10 }}>{actions(now, close)}</View> : null}
      </SafeAreaView>
    </Modal>
  );
}

const isFile = (u) => /^\/|\/storage\/v1\/|\.(mp4|mov|webm|m4v)(\?|$)/i.test(u);

/** Rows of videos. Uploaded videos play inside the app; YouTube and other links open outside. */
export function VideoRows({ urls = [], onRemove }) {
  const [playing, setPlaying] = useState(null);
  if (!urls.length) return null;
  return (
    <View style={{ gap: 8 }}>
      {urls.map((u, i) => (
        <View key={u} style={{ flexDirection: 'row', alignItems: 'center', gap: 12, borderRadius: 18, backgroundColor: C.soft, padding: 12 }}>
          <Pressable onPress={() => (isFile(u) ? setPlaying(u) : /^https?:\/\//i.test(u) && Linking.openURL(u))} accessibilityRole="button" style={{ flexDirection: 'row', alignItems: 'center', gap: 12, flex: 1 }}>
            <View style={{ width: 42, height: 42, borderRadius: 21, backgroundColor: C.primary, alignItems: 'center', justifyContent: 'center' }}>
              <Text style={{ color: C.primaryFg, fontSize: 16, marginLeft: 3 }}>▶</Text>
            </View>
            <Text style={{ color: C.text, fontSize: 15.5, flex: 1 }}>{`${tr('Watch video')}${urls.length > 1 ? ` ${i + 1}` : ''}`}</Text>
          </Pressable>
          {onRemove ? <Pressable onPress={() => onRemove(u)} hitSlop={12} accessibilityRole="button" accessibilityLabel="Delete video"><Icon name="trash" size={22} color={C.red} /></Pressable> : null}
        </View>
      ))}
      <Modal visible={!!playing} animationType="fade" onRequestClose={() => setPlaying(null)} statusBarTranslucent>
        <SafeAreaView style={{ flex: 1, backgroundColor: '#0b1120' }}>
          <Top text={tr('Video')} onClose={() => setPlaying(null)} />
          {playing ? <WebView originWhitelist={['*']} source={{ html: videoHtml(absoluteUrl(playing)) }} style={{ flex: 1, backgroundColor: '#0b1120' }} allowsInlineMediaPlayback allowsFullscreenVideo mediaPlaybackRequiresUserAction={false} /> : null}
        </SafeAreaView>
      </Modal>
    </View>
  );
}

function videoHtml(src) {
  const safe = String(src).replace(/&/g, '&amp;').replace(/"/g, '&quot;').replace(/</g, '&lt;');
  return `<!DOCTYPE html><html><head><meta name="viewport" content="width=device-width,initial-scale=1"/><style>html,body{margin:0;height:100%;background:#0b1120}
video{width:100%;height:100%}p{color:#cbd5e1;font:15px sans-serif;text-align:center;padding:24px;display:none}</style></head><body>
<video src="${safe}" controls autoplay playsinline onerror="this.style.display='none';document.querySelector('p').style.display='block'"></video>
<p>This video cannot be played on this phone.</p></body></html>`;
}
