// All photos and videos of one space: add, look, choose the cover, delete.
import React, { useState } from 'react';
import { Alert, Image, Pressable, StyleSheet, View } from 'react-native';
import { Text } from '../../ui/text';
import { absoluteUrl, del, get, post } from '../../api/client';
import { Button, C, Card, H2, LoadState, Muted, Screen, confirm, themed, tr, useLoad } from '../../ui/kit';
import { PhotoViewer, VideoRows } from '../../ui/gallery';
import { addPhotos, pickVideo } from '../../ui/photo';

export default function ListingPhotos({ listingId }) {
  const q = useLoad(() => get('/api/warehouses/my-listings'));
  const w = (q.data || []).find((x) => x.id === listingId);
  const photos = (w && w.photos) || [];
  const videos = (w && w.video_urls) || [];
  const [open, setOpen] = useState(null);
  const [say, setSay] = useState('');

  async function add() {
    try {
      const links = await addPhotos({ category: 'WAREHOUSE_PHOTO', onUp: (i, n) => setSay(`${tr('Sending photo')} ${i + 1} / ${n}`) });
      if (links.length) { await post(`/api/warehouses/${listingId}/media`, { photo_urls: links }); await q.reload(); }
    } catch (e) { Alert.alert('Could not add photos', e.message); } finally { setSay(''); }
  }
  async function addVideo() {
    try {
      const link = await pickVideo({ onUp: (p) => setSay(`${tr('Sending video')} ${p}%`) });
      if (link) { await post(`/api/warehouses/${listingId}/media`, { video_urls: [link] }); await q.reload(); }
    } catch (e) { Alert.alert('Could not add the video', e.message); } finally { setSay(''); }
  }
  async function act(job, close) {
    try { await job(); if (close) close(); await q.reload(); } catch (e) { Alert.alert('Could not save', e.message); }
  }
  async function remove(p, close) {
    if (!(await confirm('Delete this photo?', 'It cannot be brought back.'))) return;
    await act(() => del(`/api/warehouses/${listingId}/photos/${p.id}`), close);
  }
  async function removeVideo(url) {
    if (!(await confirm('Delete this video?', 'It cannot be brought back.'))) return;
    await act(() => post(`/api/warehouses/${listingId}/videos/remove`, { url }));
  }

  return (
    <Screen onRefresh={q.reload} refreshing={q.loading}>
      <LoadState q={q} />
      {w ? (
        <View>
          <Card>
            <H2>Photos</H2>
            <Muted style={{ marginBottom: 12 }}>{photos.length ? 'Clients see these photos. Tap one to make it the cover or delete it.' : 'No photos yet. Add the gate, inside and the road.'}</Muted>
            <View style={s.grid}>
              {photos.map((p, i) => (
                <Pressable key={p.id} onPress={() => setOpen(i)} accessibilityRole="button" accessibilityLabel={`Photo ${i + 1}`} style={s.cell}>
                  <Image source={{ uri: absoluteUrl(p.url) }} style={s.img} resizeMode="cover" />
                  {i === 0 ? <View style={s.cover}><Text style={s.coverText}>{tr('Cover')}</Text></View> : null}
                </Pressable>
              ))}
            </View>
            <Button title="📷 Add photos" onPress={add} disabled={!!say} style={{ marginTop: 14 }} />
          </Card>
          <Card>
            <H2>Videos</H2>
            <Muted style={{ marginBottom: 12 }}>A short walk from the gate to the inside helps clients decide.</Muted>
            <VideoRows urls={videos} onRemove={removeVideo} />
            <Button kind="light" title="Add a video" onPress={addVideo} disabled={!!say} style={{ marginTop: videos.length ? 12 : 0 }} />
          </Card>
          {say ? <Muted style={{ textAlign: 'center' }}>{say}</Muted> : null}
        </View>
      ) : null}
      <PhotoViewer
        urls={photos.map((p) => p.url)} index={open} onClose={() => setOpen(null)}
        actions={(i, close) => {
          const p = photos[i];
          return [
            i > 0 ? <Button key="c" title="Make this the cover" style={{ flex: 1 }} kind="amber" onPress={() => act(() => post(`/api/warehouses/${listingId}/photos/${p.id}/cover`), close)} /> : null,
            <Button key="d" title="Delete" kind="danger" style={{ flex: 1 }} onPress={() => remove(p, close)} />,
          ];
        }}
      />
    </Screen>
  );
}

const s = themed(() => StyleSheet.create({
  grid: { flexDirection: 'row', flexWrap: 'wrap', gap: 8 },
  cell: { width: '31%', aspectRatio: 1, borderRadius: 14, overflow: 'hidden', backgroundColor: C.border },
  img: { width: '100%', height: '100%' },
  cover: { position: 'absolute', left: 6, bottom: 6, backgroundColor: 'rgba(15,23,42,0.78)', borderRadius: 9, paddingHorizontal: 8, paddingVertical: 3 },
  coverText: { color: '#fff', fontSize: 11.5, fontWeight: '600' },
}));
