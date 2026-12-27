import React, { useRef, useState } from 'react';
import { Alert, Image, Modal, View } from 'react-native';
import { Text } from './text';
import { WebView } from 'react-native-webview';
import { absoluteUrl, uploadImageBase64 } from '../api/client';
import { Button, C, Muted } from './kit';

const PAD = `<!DOCTYPE html><html><head><meta name="viewport" content="width=device-width,initial-scale=1,maximum-scale=1"/>
<style>html,body{margin:0;height:100%;background:#fff;overflow:hidden}canvas{width:100%;height:100%;touch-action:none}
#hint{position:absolute;bottom:8px;width:100%;text-align:center;color:#94a3b8;font:14px sans-serif;pointer-events:none}</style></head>
<body><canvas id="c"></canvas><div id="hint">Sign here</div><script>
var c=document.getElementById('c'),x=c.getContext('2d'),d=false,used=false;
function fit(){var r=window.devicePixelRatio||1;c.width=c.clientWidth*r;c.height=c.clientHeight*r;x.scale(r,r);x.lineWidth=2.5;x.lineCap='round';x.strokeStyle='#0f172a';}
fit();
function p(e){var t=e.touches?e.touches[0]:e;var b=c.getBoundingClientRect();return{x:t.clientX-b.left,y:t.clientY-b.top};}
function s(e){e.preventDefault();d=true;used=true;var q=p(e);x.beginPath();x.moveTo(q.x,q.y);document.getElementById('hint').style.display='none';}
function m(e){if(!d)return;e.preventDefault();var q=p(e);x.lineTo(q.x,q.y);x.stroke();}
function u(){d=false;}
c.addEventListener('touchstart',s);c.addEventListener('touchmove',m);c.addEventListener('touchend',u);
c.addEventListener('mousedown',s);c.addEventListener('mousemove',m);c.addEventListener('mouseup',u);
window.clearPad=function(){x.clearRect(0,0,c.width,c.height);used=false;document.getElementById('hint').style.display='block';};
window.savePad=function(){window.ReactNativeWebView.postMessage(used?c.toDataURL('image/png'):'EMPTY');};
</script></body></html>`;

/** Receiver signs on the phone screen; the picture is uploaded and its link returned through onChange. */
export function SignatureField({ label = 'Receiver signature', value, onChange }) {
  const [open, setOpen] = useState(false);
  const [busy, setBusy] = useState(false);
  const web = useRef(null);

  async function onMessage(e) {
    const data = e.nativeEvent.data;
    if (data === 'EMPTY') { Alert.alert('Signature', 'Ask the receiver to sign in the white box.'); return; }
    setBusy(true);
    try {
      const url = await uploadImageBase64(String(data).split(',')[1], { filename: 'signature.png', mimeType: 'image/png', category: 'DELIVERY_SIGNATURE' });
      onChange(url);
      setOpen(false);
    } catch (err) {
      Alert.alert('Could not save signature', err.message);
    } finally {
      setBusy(false);
    }
  }

  const src = absoluteUrl(value);
  return (
    <View style={{ marginBottom: 12 }}>
      <Text style={{ fontSize: 13, fontWeight: '700', color: C.text, marginBottom: 5 }}>{label}</Text>
      {src ? <Image source={{ uri: src }} style={{ width: '100%', height: 110, borderRadius: 10, backgroundColor: '#fff' }} resizeMode="contain" /> : null}
      <Button small kind="light" title={src ? 'Sign again' : 'Get signature'} onPress={() => setOpen(true)} />
      <Modal visible={open} animationType="slide" onRequestClose={() => setOpen(false)}>
        <View style={{ flex: 1, backgroundColor: C.navy, paddingTop: 36, paddingHorizontal: 12, paddingBottom: 16 }}>
          <Text style={{ color: '#fff', fontWeight: '900', fontSize: 18, marginBottom: 4 }}>Receiver: please sign</Text>
          <Muted style={{ color: '#cbd5e1', marginBottom: 10 }}>Sign with your finger inside the white box.</Muted>
          <View style={{ flex: 1, borderRadius: 12, overflow: 'hidden', backgroundColor: '#fff' }}>
            <WebView ref={web} originWhitelist={['*']} source={{ html: PAD }} onMessage={onMessage} javaScriptEnabled scrollEnabled={false} />
          </View>
          <View style={{ flexDirection: 'row', gap: 8, marginTop: 10 }}>
            <Button style={{ flex: 1 }} kind="light" title="Cancel" onPress={() => setOpen(false)} />
            <Button style={{ flex: 1 }} kind="light" title="Clear" onPress={() => web.current && web.current.injectJavaScript('clearPad();true;')} />
            <Button style={{ flex: 1 }} kind="amber" title="Save" loading={busy} onPress={() => web.current && web.current.injectJavaScript('savePad();true;')} />
          </View>
        </View>
      </Modal>
    </View>
  );
}
