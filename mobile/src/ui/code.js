// The delivery code: large, easy to send to the receiver. Only for goods going out and pickup & drop.
import React from 'react';
import { Share, View } from 'react-native';
import { Text } from './text';
import { Banner, Button, Card, H2, Muted, Screen } from './kit';
import { useApp } from '../context';

export function DeliveryCode({ code, number }) {
  if (!code) return null;
  return (
    <Card>
      <H2 style={{ textAlign: 'center' }}>Your delivery code</H2>
      {number ? <Muted style={{ textAlign: 'center' }}>{number}</Muted> : null}
      <View style={{ borderWidth: 2, borderStyle: 'dashed', borderColor: '#ea580c', backgroundColor: '#fff7ed', borderRadius: 18, paddingVertical: 18, marginVertical: 14 }}>
        <Text selectable accessibilityLabel={String(code).split('').join(' ')} style={{ fontSize: 52, lineHeight: 62, fontWeight: '700', letterSpacing: 10, textAlign: 'center', color: '#9a3412' }}>{code}</Text>
      </View>
      <Muted style={{ marginBottom: 12 }}>Send this code to the person who receives the goods. They tell it to the driver only after they have the goods. The driver cannot finish the delivery without it.</Muted>
      <Button kind="light" title="Send the code" onPress={() => { Share.share({ message: `KTM-WDC delivery ${number || ''}: give this code to the driver after you have the goods: ${code}` }); }} />
    </Card>
  );
}

/** The page right after an order is placed. */
export function DeliveryCodePage({ sent }) {
  const { pop } = useApp();
  return (
    <Screen>
      <Banner kind="ok">{sent.message}</Banner>
      <DeliveryCode code={sent.delivery_code} number={sent.order_number} />
      <Muted style={{ marginBottom: 12, textAlign: 'center' }}>You always find the code again under Freight.</Muted>
      <Button title="Done" onPress={pop} />
    </Screen>
  );
}
