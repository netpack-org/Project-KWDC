import path from 'node:path';
import { Router } from 'express';
import multer from 'multer';
import { db } from '../db/index.js';
import { uploadedMedia } from '../db/schema.js';
import { getUploadedMediaByIdDb } from '../db/queries.js';
import { ensureDatabaseSeeded } from '../db/seed.js';
import { requireUser, type AuthRequest } from '../middleware/auth.js';

const router = Router();

const MAX_UPLOAD_BYTES = 5 * 1024 * 1024; // 5 MB

const ALLOWED_IMAGE_MIMES = new Set([
  'image/jpeg',
  'image/jpg',
  'image/png',
  'image/webp',
  'image/gif',
]);

const ALLOWED_ALL_MIMES = new Set([
  ...ALLOWED_IMAGE_MIMES,
  'application/pdf',
  'video/mp4',
  'video/webm',
  'video/quicktime',
]);

const ALLOWED_EXTENSIONS = new Set([
  '.jpg',
  '.jpeg',
  '.png',
  '.webp',
  '.gif',
  '.pdf',
  '.mp4',
  '.webm',
  '.mov',
]);

function sanitizeFilename(rawName: string): string {
  const base = path.basename(String(rawName || 'upload.bin')).replace(/[^a-zA-Z0-9._-]/g, '_');
  return base.slice(0, 120) || 'upload.bin';
}

function normalizeMime(rawMime: string, filename: string): string {
  const mime = String(rawMime || '').split(';')[0].trim().toLowerCase();
  if (mime === 'image/jpg') return 'image/jpeg';
  if (mime && mime !== 'application/octet-stream') return mime;
  const ext = path.extname(filename).toLowerCase();
  const extMap: Record<string, string> = {
    '.jpg': 'image/jpeg',
    '.jpeg': 'image/jpeg',
    '.png': 'image/png',
    '.webp': 'image/webp',
    '.gif': 'image/gif',
    '.pdf': 'application/pdf',
    '.mp4': 'video/mp4',
    '.webm': 'video/webm',
    '.mov': 'video/quicktime',
  };
  return extMap[ext] || mime || 'application/octet-stream';
}

const upload = multer({
  storage: multer.memoryStorage(),
  limits: {
    fileSize: MAX_UPLOAD_BYTES,
    files: 1,
  },
});

router.get('/status', (_req, res) => {
  return res.json({
    cloud_enabled: true,
    configured: true,
    max_file_mb: 5,
    max_fallback_bytes: MAX_UPLOAD_BYTES,
    provider: 'Cloud SQL Media Store',
  });
});

router.post('/signed-url', requireUser, (req: AuthRequest, res) => {
  const p = req.body || {};
  const size = Number(p.file_size_bytes || 0);
  if (size > MAX_UPLOAD_BYTES) {
    return res.status(400).json({
      detail: 'File exceeds the 5 MB upload limit.',
    });
  }
  return res.json({
    direct_upload: false,
    fallback_endpoint: '/api/uploads/file',
    max_fallback_bytes: MAX_UPLOAD_BYTES,
    provider: 'Cloud SQL Media Store',
  });
});

router.post('/confirm', requireUser, (req: AuthRequest, res) => {
  const p = req.body || {};
  const url = String(p.cloud_url || '').trim();
  if (!url) {
    return res.status(400).json({ detail: 'Missing cloud_url for confirmation.' });
  }
  return res.json({ url, confirmed: true });
});

async function handleMultipartUpload(
  req: AuthRequest,
  res: Parameters<Parameters<typeof router.post>[1]>[1],
  imagesOnly: boolean
) {
  upload.single('file')(req, res, async (err: unknown) => {
    if (err) {
      if (err instanceof multer.MulterError && err.code === 'LIMIT_FILE_SIZE') {
        return res.status(400).json({ detail: 'File exceeds 5 MB upload limit.' });
      }
      const msg = err instanceof Error ? err.message : 'Upload parsing failed.';
      return res.status(400).json({ detail: msg });
    }
    const file = req.file;
    if (!file || !file.buffer || file.buffer.length === 0) {
      return res.status(400).json({ detail: 'No valid file provided.' });
    }
    if (file.size > MAX_UPLOAD_BYTES) {
      return res.status(400).json({ detail: 'File exceeds 5 MB upload limit.' });
    }

    const safeName = sanitizeFilename(file.originalname);
    const ext = path.extname(safeName).toLowerCase();
    const mime = normalizeMime(file.mimetype, safeName);
    const allowedSet = imagesOnly ? ALLOWED_IMAGE_MIMES : ALLOWED_ALL_MIMES;

    if (!allowedSet.has(mime) || (ext && !ALLOWED_EXTENSIONS.has(ext))) {
      return res.status(400).json({
        detail: imagesOnly
          ? 'Unsupported image type. Allowed: JPG, PNG, WEBP, GIF.'
          : 'Unsupported file type. Allowed: JPG, PNG, WEBP, GIF, PDF, MP4, WEBM, MOV.',
      });
    }

    try {
      await ensureDatabaseSeeded();
      const category = String(req.body?.category || 'GENERAL').slice(0, 64);
      const [inserted] = await db
        .insert(uploadedMedia)
        .values({
          uploaderId: req.user!.id,
          category,
          originalFilename: safeName,
          mimeType: mime,
          sizeBytes: file.size,
          dataBase64: file.buffer.toString('base64'),
        })
        .returning({
          id: uploadedMedia.id,
          mimeType: uploadedMedia.mimeType,
          sizeBytes: uploadedMedia.sizeBytes,
          originalFilename: uploadedMedia.originalFilename,
          category: uploadedMedia.category,
        });

      return res.json({
        id: inserted.id,
        url: `/api/uploads/media/${inserted.id}`,
        filename: inserted.originalFilename,
        mime_type: inserted.mimeType,
        size_bytes: inserted.sizeBytes,
        category: inserted.category,
      });
    } catch (dbErr: unknown) {
      const msg = dbErr instanceof Error ? dbErr.message : 'Failed to store uploaded media.';
      return res.status(500).json({ detail: msg });
    }
  });
}

router.post('/file', requireUser, (req: AuthRequest, res) => {
  void handleMultipartUpload(req, res, false);
});

router.post('/image', requireUser, (req: AuthRequest, res) => {
  void handleMultipartUpload(req, res, true);
});

router.post('/image-base64', requireUser, async (req: AuthRequest, res) => {
  try {
    await ensureDatabaseSeeded();
    const p = req.body || {};
    const rawInput = String(p.data_url || p.base64 || '').trim();
    if (!rawInput) {
      return res.status(400).json({ detail: 'Base64 image payload is required.' });
    }

    let mime = 'image/png';
    let b64Body = rawInput;
    const match = rawInput.match(/^data:([^;]+);base64,(.+)$/i);
    if (match) {
      mime = match[1].toLowerCase().trim();
      if (mime === 'image/jpg') mime = 'image/jpeg';
      b64Body = match[2];
    }

    if (!ALLOWED_IMAGE_MIMES.has(mime)) {
      return res.status(400).json({
        detail: 'Unsupported base64 image type. Allowed: JPG, PNG, WEBP, GIF.',
      });
    }

    const buf = Buffer.from(b64Body, 'base64');
    if (buf.length === 0 || buf.length > MAX_UPLOAD_BYTES) {
      return res.status(400).json({ detail: 'Image must be non-empty and under 5 MB.' });
    }

    const safeName = sanitizeFilename(String(p.filename || `capture.${mime.split('/')[1] || 'png'}`));
    const category = String(p.category || 'GENERAL').slice(0, 64);

    const [inserted] = await db
      .insert(uploadedMedia)
      .values({
        uploaderId: req.user!.id,
        category,
        originalFilename: safeName,
        mimeType: mime,
        sizeBytes: buf.length,
        dataBase64: buf.toString('base64'),
      })
      .returning({ id: uploadedMedia.id });

    return res.json({
      id: inserted.id,
      url: `/api/uploads/media/${inserted.id}`,
      filename: safeName,
      mime_type: mime,
      size_bytes: buf.length,
    });
  } catch (error: unknown) {
    const message = error instanceof Error ? error.message : 'Failed to store base64 image.';
    return res.status(500).json({ detail: message });
  }
});

router.get('/media/:id', async (req, res) => {
  try {
    const mediaId = Number(req.params.id);
    if (!Number.isInteger(mediaId) || mediaId <= 0) {
      return res.status(400).json({ detail: 'Invalid media ID.' });
    }
    const row = await getUploadedMediaByIdDb(mediaId);
    if (!row) {
      return res.status(404).json({ detail: 'Uploaded media not found.' });
    }
    const safeMime = ALLOWED_ALL_MIMES.has(row.mimeType)
      ? row.mimeType
      : 'application/octet-stream';
    const buf = Buffer.from(row.dataBase64, 'base64');
    const safeName = sanitizeFilename(row.originalFilename);

    res.setHeader('Content-Type', safeMime);
    res.setHeader('Content-Length', String(buf.length));
    res.setHeader('X-Content-Type-Options', 'nosniff');
    res.setHeader('Cache-Control', 'public, max-age=86400');
    if (safeMime === 'application/octet-stream') {
      res.setHeader('Content-Disposition', `attachment; filename="${safeName}"`);
    } else {
      res.setHeader('Content-Disposition', `inline; filename="${safeName}"`);
    }
    return res.send(buf);
  } catch (error: unknown) {
    const message = error instanceof Error ? error.message : 'Failed to serve media.';
    return res.status(500).json({ detail: message });
  }
});

export default router;
