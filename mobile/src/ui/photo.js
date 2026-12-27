import React, { useState } from 'react';
import { ActivityIndicator, Alert, Image, Pressable, View } from 'react-native';
import { Text } from './text';
import * as ImagePicker from 'expo-image-picker';
import { ImageManipulator, SaveFormat } from 'expo-image-manipulator';
import { absoluteUrl, uploadImageBase64 } from '../api/client';
import { C } from './kit';

/** Shrinks a photo to max 1280 px wide, JPEG, so it stays under the server's 1.5 MB limit. */
async function shrink(uri) {
  const ctx = ImageManipulator.manipulate(uri);
  ctx.resize({ width: 1280 });
  const ref = await ctx.renderAsync();
  const out = await ref.saveAsync({ compress: 0.6, format: SaveFormat.JPEG, base64: true });
  return out.base64;
}

/**
 * Takes or picks a photo, uploads it and returns its link (or null if cancelled).
 * source: 'camera' | 'gallery'
 */
export async function takeAndUpload({ source = 'camera', category = 'GENERAL', filename = 'photo.jpg', square = false, front = false } = {}) {
  const perm = source === 'camera'
    ? await ImagePicker.requestCameraPermissionsAsync()
    : await ImagePicker.requestMediaLibraryPermissionsAsync();
  if (!perm.granted) {
    Alert.alert('Permission needed', source === 'camera'
      ? 'Please allow camera access in your phone settings.'
      : 'Please allow photo access in your phone settings.');
    return null;
  }
  const opts = { mediaTypes: ['images'], quality: 0.8, allowsEditing: square, aspect: square ? [1, 1] : undefined };
  if (front) opts.cameraType = ImagePicker.CameraType.front;
  const res = source === 'camera' ? await ImagePicker.launchCameraAsync(opts) : await ImagePicker.launchImageLibraryAsync(opts);
  if (res.canceled || !res.assets || !res.assets[0]) return null;
  const base64 = await shrink(res.assets[0].uri);
  return uploadImageBase64(base64, { filename, category });
}

/** Asks camera or gallery, then uploads. */
export function choosePhoto(opts = {}) {
  return new Promise((resolve) => {
    Alert.alert('Add photo', 'Where should the photo come from?', [
      { text: 'Camera', onPress: () => takeAndUpload({ ...opts, source: 'camera' }).then(resolve, (e) => { Alert.alert('Upload failed', e.message); resolve(null); }) },
      { text: 'Gallery', onPress: () => takeAndUpload({ ...opts, source: 'gallery' }).then(resolve, (e) => { Alert.alert('Upload failed', e.message); resolve(null); }) },
      { text: 'Cancel', style: 'cancel', onPress: () => resolve(null) },
    ], { cancelable: true, onDismiss: () => resolve(null) });
  });
}

/** A form field holding one photo link. Optional unless the caller says otherwise. */
export function PhotoField({ label, value, onChange, category = 'GENERAL', round = false, hint }) {
  const [busy, setBusy] = useState(false);
  async function pick() {
    setBusy(true);
    try {
      const url = await choosePhoto({ category, square: round });
      if (url) onChange(url);
    } finally {
      setBusy(false);
    }
  }
  const src = absoluteUrl(value);
  const size = round ? 84 : undefined;
  return (
    <View style={{ marginBottom: 14 }}>
      {label ? <Text style={{ fontSize: 13, fontWeight: '700', color: C.text, marginBottom: 6 }}>{label}</Text> : null}
      <View style={{ flexDirection: 'row', alignItems: 'center', gap: 12 }}>
        <Pressable onPress={pick} style={{
          width: size || 110, height: size || 80, borderRadius: round ? 42 : 10, borderWidth: 1, borderStyle: 'dashed',
          borderColor: C.inputBorder, alignItems: 'center', justifyContent: 'center', overflow: 'hidden', backgroundColor: C.inputBg,
        }}>
          {busy ? <ActivityIndicator color={C.primary} />
            : src ? <Image source={{ uri: src }} style={{ width: '100%', height: '100%' }} />
              : <Text style={{ color: C.muted, fontSize: 12, fontWeight: '700' }}>+ Photo</Text>}
        </Pressable>
        <View style={{ flex: 1 }}>
          <Pressable onPress={pick}><Text style={{ color: C.blue, fontWeight: '800' }}>{value ? 'Change photo' : 'Add photo'}</Text></Pressable>
          {value ? <Pressable onPress={() => onChange('')} style={{ marginTop: 8 }}><Text style={{ color: C.red, fontWeight: '700' }}>Remove</Text></Pressable> : null}
          {hint ? <Text style={{ color: C.muted, fontSize: 12, marginTop: 6 }}>{hint}</Text> : null}
        </View>
      </View>
    </View>
  );
}
