import crypto from 'node:crypto';
import { Router } from 'express';
import bcrypt from 'bcryptjs';
import { eq } from 'drizzle-orm';
import { config } from '../config.js';
import { db } from '../db/index.js';
import { users } from '../db/schema.js';
import { ensureDatabaseSeeded } from '../db/seed.js';
import {
  findUserByEmailDb,
  findUserByPhoneDb,
  getOrCreateUser,
  type DbUser,
} from '../db/users.js';
import { adminAuth } from '../lib/firebase-admin.js';
import {
  clearSessionCookie,
  createAccessToken,
  requireUser,
  setSessionCookie,
  type AuthRequest,
  type UserRole,
} from '../middleware/auth.js';
import { sendOtpEmail } from '../services/emailService.js';

const router = Router();

function tokenPayload(user: DbUser, token: string) {
  return {
    access_token: token,
    token_type: 'bearer',
    user_role: user.role,
    full_name: user.fullName,
    email: user.email,
    user_id: user.id,
    uid: user.uid,
    is_verified: user.isVerified,
    kyc_status: user.kycStatus,
    fleet_operator_type: user.fleetOperatorType,
  };
}

function publicProfilePayload(user: DbUser) {
  return {
    user_role: user.role,
    full_name: user.fullName,
    email: user.email,
    user_id: user.id,
    uid: user.uid,
    is_verified: user.isVerified,
    kyc_status: user.kycStatus,
    fleet_operator_type: user.fleetOperatorType,
  };
}

router.post('/firebase-session', async (req, res) => {
  try {
    const authHeader = req.headers.authorization;
    const rawToken =
      (authHeader && authHeader.toLowerCase().startsWith('bearer ')
        ? authHeader.slice(7).trim()
        : null) || String(req.body?.id_token || '').trim();

    if (!rawToken) {
      return res.status(401).json({ detail: 'Missing Firebase ID token.' });
    }

    const decoded = await adminAuth.verifyIdToken(rawToken);
    await ensureDatabaseSeeded();
    const email = decoded.email || `${decoded.uid}@firebase.local`;
    let dbUser = await getOrCreateUser(decoded.uid, email, decoded.name);

    const requestedRole = String(req.body?.role || '').trim();
    const allowedSelfRoles = new Set([
      'property_owner',
      'commercial_client',
      'fleet_partner',
      'equipment_owner',
      'security_agency',
    ]);
    if (requestedRole && allowedSelfRoles.has(requestedRole) && dbUser.role === 'commercial_client') {
      const updated = await db
        .update(users)
        .set({ role: requestedRole })
        .where(eq(users.id, dbUser.id))
        .returning();
      dbUser = updated[0];
    }

    const sessionToken = createAccessToken(dbUser);
    setSessionCookie(req, res, sessionToken);

    return res.json(publicProfilePayload(dbUser));
  } catch (error) {
    console.error('Firebase session verification failed:', error);
    return res.status(401).json({ detail: 'Invalid or expired Firebase ID token.' });
  }
});

router.post('/register', async (req, res) => {
  try {
    await ensureDatabaseSeeded();
    const {
      role,
      full_name,
      company_name,
      email,
      phone_number,
      operating_location,
      password,
      confirm_password,
    } = req.body || {};

    if (!email || !password || !full_name || !phone_number) {
      return res.status(400).json({ detail: 'Full name, email, phone number, and password are required.' });
    }
    if (String(password).length < 6) {
      return res.status(400).json({ detail: 'Password must be at least 6 characters long.' });
    }
    if (confirm_password && password !== confirm_password) {
      return res.status(400).json({ detail: 'Password and Confirm Password do not match.' });
    }
    const userRole = (role || 'commercial_client') as UserRole;
    if (userRole === 'warehouse_incharge' || userRole === 'superadmin') {
      return res.status(403).json({
        detail: 'Warehouse Incharge accounts cannot be self-registered. They are provisioned by SuperAdmin.',
      });
    }

    const cleanEmail = String(email).trim().toLowerCase();
    const cleanPhone = String(phone_number).trim();

    if (await findUserByEmailDb(cleanEmail)) {
      return res.status(400).json({ detail: 'An account with this email address already exists. Please sign in.' });
    }
    if (await findUserByPhoneDb(cleanPhone)) {
      return res.status(400).json({ detail: 'An account with this contact number already exists.' });
    }

    const otpCode = String(Math.floor(100000 + Math.random() * 900000));
    const uid = `local-${crypto.randomUUID()}`;
    const inserted = await db
      .insert(users)
      .values({
        uid,
        email: cleanEmail,
        phoneNumber: cleanPhone,
        fullName: String(full_name).trim(),
        companyName: String(company_name || full_name).trim(),
        operatingLocation: String(operating_location || 'Kathmandu Valley').trim(),
        hashedPassword: bcrypt.hashSync(String(password), 8),
        role: userRole,
        fleetOperatorType: userRole === 'fleet_partner' ? null : 'COMMERCIAL_3PL',
        equipmentOperatorType: null,
        isActive: true,
        isVerified: false,
        otpCode,
        otpExpiresAt: Date.now() + 15 * 60_000,
        kycStatus: 'PENDING_SUBMISSION',
      })
      .returning();

    const newUser = inserted[0];
    const emailResult = await sendOtpEmail({
      toEmail: newUser.email,
      toName: newUser.fullName,
      otpCode,
      purpose: 'VERIFY_ACCOUNT',
    });

    return res.json({
      message: emailResult.dispatched
        ? `Welcome to KTM-WDC! A 6-digit verification code has been emailed to ${newUser.email}.`
        : `Account created for ${newUser.email}. Email delivery status: ${emailResult.error || 'Pending configuration'}`,
      email: newUser.email,
      email_dispatched: emailResult.dispatched,
      email_provider: emailResult.provider,
      email_error: emailResult.error || null,
      sms_dispatched: false,
      sms_provider: 'DEV_OUTBOX',
      role: newUser.role,
    });
  } catch (error: unknown) {
    const message = error instanceof Error ? error.message : 'Registration failed.';
    return res.status(500).json({ detail: message });
  }
});

router.post('/resend-otp', async (req, res) => {
  try {
    await ensureDatabaseSeeded();
    const email = String(req.body?.email || '').trim().toLowerCase();
    const user = await findUserByEmailDb(email);
    if (!user) {
      return res.status(404).json({ detail: 'Account not found.' });
    }
    const otpCode = String(Math.floor(100000 + Math.random() * 900000));
    await db
      .update(users)
      .set({ otpCode, otpExpiresAt: Date.now() + 15 * 60_000 })
      .where(eq(users.id, user.id));

    const emailResult = await sendOtpEmail({
      toEmail: user.email,
      toName: user.fullName,
      otpCode,
      purpose: 'VERIFY_ACCOUNT',
    });

    return res.json({
      message: emailResult.dispatched
        ? `A new 6-digit verification code has been emailed to ${user.email}.`
        : `Generated new OTP for ${user.email}, but Brevo delivery failed: ${emailResult.error}`,
      email_dispatched: emailResult.dispatched,
      email_provider: emailResult.provider,
      email_error: emailResult.error || null,
      sms_provider: 'DEV_OUTBOX',
    });
  } catch (error: unknown) {
    const message = error instanceof Error ? error.message : 'Unable to resend OTP.';
    return res.status(500).json({ detail: message });
  }
});

router.post('/verify-otp', async (req, res) => {
  try {
    await ensureDatabaseSeeded();
    const email = String(req.body?.email || '').trim().toLowerCase();
    const otpCode = String(req.body?.otp_code || '').trim();
    const user = await findUserByEmailDb(email);
    if (!user) {
      return res.status(404).json({ detail: 'User account not found.' });
    }
    const demoBypass = config.ALLOW_DEMO_SHORTCUTS && otpCode === '123456';
    if (!user.isVerified && !demoBypass) {
      if (!user.otpCode || user.otpCode !== otpCode) {
        return res.status(400).json({ detail: 'Invalid OTP verification code. Please check your email or SMS.' });
      }
      if (!user.otpExpiresAt || Date.now() > user.otpExpiresAt) {
        return res.status(400).json({ detail: 'Verification code has expired. Please request a new OTP.' });
      }
    }
    const updated = await db
      .update(users)
      .set({ isVerified: true, otpCode: null, otpExpiresAt: null })
      .where(eq(users.id, user.id))
      .returning();

    const verifiedUser = updated[0];
    const token = createAccessToken(verifiedUser);
    setSessionCookie(req, res, token);
    return res.json(tokenPayload(verifiedUser, token));
  } catch (error: unknown) {
    const message = error instanceof Error ? error.message : 'Verification failed.';
    return res.status(500).json({ detail: message });
  }
});

router.post('/login', async (req, res) => {
  try {
    await ensureDatabaseSeeded();
    const email = String(req.body?.email || '').trim().toLowerCase();
    const password = String(req.body?.password || '');
    const user = await findUserByEmailDb(email);
    if (!user || !user.hashedPassword || !bcrypt.compareSync(password, user.hashedPassword)) {
      return res.status(401).json({ detail: 'Invalid email address or password.' });
    }
    const token = createAccessToken(user);
    setSessionCookie(req, res, token);
    return res.json(tokenPayload(user, token));
  } catch (error: unknown) {
    const message = error instanceof Error ? error.message : 'Login failed.';
    return res.status(500).json({ detail: message });
  }
});

router.get('/me', requireUser, (req: AuthRequest, res) => {
  const u = req.user!;
  return res.json({
    id: u.id,
    user_id: u.id,
    uid: u.uid,
    email: u.email,
    full_name: u.fullName,
    company_name: u.companyName,
    operating_location: u.operatingLocation,
    phone_number: u.phoneNumber,
    role: u.role,
    user_role: u.role,
    fleet_operator_type: u.fleetOperatorType,
    is_verified: u.isVerified,
    kyc_status: u.kycStatus,
  });
});

router.post('/logout', (req, res) => {
  clearSessionCookie(req, res);
  return res.json({ message: 'Logged out successfully.' });
});

router.post('/forgot-password', async (req, res) => {
  try {
    await ensureDatabaseSeeded();
    const email = String(req.body?.email || '').trim().toLowerCase();
    const user = await findUserByEmailDb(email);
    if (!user) {
      return res.status(404).json({ detail: 'No account registered under that email address.' });
    }
    const otpCode = String(Math.floor(100000 + Math.random() * 900000));
    await db
      .update(users)
      .set({ otpCode, otpExpiresAt: Date.now() + 15 * 60_000 })
      .where(eq(users.id, user.id));

    const emailResult = await sendOtpEmail({
      toEmail: user.email,
      toName: user.fullName,
      otpCode,
      purpose: 'RESET_PASSWORD',
    });

    return res.json({
      message: emailResult.dispatched
        ? `Password reset code emailed to ${user.email}.`
        : `Password reset OTP generated, but email delivery failed: ${emailResult.error}`,
      email_dispatched: emailResult.dispatched,
      email_provider: emailResult.provider,
      email_error: emailResult.error || null,
      sms_dispatched: false,
      sms_provider: 'DEV_OUTBOX',
    });
  } catch (error: unknown) {
    const message = error instanceof Error ? error.message : 'Failed to dispatch password reset code.';
    return res.status(500).json({ detail: message });
  }
});

router.post('/reset-password', async (req, res) => {
  try {
    await ensureDatabaseSeeded();
    const { email, otp_code, new_password, confirm_password } = req.body || {};
    const cleanNewPw = String(new_password || '');
    if (cleanNewPw.length < 6) {
      return res.status(400).json({ detail: 'New password must be at least 6 characters long.' });
    }
    if (confirm_password && cleanNewPw !== String(confirm_password)) {
      return res.status(400).json({ detail: 'Passwords do not match.' });
    }
    const user = await findUserByEmailDb(String(email || '').trim().toLowerCase());
    if (!user) {
      return res.status(404).json({ detail: 'Account not found.' });
    }
    const demoBypass = config.ALLOW_DEMO_SHORTCUTS && String(otp_code) === '123456';
    if (!demoBypass) {
      if (!user.otpCode || user.otpCode !== String(otp_code || '').trim()) {
        return res.status(400).json({ detail: 'Invalid password reset OTP code.' });
      }
      if (!user.otpExpiresAt || Date.now() > user.otpExpiresAt) {
        return res.status(400).json({ detail: 'Password reset OTP code has expired. Please request a new code.' });
      }
    }
    await db
      .update(users)
      .set({
        hashedPassword: bcrypt.hashSync(cleanNewPw, 8),
        otpCode: null,
        otpExpiresAt: null,
        isVerified: true,
      })
      .where(eq(users.id, user.id));

    return res.json({ message: 'Password updated successfully. You may now sign in.' });
  } catch (error: unknown) {
    const message = error instanceof Error ? error.message : 'Password reset failed.';
    return res.status(500).json({ detail: message });
  }
});

router.get('/kyc-profile', requireUser, (req: AuthRequest, res) => {
  const u = req.user!;
  return res.json({
    user_id: u.id,
    full_name: u.fullName,
    role: u.role,
    kyc_status: u.kycStatus,
    is_verified: u.isVerified,
    profile: u.kycProfile,
  });
});

router.post('/submit-kyc', requireUser, async (req: AuthRequest, res) => {
  try {
    const u = req.user!;
    const mergedProfile = { ...(u.kycProfile || {}), ...(req.body || {}) };
    const updated = await db
      .update(users)
      .set({ kycProfile: mergedProfile, kycStatus: 'UNDER_REVIEW' })
      .where(eq(users.id, u.id))
      .returning();

    return res.json({
      message: 'KYC documentation submitted successfully for compliance review.',
      kyc_status: updated[0].kycStatus,
    });
  } catch (error: unknown) {
    const message = error instanceof Error ? error.message : 'Failed to submit KYC.';
    return res.status(500).json({ detail: message });
  }
});

router.use((_req, res) => {
  res.status(501).json({ error: 'Not yet migrated' });
});

export default router;
