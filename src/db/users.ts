import { eq } from 'drizzle-orm';
import { db } from './index.js';
import { users } from './schema.js';

export type DbUser = typeof users.$inferSelect;

export async function getOrCreateUser(uid: string, email: string, fullName?: string): Promise<DbUser> {
  try {
    const cleanEmail = email.trim().toLowerCase();
    const existingByEmail = cleanEmail
      ? await db.select().from(users).where(eq(users.email, cleanEmail)).limit(1)
      : [];

    if (existingByEmail.length > 0 && existingByEmail[0].uid !== uid) {
      const updated = await db
        .update(users)
        .set({
          uid,
          isVerified: true,
          fullName: existingByEmail[0].fullName || fullName || cleanEmail.split('@')[0],
        })
        .where(eq(users.id, existingByEmail[0].id))
        .returning();
      return updated[0];
    }

    const result = await db
      .insert(users)
      .values({
        uid,
        email: cleanEmail,
        fullName: fullName || cleanEmail.split('@')[0] || 'KTM-WDC User',
        companyName: fullName || cleanEmail.split('@')[0] || 'KTM-WDC Partner',
        role: 'commercial_client',
        isActive: true,
        isVerified: true,
        kycStatus: 'PENDING_SUBMISSION',
      })
      .onConflictDoUpdate({
        target: users.uid,
        set: {
          email: cleanEmail,
          isVerified: true,
        },
      })
      .returning();

    return result[0];
  } catch (error) {
    console.error('Database query failed in getOrCreateUser:', error);
    throw new Error('Failed to synchronize user account.', { cause: error });
  }
}

export async function findUserByEmailDb(email: string): Promise<DbUser | undefined> {
  try {
    const clean = email.trim().toLowerCase();
    const rows = await db.select().from(users).where(eq(users.email, clean)).limit(1);
    return rows[0];
  } catch (error) {
    console.error('Database query failed in findUserByEmailDb:', error);
    throw new Error('Database query failed. Please try again later.', { cause: error });
  }
}

export async function findUserByPhoneDb(phone: string): Promise<DbUser | undefined> {
  try {
    const clean = phone.trim();
    const rows = await db.select().from(users).where(eq(users.phoneNumber, clean)).limit(1);
    return rows[0];
  } catch (error) {
    console.error('Database query failed in findUserByPhoneDb:', error);
    throw new Error('Database query failed. Please try again later.', { cause: error });
  }
}

export async function findUserByIdDb(id: number): Promise<DbUser | undefined> {
  try {
    const rows = await db.select().from(users).where(eq(users.id, id)).limit(1);
    return rows[0];
  } catch (error) {
    console.error('Database query failed in findUserByIdDb:', error);
    throw new Error('Database query failed. Please try again later.', { cause: error });
  }
}
