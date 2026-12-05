import { defineConfig } from 'drizzle-kit';
import * as dotenv from 'dotenv';

dotenv.config();

const url = (process.env.DATABASE_URL || '').trim();
if (!url) {
  throw new Error('DATABASE_URL must be set (use the Supabase pooler connection string).');
}

const isLocal = /@(localhost|127\.0\.0\.1)[:/]/.test(url);
const cleanUrl = url.replace(/([?&])sslmode=[^&]*&?/i, '$1').replace(/[?&]$/, '');

export default defineConfig({
  schema: './src/db/schema.ts',
  out: './drizzle',
  dialect: 'postgresql',
  schemaFilter: ['public'],
  dbCredentials: isLocal
    ? { url: cleanUrl }
    : {
        url: cleanUrl,
        ssl: { rejectUnauthorized: false },
      },
  verbose: true,
});
