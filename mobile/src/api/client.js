import { Platform } from 'react-native';
import AsyncStorage from '@react-native-async-storage/async-storage';
import { DEFAULT_API_URL, APP_VARIANT } from '../config';

// Separate storage keys per app so both apps can sit on one test phone.
const K = (name) => `kwdc_${APP_VARIANT}_${name}`;
const API_KEY = K('api_url');
const SESSION_KEY = K('session');
const LANG_KEY = K('lang');

let memo = { base: null, token: null };
let onUnauthorized = null;

export function setUnauthorizedHandler(fn) {
  onUnauthorized = fn;
}

export function normalizeBaseUrl(raw) {
  let u = (raw || '').trim();
  if (!u) return '';
  if (!/^https?:\/\//i.test(u)) u = 'https://' + u;
  const m = u.match(/^(https?:\/\/[^/?#]+)/i);
  return m ? m[1] : u.replace(/\/+$/, '');
}

export async function getApiBaseUrl() {
  if (memo.base) return memo.base;
  const saved = await AsyncStorage.getItem(API_KEY);
  memo.base = normalizeBaseUrl(saved || DEFAULT_API_URL);
  return memo.base;
}

/** Advanced: point the app at another server (e.g. a laptop on the same Wi-Fi). Empty = default. */
export async function setApiBaseUrl(url) {
  const clean = normalizeBaseUrl(url);
  if (clean) await AsyncStorage.setItem(API_KEY, clean);
  else await AsyncStorage.removeItem(API_KEY);
  memo.base = clean || normalizeBaseUrl(DEFAULT_API_URL);
  SAVED.clear();
  return memo.base;
}

/** session = { token, kind: 'user'|'driver'|'operator', user: {...} } */
export async function saveSession(session) {
  memo.token = session.token;
  await AsyncStorage.setItem(SESSION_KEY, JSON.stringify(session));
}

export async function loadSession() {
  try {
    const raw = await AsyncStorage.getItem(SESSION_KEY);
    if (!raw) return null;
    const s = JSON.parse(raw);
    memo.token = s.token;
    return s;
  } catch {
    return null;
  }
}

export async function clearSession() {
  memo.token = null;
  SAVED.clear();
  await AsyncStorage.removeItem(SESSION_KEY);
}

export async function getLang() {
  return (await AsyncStorage.getItem(LANG_KEY)) || 'en';
}

export async function setLangStored(lang) {
  await AsyncStorage.setItem(LANG_KEY, lang);
}

function toQuery(params) {
  if (!params) return '';
  const parts = Object.entries(params)
    .filter(([, v]) => v !== undefined && v !== null && v !== '')
    .map(([k, v]) => `${encodeURIComponent(k)}=${encodeURIComponent(String(v))}`);
  return parts.length ? `?${parts.join('&')}` : '';
}

function errorText(data, status) {
  const d = data && data.detail;
  if (typeof d === 'string') return d;
  if (Array.isArray(d)) {
    return d.map((e) => {
      const field = Array.isArray(e.loc) ? e.loc[e.loc.length - 1] : '';
      return field ? `${field}: ${e.msg}` : e.msg;
    }).join('\n');
  }
  if (status === 429) return 'Too many attempts. Please wait 15 minutes and try again.';
  return `Server error (${status}). Please try again.`;
}

/**
 * api('/api/x', { method, body, query, auth }) -> parsed JSON. Throws Error(message) on failure.
 */
export async function api(path, { method = 'GET', body, query, auth = true, timeoutMs = 30000 } = {}) {
  const base = await getApiBaseUrl();
  const headers = { Accept: 'application/json' };
  if (body !== undefined) headers['Content-Type'] = 'application/json';
  if (auth && memo.token) headers.Authorization = `Bearer ${memo.token}`;
  const controller = typeof AbortController !== 'undefined' ? new AbortController() : null;
  const timer = controller ? setTimeout(() => controller.abort(), timeoutMs) : null;
  let res;
  try {
    res = await fetch(`${base}${path}${toQuery(query)}`, {
      method,
      headers,
      body: body !== undefined ? JSON.stringify(body) : undefined,
      signal: controller ? controller.signal : undefined,
    });
  } catch (e) {
    const err = new Error('No internet connection, or the KTM-WDC server did not answer. Please try again.');
    err.network = true;
    throw err;
  } finally {
    if (timer) clearTimeout(timer);
  }
  const text = await res.text();
  let data = null;
  try {
    data = text ? JSON.parse(text) : {};
  } catch {
    data = { detail: text };
  }
  if (!res.ok) {
    if (res.status === 401 && auth && memo.token && onUnauthorized) onUnauthorized();
    const err = new Error(errorText(data, res.status));
    err.status = res.status;
    err.data = data;
    throw err;
  }
  return data;
}

// The last answer of every page that was read, kept in memory only, so a page opened again shows at once
// while a fresh copy is fetched. Forgotten after 10 minutes and at sign-out.
const SAVED = new Map();
const KEEP_MS = 10 * 60 * 1000;
let reading = null;

export function get(path, query) {
  const key = path + toQuery(query);
  if (reading) reading.push(key);
  const token = memo.token;
  return api(path, { query }).then((d) => { if (token === memo.token) SAVED.set(key, { d, at: Date.now() }); return d; });
}

/** Runs fn and tells which addresses it read: { job, keys }. */
export function watchReads(fn) {
  const before = reading;
  const keys = [];
  reading = keys;
  try { return { job: fn(), keys }; } finally { reading = before; }
}

export function lastAnswer(key) {
  const s = SAVED.get(key);
  return s && Date.now() - s.at < KEEP_MS ? s.d : undefined;
}

export const post = (path, body, query) => api(path, { method: 'POST', body: body === undefined ? {} : body, query });
export const put = (path, body, query) => api(path, { method: 'PUT', body: body === undefined ? {} : body, query });
export const del = (path, query) => api(path, { method: 'DELETE', query });

/** Uploads a base64 image (from expo-image-picker) and returns its link. */
export async function uploadImageBase64(base64, { filename = 'photo.jpg', mimeType = 'image/jpeg', category = 'GENERAL' } = {}) {
  const res = await api('/api/uploads/image-base64', {
    method: 'POST',
    body: { filename, content_type: mimeType, category, data_base64: base64 },
    timeoutMs: 60000,
  });
  return res.url;
}

/** Sends a file of the phone to a ready-made upload address (no KTM-WDC sign-in is sent there). onUp(percent). */
export async function putFile(address, uri, type, onUp) {
  const body = Platform.OS === 'web' ? await (await fetch(uri)).blob() : { uri, type, name: 'file' };
  return new Promise((resolve, reject) => {
    const x = new XMLHttpRequest();
    x.open('PUT', address);
    x.setRequestHeader('Content-Type', type);
    if (x.upload && onUp) x.upload.onprogress = (e) => { if (e.total) onUp(Math.min(99, Math.round((100 * e.loaded) / e.total))); };
    x.onload = () => (x.status >= 200 && x.status < 300 ? resolve() : reject(new Error(`The upload did not finish (${x.status}). Please try again.`)));
    x.onerror = () => reject(new Error('The upload stopped. Check your internet and try again.'));
    x.send(body);
  });
}

/** Absolute link for a server path like /api/uploads/media/12 (for <Image source>). */
export function absoluteUrl(url) {
  if (!url) return null;
  if (/^https?:\/\//i.test(url)) return url;
  return `${memo.base || normalizeBaseUrl(DEFAULT_API_URL)}${url.startsWith('/') ? '' : '/'}${url}`;
}

export function authToken() {
  return memo.token;
}
