// Pick a place on the map: move the map until the pin is on the gate. Works without the phone's location permission.
import React, { useMemo, useRef, useState } from 'react';
import { Alert, Modal, View } from 'react-native';
import { WebView } from 'react-native-webview';
import { SafeAreaView } from 'react-native-safe-area-context';
import { get } from '../api/client';
import { Button, C, Field, H2, Muted, PageTop, tr } from './kit';
import { KeyboardRoom } from './keyboard';
import { Icon } from './icons';

export function pickerHtml(lat, lng, zoom) {
  return `<!DOCTYPE html><html><head><meta name="viewport" content="width=device-width,initial-scale=1,user-scalable=no"/>
<link rel="stylesheet" href="https://unpkg.com/leaflet@1.9.4/dist/leaflet.css"/><script src="https://unpkg.com/leaflet@1.9.4/dist/leaflet.js"></script>
<style>html,body,#m{margin:0;height:100%}#p{position:absolute;left:50%;top:50%;transform:translate(-50%,-100%);z-index:999;pointer-events:none}</style></head>
<body><div id="m"></div><svg id="p" width="40" height="52" viewBox="0 0 40 52"><path d="M20 51C10 36 2 29 2 19a18 18 0 1 1 36 0c0 10-8 17-18 32z" fill="#ea580c" stroke="#fff" stroke-width="2"/><circle cx="20" cy="19" r="7" fill="#fff"/></svg>
<script>var tell=function(o){window.ReactNativeWebView&&window.ReactNativeWebView.postMessage(JSON.stringify(o))};
if(!window.L){tell({fail:1})}else{var m=L.map('m',{attributionControl:false}).setView([${lat},${lng}],${zoom});
L.tileLayer('https://{s}.google.com/vt/lyrs=y&x={x}&y={y}&z={z}',{maxZoom:20,subdomains:['mt0','mt1','mt2','mt3']}).addTo(m);
var send=function(){var c=m.getCenter();tell({lat:c.lat,lng:c.lng})};m.on('moveend',send);m.on('click',function(e){m.panTo(e.latlng)});
window.go=function(a,b){m.setView([a,b],17)};send()}</script></body></html>`;
}

/** A card with the chosen place. point = {lat,lng} or null; near = words to find it by (landmark, municipality, district). */
export function MapPick({ point, near, onChange, pickup }) {
  const [open, setOpen] = useState(false);
  return (
    <View style={{ borderRadius: 18, backgroundColor: C.soft, padding: 14, marginBottom: 14 }}>
      <View style={{ flexDirection: 'row', alignItems: 'center', gap: 12, marginBottom: 10 }}>
        <Icon name="pin" size={26} color={point ? C.green : C.icon} />
        <Muted style={{ flex: 1 }}>{pickup ? (point ? 'The pickup place is set on the map.' : 'Show the driver the exact pickup place on the map.')
          : point ? 'The map point is set. Trucks and clients will find your gate.' : 'Show your gate on the map, so trucks and clients can find it.'}</Muted>
      </View>
      <Button small kind="light" title={pickup ? (point ? 'Change the pickup place' : 'Pin the pickup on the map') : point ? 'Change the map point' : 'Set the map point'} onPress={() => setOpen(true)} />
      {open ? <PickModal point={point} near={near} place={pickup ? 'on the exact pickup place' : 'on your gate'} onClose={() => setOpen(false)} onPick={(p) => { onChange(p); setOpen(false); }} /> : null}
    </View>
  );
}

function PickModal({ point, near, place, onClose, onPick }) {
  const web = useRef(null);
  const start = point || { lat: 27.7172, lng: 85.324 };
  const html = useMemo(() => pickerHtml(start.lat, start.lng, point ? 17 : 12), []); // eslint-disable-line react-hooks/exhaustive-deps
  const [q, setQ] = useState(near || '');
  const [at, setAt] = useState(null);
  const [failed, setFailed] = useState(false);
  const moved = useRef(!!point);

  async function find() {
    if (q.trim().length < 3) return Alert.alert('Find a place', 'Write a place name, for example Balaju Chowk, Kathmandu.');
    try {
      const d = await get('/api/maps/geocode', { address: `${q.trim()}, Nepal` });
      if (!d.found) return Alert.alert('Not found', 'Try another name, or move the map by hand.');
      moved.current = true;
      if (web.current) web.current.injectJavaScript(`window.go&&go(${Number(d.lat)},${Number(d.lng)});true;`);
    } catch (e) { Alert.alert('Could not search', e.message); }
    return undefined;
  }
  function heard(e) {
    let d = {};
    try { d = JSON.parse(e.nativeEvent.data); } catch (x) { return; }
    if (d.fail) { setFailed(true); return; }
    if (at) moved.current = true; // the first message is only where the map starts
    setAt({ lat: Number(d.lat.toFixed(6)), lng: Number(d.lng.toFixed(6)) });
  }
  function use() {
    if (!at) return;
    if (!moved.current) { Alert.alert('Move the map', `Move the map until the pin is ${place}.`); return; }
    onPick(at);
  }
  return (
    <Modal visible animationType="slide" onRequestClose={onClose}>
      <SafeAreaView style={{ flex: 1, backgroundColor: C.bg }}>
        <KeyboardRoom style={{ backgroundColor: C.bg }}>
          <PageTop title="Map point" onBack={onClose} />
          <View style={{ paddingHorizontal: 18, flexDirection: 'row', gap: 10, alignItems: 'flex-end' }}>
            <View style={{ flex: 1 }}><Field label="Find a place" value={q} onChangeText={setQ} onSubmitEditing={find} returnKeyType="search" /></View>
            <Button small title="Find" onPress={find} style={{ marginBottom: 14 }} />
          </View>
          <View style={{ flex: 1, minHeight: 160 }}>
            {failed ? <View style={{ padding: 24 }}><H2>The map did not load</H2><Muted>Check your internet and open it again.</Muted></View>
              : <WebView ref={web} originWhitelist={['*']} source={{ html }} style={{ flex: 1 }} javaScriptEnabled domStorageEnabled onMessage={heard} />}
          </View>
          <View style={{ padding: 18, gap: 8 }}>
            <Muted style={{ textAlign: 'center' }}>{tr(`Move the map until the pin is ${place}.`)}</Muted>
            <Button title="Use this place" onPress={use} disabled={!at} />
          </View>
        </KeyboardRoom>
      </SafeAreaView>
    </Modal>
  );
}
