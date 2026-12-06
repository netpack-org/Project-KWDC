import React, { useRef } from 'react';
import { Modal, Pressable, Text, View } from 'react-native';
import { CameraView, useCameraPermissions } from 'expo-camera';
import { Button, C } from './kit';

/** Full-screen QR scanner. onScanned(text) is called once per opening. */
export default function QrScanner({ visible, onScanned, onClose }) {
  const [permission, requestPermission] = useCameraPermissions();
  const done = useRef(false);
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
              if (done.current) return;
              done.current = true;
              onScanned(String(data || ''));
            }}
          />
        )}
        <View style={{ position: 'absolute', top: '30%', left: '15%', width: '70%', aspectRatio: 1, borderWidth: 3, borderColor: C.amber, borderRadius: 16 }} pointerEvents="none" />
        <Pressable onPress={onClose} style={{ position: 'absolute', bottom: 40, alignSelf: 'center', backgroundColor: C.navy, paddingHorizontal: 28, paddingVertical: 14, borderRadius: 12 }}>
          <Text style={{ color: '#fff', fontWeight: '800', fontSize: 16 }}>Close</Text>
        </Pressable>
      </View>
    </Modal>
  );
}
