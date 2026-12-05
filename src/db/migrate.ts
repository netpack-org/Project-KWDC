import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { sql } from 'drizzle-orm';
import { migrate } from 'drizzle-orm/node-postgres/migrator';
import { db } from './index.js';

const __filename = fileURLToPath(import.meta.url);
const __dirname = path.dirname(__filename);

function findMigrationsFolder(): string | null {
  const candidates = [
    path.resolve(__dirname, '..', '..', 'drizzle'),
    path.resolve(__dirname, '..', '..', '..', 'drizzle'),
    path.resolve(process.cwd(), 'drizzle'),
  ];
  return candidates.find((dir) => fs.existsSync(path.join(dir, 'meta', '_journal.json'))) || null;
}

/**
 * One-time cleanup of the legacy Python/SQLAlchemy schema. Its table names overlap the new Drizzle
 * schema (users, warehouses, vehicles, ...) with incompatible columns, so CREATE TABLE would fail.
 * Only runs when a legacy-only table (user_kyc_profiles) is present and no Drizzle migration has
 * ever been applied. Approved by the project owner on 2026-12-05 (no real data in the old schema).
 */
async function dropLegacyPythonSchema(): Promise<void> {
  await db.execute(sql`
    DO $$
    DECLARE r record;
    BEGIN
      IF to_regclass('public.user_kyc_profiles') IS NOT NULL
         AND to_regclass('drizzle.__drizzle_migrations') IS NULL THEN
        FOR r IN SELECT tablename FROM pg_tables WHERE schemaname = 'public' LOOP
          EXECUTE format('DROP TABLE IF EXISTS public.%I CASCADE', r.tablename);
        END LOOP;
        FOR r IN SELECT t.typname FROM pg_type t JOIN pg_namespace n ON n.oid = t.typnamespace
                 WHERE n.nspname = 'public' AND t.typtype = 'e' LOOP
          EXECUTE format('DROP TYPE IF EXISTS public.%I CASCADE', r.typname);
        END LOOP;
        RAISE NOTICE 'Legacy Python schema dropped';
      END IF;
    END $$;
  `);
}

let migratePromise: Promise<void> | null = null;

export function ensureMigrated(): Promise<void> {
  if (process.env.AUTO_MIGRATE === 'false') return Promise.resolve();
  if (!migratePromise) {
    migratePromise = (async () => {
      const folder = findMigrationsFolder();
      if (!folder) {
        console.warn('[db] drizzle migrations folder not found; skipping auto-migrate');
        return;
      }
      await dropLegacyPythonSchema();
      await migrate(db, { migrationsFolder: folder });
    })().catch((err) => {
      migratePromise = null;
      console.error('[db] migration failed:', err);
      throw err;
    });
  }
  return migratePromise;
}
