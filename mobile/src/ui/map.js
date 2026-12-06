import React from 'react';
import { Linking, View } from 'react-native';
import { WebView } from 'react-native-webview';
import { Button, C, Muted } from './kit';

/** A small in-app map pinned at one point (Google Maps embed, no API key needed). */
export function PointMap({ lat, lng, label, height = 220, zoom = 15 }) {
  const la = Number(lat);
  const ln = Number(lng);
  if (!Number.isFinite(la) || !Number.isFinite(ln) || (la === 0 && ln === 0)) {
    return <Muted>Location not available yet.</Muted>;
  }
  const src = `https://maps.google.com/maps?q=${la},${ln}&z=${zoom}&output=embed`;
  const html = `<!DOCTYPE html><html><head><meta name="viewport" content="width=device-width,initial-scale=1"/>
<style>html,body,iframe{margin:0;padding:0;border:0;width:100%;height:100%;}</style></head>
<body><iframe src="${src}" allowfullscreen loading="lazy"></iframe></body></html>`;
  return (
    <View>
      <View style={{ height, borderRadius: 12, overflow: 'hidden', borderWidth: 1, borderColor: C.border, backgroundColor: C.card }}>
        <WebView originWhitelist={['*']} source={{ html }} style={{ flex: 1 }} javaScriptEnabled domStorageEnabled />
      </View>
      <Button small kind="ghost" title={`Open ${label || 'location'} in Google Maps`}
        onPress={() => Linking.openURL(`https://www.google.com/maps/search/?api=1&query=${la},${ln}`)} />
    </View>
  );
}
