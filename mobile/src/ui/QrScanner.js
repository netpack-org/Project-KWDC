import React, { useRef } from 'react';
import { Modal, Pressable, View } from 'react-native';
import { Text } from './text';
import { CameraView, useCameraPermissions } from 'expo-camera';
import { Button, C } from './kit';

/**
 * Full-screen QR scanner. onScanned(text) is called once per opening.
 * continuous: stays open and calls onScanned for every new code (bay stock count); `count` is shown on screen.
 */
export default function QrScanner({ visible, onScanned, onClose, continuous = false, count }) {
  const [permission, requestPermission] = useCameraPermissions();
  const done = useRef(false);
  const last = useRef({ code: '', at: 0 });
  if (!visible) return null;
  return (
    <Modal visible animationType="slide" onRequestClose={onClose} onShow={() => { done.current = false; }}>
      <View style={{ flex: 1, backgroundColor: '#000' }}>
        {!permission ? null : !permission.granted ? (
          <View style={{ flex: 1, justifyContent: 'center', padding: 24 }}>
            <Text style={{ color: '#fff', fontSize: 16, marginBottom: 16 }}>KTM-WDC Ops needs the camera to scan QR codes.</Text>
            <Button kind="amber" title="Allow camera" onPress={requestPermission} />
          </View>
        ) : (
          <CameraView
            style={{ flex: 1 }}
            facing="back"
            barcodeScannerSettings={{ barcodeTypes: ['qr'] }}
            onBarcodeScanned={({ data }) => {
              const code = String(data || '');
              if (continuous) {
                const now = Date.now();
                if (code === last.current.code && now - last.current.at < 2500) return;
                last.current = { code, at: now };
                onScanned(code);
                return;
              }
              if (done.current) return;
              done.current = true;
              onScanned(code);
            }}
          />
        )}
        <View style={{ position: 'absolute', top: '30%', left: '15%', width: '70%', aspectRatio: 1, borderWidth: 3, borderColor: C.amber, borderRadius: 16 }} pointerEvents="none" />
        {continuous ? (
          <View style={{ position: 'absolute', top: 50, alignSelf: 'center', backgroundColor: C.amber, paddingHorizontal: 18, paddingVertical: 8, borderRadius: 20 }} pointerEvents="none">
            <Text style={{ color: C.navy, fontWeight: '900', fontSize: 16 }}>Scanned: {count || 0}</Text>
          </View>
        ) : null}
        <Pressable onPress={onClose} style={{ position: 'absolute', bottom: 40, alignSelf: 'center', backgroundColor: C.navy, paddingHorizontal: 28, paddingVertical: 14, borderRadius: 12 }}>
          <Text style={{ color: '#fff', fontWeight: '800', fontSize: 16 }}>{continuous ? 'Done scanning' : 'Close'}</Text>
        </Pressable>
      </View>
    </Modal>
  );
}
