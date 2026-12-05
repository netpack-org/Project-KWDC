import fs from 'node:fs';
import http from 'node:http';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import express from 'express';
import cors from 'cors';
import cookieParser from 'cookie-parser';
import { eq } from 'drizzle-orm';
import { WebSocketServer, WebSocket } from 'ws';

import { config } from './src/config.js';
import { db } from './src/db/index.js';
import { dispatchOrders, vehicles } from './src/db/schema.js';
import { expireStaleSlaHoldsDb } from './src/db/queries.js';
import { ensureDatabaseSeeded } from './src/db/seed.js';
import { runOverdueSweep } from './src/services/overdueSweep.js';
import { verifyAuthToken } from './src/middleware/auth.js';
import authRouter from './src/routes/auth.js';
import warehousesRouter from './src/routes/warehouses.js';
import fleetRouter from './src/routes/fleet.js';
import adminRouter from './src/routes/admin.js';
import inchargeRouter from './src/routes/incharge.js';
import uploadsRouter from './src/routes/uploads.js';
import equipmentRouter from './src/routes/equipment.js';
import insuranceRouter from './src/routes/insurance.js';
import securityRouter from './src/routes/security.js';
import mapsRouter from './src/routes/maps.js';

const __filename = fileURLToPath(import.meta.url);
const __dirname = path.dirname(__filename);

const appRoot =
  [__dirname, path.resolve(__dirname, '..'), process.cwd()].find((dir) =>
    fs.existsSync(path.join(dir, 'frontend'))
  ) || __dirname;
const templatesDir = path.join(appRoot, 'frontend', 'templates');
const staticDir = path.join(appRoot, 'frontend', 'static');

const app = express();
app.set('trust proxy', 1);

app.set('view engine', 'ejs');
app.set('views', templatesDir);

function isOriginAllowed(origin: string | undefined): boolean {
  if (!origin) return true; // same-origin / server-to-server / curl
  if (config.ALLOWED_ORIGINS.length > 0) {
    return config.ALLOWED_ORIGINS.includes(origin);
  }
  try {
    const parsed = new URL(origin);
    const h = parsed.hostname.toLowerCase();
    if (h === 'localhost' || h === '127.0.0.1') return true;
    if (h.endsWith('.run.app') || h.endsWith('.ai.studio') || h.endsWith('.vercel.app')) return true;
  } catch {
    return false;
  }
  return config.APP_ENV !== 'production';
}

app.use(
  cors({
    origin: (origin, callback) => {
      if (isOriginAllowed(origin)) {
        callback(null, true);
      } else {
        callback(null, false);
      }
    },
    credentials: true,
  })
);
app.use(cookieParser());
app.use(express.json({ limit: '10mb' }));
app.use(express.urlencoded({ extended: true }));
app.use('/static', express.static(staticDir));

// Vercel Cron: daily SLA-hold expiry + 60-day lien escalation (see vercel.json "crons")
app.get('/api/cron/overdue-sweep', async (req, res) => {
  const secret = (process.env.CRON_SECRET || '').trim();
  const auth = String(req.headers.authorization || '');
  if (!secret || auth !== `Bearer ${secret}`) {
    return res.status(401).json({ detail: 'Unauthorized cron invocation.' });
  }
  try {
    const result = await runOverdueSweep();
    return res.json({ ok: true, ...result });
  } catch (err) {
    console.error('Cron overdue sweep failed:', err);
    return res.status(500).json({ ok: false, detail: 'Overdue sweep failed.' });
  }
});

// Make sure schema migrations + baseline seed ran before any API handler touches the DB.
app.use('/api', async (_req, res, next) => {
  try {
    await ensureDatabaseSeeded();
    next();
  } catch (err) {
    console.error('Database initialisation failed:', err);
    res.status(503).json({ detail: 'Database is not reachable. Check DATABASE_URL (use the Supabase pooler URL).' });
  }
});

// Core Migrated API Routers
app.use('/api/auth', authRouter);
app.use('/api/warehouses', warehousesRouter);
app.use('/api/fleet', fleetRouter);
app.use('/api/admin', adminRouter);
app.use('/api/incharge', inchargeRouter);
app.use('/api/uploads', uploadsRouter);
app.use('/api/equipment', equipmentRouter);
app.use('/api/insurance', insuranceRouter);
app.use('/api/security', securityRouter);
app.use('/api/maps', mapsRouter);

app.get('/health', async (_req, res) => {
  let database = 'unknown';
  try {
    await ensureDatabaseSeeded();
    database = 'connected';
  } catch (err) {
    database = `error: ${err instanceof Error ? (err.cause instanceof Error ? err.cause.message : err.message) : 'unreachable'}`;
  }
  res.json({
    database_status: database,
    status: 'healthy',
    app: config.APP_NAME,
    runtime: 'Node.js Express + EJS',
    database: 'PostgreSQL (Drizzle ORM)',
    allow_demo_shortcuts: config.ALLOW_DEMO_SHORTCUTS,
    holding_liability: 'Rs. 0 (Enforced)',
    nepal_vat_rate: '13% Statutory IRD Schedule 13',
  });
});

// Frontend Page Routes
const sendTemplate = (relPath: string) => (_req: express.Request, res: express.Response) => {
  res.sendFile(path.join(templatesDir, relPath));
};

app.get(['/', '/login', '/signin', '/register', '/signup'], sendTemplate('v0/home.html'));
app.get(['/marketplace', '/client'], sendTemplate('client_dashboard.html'));
app.get('/owner', sendTemplate('owner_dashboard.html'));
app.get('/incharge', sendTemplate('incharge_dashboard.html'));
app.get('/fleet', sendTemplate('fleet_dashboard.html'));
app.get('/driver', sendTemplate('driver_run.html'));
app.get('/equipment', sendTemplate('equipment_dashboard.html'));
app.get('/invoice', sendTemplate('v0/invoice.html'));
app.get('/admin', sendTemplate('admin_dashboard.html'));
app.get('/security', sendTemplate('security_dashboard.html'));

app.use('/api', (_req, res) => {
  res.status(404).json({ detail: 'API endpoint not found.' });
});

app.get('/scan/stock/:qr_hash', (req, res) => {
  res.render('stock_qr_scan', { qrHash: req.params.qr_hash });
});

// Last-resort JSON error handler so unexpected exceptions never crash the serverless function.
app.use((err: unknown, _req: express.Request, res: express.Response, _next: express.NextFunction) => {
  console.error('Unhandled request error:', err);
  if (res.headersSent) return;
  res.status(500).json({ detail: 'Internal server error.' });
});

function extractWsToken(req: http.IncomingMessage): string | null {
  try {
    const u = new URL(req.url || '/', 'http://localhost');
    const qToken = u.searchParams.get('token');
    if (qToken && qToken !== 'null' && qToken !== 'undefined') return qToken.trim();
  } catch {
    // ignore malformed url
  }
  const authHeader = req.headers.authorization;
  if (typeof authHeader === 'string' && authHeader.toLowerCase().startsWith('bearer ')) {
    const t = authHeader.slice(7).trim();
    if (t) return t;
  }
  const cookieHeader = req.headers.cookie || '';
  for (const part of cookieHeader.split(';')) {
    const [rawKey, ...rest] = part.trim().split('=');
    if (rawKey === 'access_token') {
      const val = decodeURIComponent(rest.join('='));
      const clean = val.startsWith('Bearer ') ? val.slice(7).trim() : val.trim();
      if (clean) return clean;
    }
  }
  return null;
}

interface AuthedWs extends WebSocket {
  userId?: number;
  userRole?: string;
}

// Authenticated Multiplexed WebSocket Telemetry Stream on port 3000
const server = http.createServer(app);
const wss = new WebSocketServer({ server, path: '/ws/telemetry' });

wss.on('connection', async (ws: AuthedWs, req) => {
  const token = extractWsToken(req);
  if (!token) {
    ws.close(1008, 'Authentication required');
    return;
  }
  const resolved = await verifyAuthToken(token);
  if (!resolved.user) {
    ws.close(1008, 'Invalid or expired session');
    return;
  }
  ws.userId = resolved.user.id;
  ws.userRole = resolved.user.role;

  ws.on('message', async (raw) => {
    const text = raw.toString();
    if (text.length > 4096) return;
    let payload: Record<string, unknown>;
    try {
      payload = JSON.parse(text) as Record<string, unknown>;
    } catch {
      return;
    }

    const lat = typeof payload.lat === 'number' ? payload.lat : Number(payload.latitude);
    const lng = typeof payload.lng === 'number' ? payload.lng : Number(payload.longitude);
    const orderId = Number(payload.order_id || 0);
    const vehicleId = Number(payload.vehicle_id || 0);

    if (
      !Number.isNaN(lat) &&
      !Number.isNaN(lng) &&
      lat >= -90 &&
      lat <= 90 &&
      lng >= -180 &&
      lng <= 180
    ) {
      try {
        if (orderId > 0) {
          const [order] = await db
            .select()
            .from(dispatchOrders)
            .where(eq(dispatchOrders.id, orderId))
            .limit(1);
          if (order && (ws.userRole === 'superadmin' || order.fleetPartnerId === ws.userId)) {
            await db
              .update(dispatchOrders)
              .set({ liveLat: lat, liveLng: lng })
              .where(eq(dispatchOrders.id, order.id));
          }
        }
        if (vehicleId > 0) {
          const [veh] = await db
            .select()
            .from(vehicles)
            .where(eq(vehicles.id, vehicleId))
            .limit(1);
          if (veh && (ws.userRole === 'superadmin' || veh.fleetPartnerId === ws.userId)) {
            await db
              .update(vehicles)
              .set({ currentLat: lat, currentLng: lng })
              .where(eq(vehicles.id, veh.id));
          }
        }
      } catch (err) {
        console.error('Telemetry coordinate persistence error:', err);
      }
    }

    const safeEvent = JSON.stringify({
      type: typeof payload.type === 'string' ? payload.type : 'TELEMETRY_PING',
      order_id: orderId || null,
      vehicle_id: vehicleId || null,
      lat: Number.isNaN(lat) ? null : lat,
      lng: Number.isNaN(lng) ? null : lng,
      sender_id: ws.userId,
      ts: new Date().toISOString(),
    });

    for (const client of wss.clients) {
      const authedClient = client as AuthedWs;
      if (authedClient.readyState === WebSocket.OPEN && authedClient.userId) {
        authedClient.send(safeEvent);
      }
    }
  });
});

if (!process.env.VERCEL) {
  // Background 60s SLA Hold Expiration Sweeper (local/container server only)
  setInterval(() => {
    expireStaleSlaHoldsDb(true).catch((err) => {
      console.error('Scheduled SLA expiry sweep failed:', err);
    });
  }, 60_000).unref();

  server.listen(config.PORT, config.HOST, () => {
    console.log(`[KTM-WDC] Node.js server listening on http://${config.HOST}:${config.PORT}`);
  });
}

export default app;
