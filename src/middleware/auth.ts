import type { Request, Response, NextFunction } from 'express';
import type { DecodedIdToken } from 'firebase-admin/auth';
import jwt from 'jsonwebtoken';
import { config } from '../config.js';
import { adminAuth } from '../lib/firebase-admin.js';
import { findUserByIdDb, getOrCreateUser, type DbUser } from '../db/users.js';
import { ensureDatabaseSeeded } from '../db/seed.js';

export type UserRole =
  | 'property_owner'
  | 'commercial_client'
  | 'fleet_partner'
  | 'warehouse_incharge'
  | 'equipment_owner'
  | 'security_agency'
  | 'superadmin';

export interface AuthRequest extends Request {
  user?: DbUser;
  firebaseUser?: DecodedIdToken;
}

export function createAccessToken(user: DbUser): string {
  return jwt.sign(
    {
      sub: String(user.id),
      uid: user.uid,
      email: user.email,
      role: user.role,
      full_name: user.fullName,
      company_name: user.companyName,
      phone_number: user.phoneNumber,
      operating_location: user.operatingLocation,
      fleet_operator_type: user.fleetOperatorType,
    },
    config.SECRET_KEY,
    { expiresIn: config.ACCESS_TOKEN_EXPIRE_MINUTES * 60 }
  );
}

function isRequestHttps(req: Request): boolean {
  const protoHeader = String(req.headers['x-forwarded-proto'] || '').split(',')[0].trim().toLowerCase();
  return req.secure || protoHeader === 'https';
}

export function setSessionCookie(req: Request, res: Response, token: string): void {
  const maxAgeMs = config.ACCESS_TOKEN_EXPIRE_MINUTES * 60_000;
  const maxAgeSec = Math.max(60, Math.floor(maxAgeMs / 1000));
  const value = encodeURIComponent(`Bearer ${token}`);
  if (isRequestHttps(req)) {
    res.append(
      'Set-Cookie',
      `access_token=${value}; Path=/; Max-Age=${maxAgeSec}; HttpOnly; Secure; SameSite=None; Partitioned`
    );
  } else {
    res.cookie('access_token', `Bearer ${token}`, {
      httpOnly: true,
      maxAge: maxAgeMs,
      sameSite: 'lax',
      path: '/',
    });
  }
}

export function clearSessionCookie(req: Request, res: Response): void {
  if (isRequestHttps(req)) {
    res.append(
      'Set-Cookie',
      'access_token=; Path=/; Max-Age=0; HttpOnly; Secure; SameSite=None; Partitioned'
    );
  } else {
    res.clearCookie('access_token', { path: '/', httpOnly: true, sameSite: 'lax' });
  }
}

function extractToken(req: Request): { token: string | null; viaCookie: boolean } {
  const authHeader = req.headers.authorization;
  if (authHeader && authHeader.toLowerCase().startsWith('bearer ')) {
    const candidate = authHeader.slice(7).trim();
    if (candidate && candidate !== 'null' && candidate !== 'undefined') {
      return { token: candidate, viaCookie: false };
    }
  }
  const cookieToken = req.cookies?.access_token;
  if (typeof cookieToken === 'string' && cookieToken.length > 0) {
    const clean = cookieToken.startsWith('Bearer ') ? cookieToken.slice(7).trim() : cookieToken.trim();
    if (clean && clean !== 'null' && clean !== 'undefined') {
      return { token: clean, viaCookie: true };
    }
  }
  return { token: null, viaCookie: false };
}

function isCookieCsrfSafe(req: Request): boolean {
  const mutating = ['POST', 'PUT', 'PATCH', 'DELETE'].includes(req.method.toUpperCase());
  if (!mutating) return true;
  if (req.headers['x-requested-with']) return true;
  const secFetchSite = String(req.headers['sec-fetch-site'] || '').toLowerCase();
  if (secFetchSite === 'same-origin') return true;
  const reqHost = String(req.headers['x-forwarded-host'] || req.headers.host || '')
    .split(',')[0]
    .trim()
    .toLowerCase();
  const originHeader = String(req.headers.origin || req.headers.referer || '').trim();
  if (!originHeader || !reqHost) return false;
  try {
    const parsed = new URL(originHeader);
    return parsed.host.toLowerCase() === reqHost;
  } catch {
    return false;
  }
}

export async function verifyAuthToken(token: string): Promise<{
  user?: DbUser;
  firebaseUser?: DecodedIdToken;
}> {
  if (!token || token === 'null' || token === 'undefined') {
    return {};
  }

  // 1. KTM-WDC signed session JWT (cheap, local verification)
  let payload: { sub?: string } | null = null;
  try {
    payload = jwt.verify(token, config.SECRET_KEY) as { sub?: string };
  } catch {
    payload = null;
  }
  if (payload?.sub) {
    await ensureDatabaseSeeded();
    const dbUser = await findUserByIdDb(Number(payload.sub));
    if (dbUser && dbUser.isActive) {
      return { user: dbUser };
    }
    return {};
  }

  // 2. Firebase ID token
  try {
    const decodedToken = await adminAuth.verifyIdToken(token);
    await ensureDatabaseSeeded();
    const email = decodedToken.email || `${decodedToken.uid}@firebase.local`;
    const dbUser = await getOrCreateUser(decodedToken.uid, email, decodedToken.name);
    if (dbUser.isActive) {
      return { user: dbUser, firebaseUser: decodedToken };
    }
  } catch {
    // invalid token
  }
  return {};
}

export async function optionalAuth(req: AuthRequest, _res: Response, next: NextFunction) {
  const { token, viaCookie } = extractToken(req);
  if (token && (!viaCookie || isCookieCsrfSafe(req))) {
    try {
      const resolved = await verifyAuthToken(token);
      if (resolved.user) req.user = resolved.user;
      if (resolved.firebaseUser) req.firebaseUser = resolved.firebaseUser;
    } catch {
      // keep unauthenticated on optional endpoints
    }
  }
  next();
}

export async function requireAuth(req: AuthRequest, res: Response, next: NextFunction) {
  const { token, viaCookie } = extractToken(req);
  if (!token) {
    return res.status(401).json({ detail: 'Authentication required. Please sign in.' });
  }
  if (viaCookie && !isCookieCsrfSafe(req)) {
    return res.status(403).json({ detail: 'Cross-site cookie mutation blocked.' });
  }
  try {
    const resolved = await verifyAuthToken(token);
    if (!resolved.user) {
      return res.status(401).json({ detail: 'Invalid or inactive session.' });
    }
    req.user = resolved.user;
    if (resolved.firebaseUser) req.firebaseUser = resolved.firebaseUser;
    next();
  } catch (error) {
    console.error('Error verifying authentication token:', error);
    return res.status(401).json({ detail: 'Session expired or invalid token.' });
  }
}

export const requireUser = requireAuth;

export function requireRoles(roles: UserRole[]) {
  return async (req: AuthRequest, res: Response, next: NextFunction) => {
    await requireUser(req, res, () => {
      if (!req.user || !roles.includes(req.user.role as UserRole)) {
        return res.status(403).json({ detail: 'Insufficient permissions for this operation.' });
      }
      next();
    });
  };
}
