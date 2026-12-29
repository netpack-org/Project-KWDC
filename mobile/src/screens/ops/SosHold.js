// Red SOS button for the Ops app (in-charge and security guard).
// It sends ONLY after being held for 3 seconds, so a pocket touch never raises an alarm.
// Once sent, the sheet shows emergency numbers and lets the person add what is happening.
import React, { useState } from 'react';
import { Alert, Linking, Modal, View } from 'react-native';
import { post } from '../../api/client';
import { Banner, Button, C, Choice, Field, H2, Muted } from '../../ui/kit';
import { getHereFast } from '../../ui/location';
import { HoldButton } from '../../ui/fx';
import { KeyScroll, KeyboardRoom } from '../../ui/keyboard';

const SOS_KINDS = [
  { value: 'FIRE', label: '🔥 Fire' }, { value: 'THEFT', label: '🚨 Theft / break-in' },
  { value: 'MEDICAL', label: '🚑 Injury / medical' }, { value: 'ATTACK', label: '⚠ Threat / fight' }, { value: 'OTHER', label: 'Other' },
];
const EMERGENCY = [{ label: 'Police', number: '100' }, { label: 'Fire brigade', number: '101' }, { label: 'Ambulance', number: '102' }];

/**
 * sendPath: POST url; body(): extra fields (e.g. warehouse_id); detailsPath(id): POST url for the details.
 * cannot: a sentence when no alert can be sent (no warehouse chosen); the sheet with the phone numbers still opens.
 * calls: [{label, number}] extra people to call (owner, in-charge, agency).
 */
export default function SosHold({ sendPath, body, detailsPath, calls = [], cannot, bottom = 78, big = false, style }) {
  const [open, setOpen] = useState(false);
  const [state, setState] = useState(null); // {ok, message, id}
  const [kind, setKind] = useState('OTHER');
  const [note, setNote] = useState('');
  const [busy, setBusy] = useState(false);
  const [detailsSent, setDetailsSent] = useState(false);

  async function fire() {
    setOpen(true);
    if (cannot) return setState({ ok: false, message: cannot });
    setState({ sending: true, message: 'Sending SOS...' });
    try {
      const here = await getHereFast();
      const r = await post(sendPath, { ...(body ? body() : {}), kind: 'OTHER', lat: here && here.lat, lng: here && here.lng });
      setState({ ok: true, message: r.message, id: r.incident_id });
    } catch (e) {
      setState({ ok: false, retry: true, message: e.network ? 'No internet - the alert could NOT be sent. Call now:' : e.message });
    }
  }
  async function sendDetails() {
    if (!state || !state.id) return;
    setBusy(true);
    try {
      await post(detailsPath(state.id), { kind, note: note.trim() || undefined });
      setDetailsSent(true);
    } catch (e) { Alert.alert('Could not send', e.message); } finally { setBusy(false); }
  }
  const close = () => { setOpen(false); setState(null); setNote(''); setKind('OTHER'); setDetailsSent(false); };

  return (
    <>
      <HoldButton
        seconds={3} size={big ? 120 : 64} onDone={fire}
        onShortTap={() => Alert.alert('SOS', 'Press and HOLD the red button for 3 seconds to send an emergency alert.')}
        style={big ? style : [{ position: 'absolute', right: 16, bottom }, style]}
      />
      <Modal visible={open} transparent animationType="slide" onRequestClose={close}>
        <KeyboardRoom style={{ backgroundColor: C.overlay, justifyContent: 'flex-end' }}>
          <KeyScroll style={{ maxHeight: '90%', backgroundColor: C.card, borderTopLeftRadius: 20, borderTopRightRadius: 20 }} contentContainerStyle={{ padding: 20 }}>
            <H2 style={{ color: '#dc2626' }}>Emergency (SOS)</H2>
            {state ? <Banner kind={state.sending ? 'warn' : state.ok ? 'ok' : 'error'}>{state.message}</Banner> : null}
            {state && state.retry ? <Button kind="danger" title="Try again" onPress={fire} style={{ marginBottom: 6 }} /> : null}
            {state && state.ok && state.id && !detailsSent ? (
              <>
                <Muted style={{ marginBottom: 6 }}>Tell them what is happening (optional):</Muted>
                <Choice value={kind} onChange={setKind} options={SOS_KINDS} />
                <Field label="Short note (optional)" value={note} onChangeText={setNote} autoCapitalize="sentences" />
                <Button kind="danger" title="Send details" onPress={sendDetails} loading={busy} />
              </>
            ) : null}
            {detailsSent ? <Banner kind="ok">Details sent.</Banner> : null}
            <Muted style={{ marginTop: 14, marginBottom: 8 }}>Call for help:</Muted>
            <View style={{ flexDirection: 'row', gap: 8 }}>
              {EMERGENCY.map((n) => (
                <Button key={n.number} small kind="light" title={`${n.label} ${n.number}`} onPress={() => Linking.openURL(`tel:${n.number}`)} style={{ flex: 1 }} />
              ))}
            </View>
            {calls.filter((c) => c && c.number).map((c) => (
              <Button key={`${c.label}${c.number}`} small kind="ghost" title={`📞 ${c.label} (${c.number})`} onPress={() => Linking.openURL(`tel:${c.number}`)} />
            ))}
            <Button kind="light" title="Close" onPress={close} style={{ marginTop: 10 }} />
          </KeyScroll>
        </KeyboardRoom>
      </Modal>
    </>
  );
}
