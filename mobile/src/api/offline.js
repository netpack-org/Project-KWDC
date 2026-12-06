// Offline gate mode for the warehouse in-charge.
// - Lists (gate passes, sites) are saved on the phone so they still show without internet.
// - Approve / reject, walk-in passes and sticker scans done offline wait in a queue
//   and are sent to /api/incharge/offline-sync when the signal comes back.
import { useEffect, useState } from 'react';
import AsyncStorage from '@react-native-async-storage/async-storage';
import { APP_VARIANT } from '../config';
import { post } from './client';

const K = (name) => `kwdc_${APP_VARIANT}_offline_${name}`;
const QUEUE = K('queue');
const listeners = new Set();
let flushing = false;

function emit(q) { listeners.forEach((fn) => fn(q)); }

export async function getQueue() {
  try { return JSON.parse((await AsyncStorage.getItem(QUEUE)) || '[]'); } catch { return []; }
}

async function saveQueue(q) {
  await AsyncStorage.setItem(QUEUE, JSON.stringify(q));
  emit(q);
}

function nowText() {
  const d = new Date();
  const p = (n) => String(n).padStart(2, '0');
  return `${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())} ${p(d.getHours())}:${p(d.getMinutes())}`;
}

/** Adds a gate action to the queue. type: gate_decision | walk_in | unit_scan */
export async function queueAction(type, payload, label) {
  const q = await getQueue();
  const ref = `${APP_VARIANT}-${Date.now()}-${Math.random().toString(36).slice(2, 8)}`;
  q.push({ ref, type, payload, label: label || type, at: nowText() });
  await saveQueue(q);
  return ref;
}

/**
 * Sends everything waiting. Returns { sent, failed: [{label, message}] } or null if still offline.
 * Actions the server refused (e.g. client cancelled the pass meanwhile) are removed and reported.
 */
export async function flushQueue() {
  if (flushing) return null;
  const q = await getQueue();
  if (!q.length) return { sent: 0, failed: [] };
  flushing = true;
  try {
    const r = await post('/api/incharge/offline-sync', { actions: q.map(({ ref, type, payload, at }) => ({ ref, type, payload, at })) });
    const byRef = {};
    (r.results || []).forEach((x) => { byRef[x.ref] = x; });
    const failed = q.filter((a) => byRef[a.ref] && !byRef[a.ref].ok).map((a) => ({ label: a.label, message: byRef[a.ref].message }));
    const left = (await getQueue()).filter((a) => !byRef[a.ref]);
    await saveQueue(left);
    return { sent: q.length - left.length, failed };
  } catch (e) {
    if (e.network) return null;
    throw e;
  } finally {
    flushing = false;
  }
}

/** Number of actions waiting, kept up to date. */
export function useQueueCount() {
  const [n, setN] = useState(0);
  useEffect(() => {
    let alive = true;
    getQueue().then((q) => alive && setN(q.length));
    const fn = (q) => setN(q.length);
    listeners.add(fn);
    return () => { alive = false; listeners.delete(fn); };
  }, []);
  return n;
}

/** Loads from the server and saves a copy; without internet returns the saved copy (marked offline). */
export async function cachedGet(getter, key) {
  try {
    const data = await getter();
    AsyncStorage.setItem(K(`cache_${key}`), JSON.stringify({ at: nowText(), data })).catch(() => {});
    return data;
  } catch (e) {
    if (!e.network) throw e;
    const raw = await AsyncStorage.getItem(K(`cache_${key}`));
    if (!raw) throw e;
    const saved = JSON.parse(raw);
    const data = saved.data;
    if (data && typeof data === 'object') Object.defineProperty(data, '_offlineAt', { value: saved.at, enumerable: false });
    return data;
  }
}

/**
 * Runs an online action; if there is no internet, queues it instead.
 * Returns { online: true, result } or { online: false }.
 */
export async function doOrQueue(fn, type, payload, label) {
  try {
    return { online: true, result: await fn() };
  } catch (e) {
    if (!e.network) throw e;
    await queueAction(type, payload, label);
    return { online: false };
  }
}
