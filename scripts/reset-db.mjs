// DESTRUCTIVE: drops every table/type in the `public` schema so `drizzle-kit push` can
// recreate the database from src/db/schema.ts. Usage: npm run db:reset
// Requires CONFIRM_DB_RESET=yes to avoid accidental wipes.
import 'dotenv/config';
import pg from 'pg';

if (process.env.CONFIRM_DB_RESET !== 'yes') {
  console.error('Refusing to reset: set CONFIRM_DB_RESET=yes to drop all tables in the public schema.');
  process.exit(1);
}

const url = (process.env.DATABASE_URL || '').trim().replace(/([?&])sslmode=[^&]*&?/i, '$1').replace(/[?&]$/, '');
if (!url) {
  console.error('DATABASE_URL is not set.');
  process.exit(1);
}
const local = /@(localhost|127\.0\.0\.1)[:/]/.test(url);
const client = new pg.Client({ connectionString: url, ssl: local ? undefined : { rejectUnauthorized: false } });
await client.connect();

const { rows: tables } = await client.query(
  "select tablename from pg_tables where schemaname = 'public'"
);
console.log(`Dropping ${tables.length} tables:`, tables.map((t) => t.tablename).join(', ') || '(none)');
for (const t of tables) {
  await client.query(`drop table if exists public."${t.tablename}" cascade`);
}
const { rows: types } = await client.query(
  "select t.typname from pg_type t join pg_namespace n on n.oid = t.typnamespace where n.nspname = 'public' and t.typtype = 'e'"
);
for (const t of types) {
  await client.query(`drop type if exists public."${t.typname}" cascade`);
}
await client.end();
console.log('Public schema cleared.');
