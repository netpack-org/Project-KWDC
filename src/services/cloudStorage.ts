import crypto from 'node:crypto';

/**
 * Supabase Storage (direct browser/mobile uploads via signed PUT URLs).
 * Large videos/PDFs bypass Vercel's ~4.5 MB request body limit by uploading straight to storage.
 * Enabled when SUPABASE_URL + SUPABASE_SERVICE_ROLE_KEY are set; otherwise callers fall back to
 * the Postgres media store (/api/uploads/file).
 */
const SUPABASE_URL = (process.env.SUPABASE_URL || '').trim().replace(/\/+$/, '');
const SUPABASE_KEY = (process.env.SUPABASE_SERVICE_ROLE_KEY || '').trim();
export const STORAGE_BUCKET = (process.env.SUPABASE_STORAGE_BUCKET || 'kwdc-media').trim();
export const MAX_CLOUD_UPLOAD_MB = Number(process.env.MAX_CLOUD_UPLOAD_MB || 50);

export function isCloudStorageEnabled(): boolean {
  return Boolean(SUPABASE_URL && SUPABASE_KEY);
}

function headers(contentType?: string): Record<string, string> {
  const h: Record<string, string> = { apikey: SUPABASE_KEY };
  // Legacy service_role keys are JWTs and need Bearer; new sb_secret_ keys must not be sent as Bearer.
  if (!SUPABASE_KEY.startsWith('sb_secret_')) h.Authorization = `Bearer ${SUPABASE_KEY}`;
  if (contentType) h['Content-Type'] = contentType;
  return h;
}

let bucketChecked = false;
async function ensureBucket(): Promise<void> {
  if (bucketChecked) return;
  try {
    const r = await fetch(`${SUPABASE_URL}/storage/v1/bucket/${STORAGE_BUCKET}`, { headers: headers() });
    if (r.status === 404 || r.status === 400) {
      await fetch(`${SUPABASE_URL}/storage/v1/bucket`, {
        method: 'POST',
        headers: headers('application/json'),
        body: JSON.stringify({
          id: STORAGE_BUCKET,
          name: STORAGE_BUCKET,
          public: true,
          file_size_limit: MAX_CLOUD_UPLOAD_MB * 1024 * 1024,
        }),
      });
    }
    bucketChecked = true;
  } catch (err) {
    console.error('Supabase bucket check failed:', err);
  }
}

const ALLOWED_EXT = new Set([
  'jpg', 'jpeg', 'png', 'webp', 'gif', 'mp4', 'mov', 'webm', 'pdf', 'csv', 'xls', 'xlsx', 'doc', 'docx',
]);

export function isAllowedUpload(contentType: string, filename: string): boolean {
  const ct = String(contentType || '').split(';')[0].trim().toLowerCase();
  if (ct.startsWith('image/') || ct.startsWith('video/') || ct === 'application/pdf') return true;
  const ext = String(filename || '').toLowerCase().split('.').pop() || '';
  return ALLOWED_EXT.has(ext);
}

function safeName(name: string): string {
  return (String(name || 'file.bin').replace(/[^A-Za-z0-9._-]+/g, '_').slice(0, 120)) || 'file.bin';
}

export function publicObjectUrl(storagePath: string): string {
  return `${SUPABASE_URL}/storage/v1/object/public/${STORAGE_BUCKET}/${storagePath
    .split('/')
    .map(encodeURIComponent)
    .join('/')}`;
}

/** True only for public URLs inside our own bucket (prevents registering arbitrary links). */
export function isOwnBucketUrl(url: string): boolean {
  return isCloudStorageEnabled() && url.startsWith(`${SUPABASE_URL}/storage/v1/object/public/${STORAGE_BUCKET}/`);
}

export async function createSignedUploadUrl(filename: string, contentType: string, category: string) {
  await ensureBucket();
  const cat = String(category || 'general').toLowerCase().replace(/[^a-z0-9_-]+/g, '_').replace(/^_+|_+$/g, '') || 'general';
  const storagePath = `${cat}/${crypto.randomBytes(6).toString('hex')}_${safeName(filename)}`;
  const encoded = storagePath.split('/').map(encodeURIComponent).join('/');
  const r = await fetch(`${SUPABASE_URL}/storage/v1/object/upload/sign/${STORAGE_BUCKET}/${encoded}`, {
    method: 'POST',
    headers: headers('application/json'),
    body: '{}',
  });
  if (!r.ok) {
    throw new Error(`Supabase signed URL error (${r.status}): ${(await r.text()).slice(0, 200)}`);
  }
  const data = (await r.json()) as { url?: string; token?: string };
  const rel = data.url || '';
  let uploadUrl: string;
  if (rel.startsWith('http')) uploadUrl = rel;
  else if (rel.startsWith('/storage/v1')) uploadUrl = `${SUPABASE_URL}${rel}`;
  else if (rel.startsWith('/')) uploadUrl = `${SUPABASE_URL}/storage/v1${rel}`;
  else uploadUrl = `${SUPABASE_URL}/storage/v1/object/upload/sign/${STORAGE_BUCKET}/${encoded}?token=${data.token || ''}`;

  return {
    provider: 'SUPABASE_STORAGE',
    direct_upload: true,
    method: 'PUT',
    upload_url: uploadUrl,
    storage_path: storagePath,
    cloud_url: publicObjectUrl(storagePath),
    content_type: contentType,
  };
}
