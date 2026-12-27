// Loading like Facebook / eSewa: grey shapes of the page with a soft light moving over them (no spinner).
import React, { useEffect, useId, useRef, useState } from 'react';
import { Animated, Easing, Platform, StyleSheet, View } from 'react-native';
import Svg, { Defs, LinearGradient, Rect, Stop } from 'react-native-svg';
import { C, isDark } from './kit';

/** The light that moves over the shapes. */
function Shine({ width }) {
  const x = useRef(new Animated.Value(0)).current;
  const id = `s${useId().replace(/[^a-zA-Z0-9]/g, '')}`;
  useEffect(() => {
    const loop = Animated.loop(Animated.timing(x, { toValue: 1, duration: 1300, easing: Easing.linear, useNativeDriver: Platform.OS !== 'web' }));
    loop.start();
    return () => loop.stop();
  }, [x]);
  const color = isDark() ? '#0f172a' : '#ffffff';
  return (
    <Animated.View pointerEvents="none" style={[StyleSheet.absoluteFill, { width: 180, transform: [{ translateX: x.interpolate({ inputRange: [0, 1], outputRange: [-180, width] }) }] }]}>
      <Svg width="100%" height="100%">
        <Defs>
          <LinearGradient id={id} x1="0" y1="0" x2="1" y2="0">
            <Stop offset="0" stopColor={color} stopOpacity="0" /><Stop offset="0.5" stopColor={color} stopOpacity="0.6" /><Stop offset="1" stopColor={color} stopOpacity="0" />
          </LinearGradient>
        </Defs>
        <Rect width="100%" height="100%" fill={`url(#${id})`} />
      </Svg>
    </Animated.View>
  );
}

const Bone = ({ w = '100%', h = 13, r = 7, style }) => <View style={[{ width: w, height: h, borderRadius: r, backgroundColor: C.border }, style]} />;

function CardBones() {
  return (
    <View style={{ borderRadius: 22, borderWidth: 1, borderColor: C.border, backgroundColor: C.card, padding: 18, marginBottom: 14 }}>
      <View style={{ flexDirection: 'row', alignItems: 'center', gap: 14 }}>
        <Bone w={46} h={46} r={23} />
        <View style={{ flex: 1, gap: 9 }}><Bone w="62%" h={15} /><Bone w="40%" h={11} /></View>
      </View>
      <View style={{ flexDirection: 'row', justifyContent: 'space-between', marginTop: 18 }}><Bone w="30%" /><Bone w="24%" /></View>
      <View style={{ flexDirection: 'row', justifyContent: 'space-between', marginTop: 11 }}><Bone w="38%" /><Bone w="30%" /></View>
    </View>
  );
}

/** kind: 'list' (cards) or 'home' (big card, notices, tiles). */
export function Skeleton({ kind = 'list', rows = 3 }) {
  const [width, setWidth] = useState(380);
  return (
    <View onLayout={(e) => setWidth(e.nativeEvent.layout.width)} style={{ overflow: 'hidden' }} accessible accessibilityLabel="Loading" accessibilityState={{ busy: true }}>
      {kind === 'home' ? (
        <View>
          <Bone h={190} r={26} style={{ marginBottom: 24 }} />
          <Bone w="36%" h={18} style={{ marginBottom: 16 }} />
          <CardBones />
          <View style={{ flexDirection: 'row', gap: 12, marginTop: 8 }}>
            {[0, 1].map((i) => <View key={i} style={{ flex: 1 }}><Bone h={150} r={24} /></View>)}
          </View>
        </View>
      ) : Array.from({ length: rows }).map((_, i) => <CardBones key={i} />)}
      <Shine width={width} />
    </View>
  );
}
