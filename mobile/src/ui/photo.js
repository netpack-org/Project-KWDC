import React, { useState } from 'react';
import { ActivityIndicator, Alert, Image, Pressable, View } from 'react-native';
import { Text } from './text';
import * as ImagePicker from 'expo-image-picker';
import { ImageManipulator, SaveFormat } from 'expo-image-manipulator';
import { absoluteUrl, get, post, putFile, uploadImageBase64 } from '../api/client';
import { C, tr } from './kit';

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

/** Several photos at once. onUp(done, total) while they go up. Returns the links that arrived. */
export async function pickPhotos({ category = 'GENERAL', limit = 10, onUp } = {}) {
  const perm = await ImagePicker.requestMediaLibraryPermissionsAsync();
  if (!perm.granted) { Alert.alert('Permission needed', 'Please allow photo access in your phone settings.'); return []; }
  const res = await ImagePicker.launchImageLibraryAsync({ mediaTypes: ['images'], quality: 0.8, allowsMultipleSelection: true, selectionLimit: limit });
  const picked = res.canceled ? [] : (res.assets || []).slice(0, limit);
  const links = [];
  let problem = null;
  for (let i = 0; i < picked.length; i += 1) {
    if (onUp) onUp(i, picked.length);
    try { links.push(await uploadImageBase64(await shrink(picked[i].uri), { filename: `photo-${i + 1}.jpg`, category })); } catch (e) { problem = e; }
  }
  if (problem) Alert.alert('Some photos did not upload', `${links.length} / ${picked.length}. ${problem.message}`);
  return links;
}

/** One photo from the camera or several from the gallery. Returns a list of links. */
export function addPhotos({ category, limit, onUp } = {}) {
  const failed = (e) => { Alert.alert('Upload failed', e.message); return []; };
  return new Promise((resolve) => {
    Alert.alert('Add photos', 'Where should the photos come from?', [
      { text: 'Camera', onPress: () => { if (onUp) onUp(0, 1); takeAndUpload({ category, source: 'camera' }).then((u) => (u ? [u] : []), failed).then(resolve); } },
      { text: 'Gallery', onPress: () => pickPhotos({ category, limit, onUp }).catch(failed).then(resolve) },
      { text: 'Cancel', style: 'cancel', onPress: () => resolve([]) },
    ], { cancelable: true, onDismiss: () => resolve([]) });
  });
}

const VIDEO_TYPES = { mp4: 'video/mp4', m4v: 'video/mp4', mov: 'video/quicktime', webm: 'video/webm' };

/** Picks a video from the phone and sends it straight to the file store. onUp(percent). Returns its link or null. */
export async function pickVideo({ category = 'WAREHOUSE_VIDEO', onUp } = {}) {
  const perm = await ImagePicker.requestMediaLibraryPermissionsAsync();
  if (!perm.granted) { Alert.alert('Permission needed', 'Please allow photo access in your phone settings.'); return null; }
  const res = await ImagePicker.launchImageLibraryAsync({ mediaTypes: ['videos'], quality: 0.7 });
  const a = !res.canceled && res.assets && res.assets[0];
  if (!a) return null;
  const ext = String(a.fileName || a.uri).split('?')[0].split('.').pop().toLowerCase();
  const type = VIDEO_TYPES[ext] || (/^video\//.test(a.mimeType || '') ? a.mimeType : 'video/mp4');
  const name = `walkthrough.${VIDEO_TYPES[ext] ? ext : 'mp4'}`;
  const { max_file_mb: max = 50 } = await get('/api/uploads/status');
  if (a.fileSize && a.fileSize > max * 1048576) {
    throw new Error(`This video is ${Math.ceil(a.fileSize / 1048576)} MB. The limit is ${max} MB. Please choose a shorter one.`);
  }
  const sign = await post('/api/uploads/signed-url', { filename: name, content_type: type, category, file_size_bytes: a.fileSize || 0 });
  if (!sign.direct_upload) throw new Error('Videos cannot be uploaded right now. Please try again later.');
  if (onUp) onUp(0);
  await putFile(sign.upload_url, a.uri, type, onUp);
  const done = await post('/api/uploads/confirm', {
    filename: name, content_type: type, category, storage_path: sign.storage_path, cloud_url: sign.cloud_url, file_size_bytes: a.fileSize || 0,
  });
  return done.url;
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
      {label ? <Text style={{ fontSize: 13, fontWeight: '700', color: C.text, marginBottom: 6 }}>{tr(label)}</Text> : null}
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
          <Pressable onPress={pick}><Text style={{ color: C.blue, fontWeight: '800' }}>{tr(value ? 'Change photo' : 'Add photo')}</Text></Pressable>
          {value ? <Pressable onPress={() => onChange('')} style={{ marginTop: 8 }}><Text style={{ color: C.red, fontWeight: '700' }}>Remove</Text></Pressable> : null}
          {hint ? <Text style={{ color: C.muted, fontSize: 12, marginTop: 6 }}>{tr(hint)}</Text> : null}
        </View>
      </View>
    </View>
  );
}

/** A paper with several pages, e.g. a bluebook. value: list of links. names: what the first pages should show. */
export function PhotoPages({ label, hint, value, onChange, names = [], max = 8, category = 'KYC_DOCUMENT' }) {
  const [busy, setBusy] = useState(false);
  const pages = value || [];
  async function add() {
    setBusy(true);
    try {
      const links = await addPhotos({ category, limit: max - pages.length });
      if (links.length) onChange([...pages, ...links].slice(0, max));
    } finally {
      setBusy(false);
    }
  }
  const nameOf = (i) => (names[i] ? tr(names[i]) : `${tr('Page')} ${i + 1}`);
  const box = { width: 98, height: 78, borderRadius: 12, borderWidth: 1, borderColor: C.inputBorder, backgroundColor: C.inputBg, alignItems: 'center', justifyContent: 'center', overflow: 'hidden' };
  return (
    <View style={{ marginBottom: 16 }}>
      <Text style={{ fontSize: 14, fontWeight: '500', color: C.text, marginBottom: 4 }}>{tr(label)}</Text>
      {hint ? <Text style={{ color: C.muted, fontSize: 13, lineHeight: 18, marginBottom: 8 }}>{tr(hint)}</Text> : null}
      <View style={{ flexDirection: 'row', flexWrap: 'wrap', gap: 10 }}>
        {pages.map((u, i) => (
          <View key={u} style={{ width: 98 }}>
            <View style={box}><Image source={{ uri: absoluteUrl(u) }} style={{ width: '100%', height: '100%' }} accessibilityLabel={nameOf(i)} /></View>
            <Text style={{ color: C.text, fontSize: 12.5, marginTop: 4 }}>{nameOf(i)}</Text>
            <Pressable onPress={() => onChange(pages.filter((x) => x !== u))} hitSlop={6} accessibilityRole="button" style={{ paddingVertical: 6 }}>
              <Text style={{ color: C.red, fontSize: 13, fontWeight: '600' }}>{tr('Remove')}</Text>
            </Pressable>
          </View>
        ))}
        {pages.length < max ? (
          <Pressable onPress={add} disabled={busy} accessibilityRole="button" style={[box, { borderStyle: 'dashed', padding: 6 }]}>
            {busy ? <ActivityIndicator color={C.primary} />
              : <Text style={{ color: C.text, fontSize: 13, fontWeight: '600', textAlign: 'center' }}>{`+ ${pages.length < names.length ? nameOf(pages.length) : tr('Add page')}`}</Text>}
          </Pressable>
        ) : null}
      </View>
    </View>
  );
}

/** The two papers of a vehicle. f: the form, set(key) => (value) => ... */
export function VehiclePapers({ f, set, category }) {
  return (
    <>
      <PhotoPages label="Bluebook photos" hint="Add the page with the vehicle details and the page that shows the tax date." names={['Vehicle details', 'Tax page']}
        value={f.bluebook_photo_urls} onChange={set('bluebook_photo_urls')} category={category} />
      <PhotoPages label="Vehicle insurance (optional)" hint="Not required. Add the policy pages if you have them."
        value={f.insurance_photo_urls} onChange={set('insurance_photo_urls')} category={category} />
    </>
  );
}
