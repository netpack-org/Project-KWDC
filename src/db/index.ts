import { drizzle } from 'drizzle-orm/node-postgres';
import pg from 'pg';
import * as schema from './schema.js';

declare global {
  var _postgresPool: pg.Pool | undefined;
}

/**
 * Builds the pg pool config.
 * Prefers DATABASE_URL (Supabase pooler URL on Vercel), falls back to discrete SQL_* vars.
 * Supabase's direct host (db.<ref>.supabase.co) is IPv6-only and unreachable from Vercel —
 * use the Supavisor pooler URL (aws-1-<region>.pooler.supabase.com:6543) in DATABASE_URL.
 */
export function buildPoolConfig(): pg.PoolConfig {
  const url = (process.env.DATABASE_URL || process.env.POSTGRES_URL || '').trim();
  const isServerless = Boolean(process.env.VERCEL);
  const base: pg.PoolConfig = {
    max: isServerless ? 3 : 10,
    idleTimeoutMillis: 10_000,
    connectionTimeoutMillis: 15_000,
  };
  if (url) {
    const cleanUrl = url.replace(/^postgresql\+[a-z0-9]+:\/\//i, 'postgresql://');
    let host = '';
    try {
      host = new URL(cleanUrl).hostname;
    } catch {
      host = '';
    }
    const local = host === 'localhost' || host === '127.0.0.1' || host === '';
    // strip sslmode from the URL so our explicit ssl object wins (pg treats sslmode=require as verify-full)
    const withoutSslMode = cleanUrl.replace(/([?&])sslmode=[^&]*&?/i, '$1').replace(/[?&]$/, '');
    return {
      ...base,
      connectionString: withoutSslMode,
      ssl: local ? undefined : { rejectUnauthorized: false },
    };
  }
  const host = process.env.SQL_HOST;
  const local = !host || host === 'localhost' || host === '127.0.0.1';
  return {
    ...base,
    host,
    port: process.env.SQL_PORT ? Number(process.env.SQL_PORT) : undefined,
    user: process.env.SQL_USER,
    password: process.env.SQL_PASSWORD,
    database: process.env.SQL_DB_NAME,
    ssl: local ? undefined : { rejectUnauthorized: false },
  };
}

export const createPool = () => {
  if (!global._postgresPool) {
    global._postgresPool = new pg.Pool(buildPoolConfig());
    global._postgresPool.on('error', (err) => {
      console.error('Unexpected error on idle SQL pool client:', err);
    });
  }
  return global._postgresPool;
};

const pool = createPool();

export const db = drizzle(pool, { schema });
