import { Router } from 'express';
import { config } from '../config.js';
import { haversineKm } from '../services.js';

const router = Router();

interface GazetteerPlace {
  name: string;
  formatted_address: string;
  lat: number;
  lng: number;
}

const NEPAL_GAZETTEER: GazetteerPlace[] = [
  { name: 'koteshwor', formatted_address: 'Koteshwor Chowk, Kathmandu 44600, Nepal', lat: 27.6754, lng: 85.3458 },
  { name: 'patan', formatted_address: 'Patan Dhoka, Lalitpur 44700, Nepal', lat: 27.6801, lng: 85.3215 },
  { name: 'lalitpur', formatted_address: 'Lalitpur Metropolitan City, Nepal', lat: 27.6644, lng: 85.3188 },
  { name: 'bhaktapur', formatted_address: 'Bhaktapur Suryabinayak Highway, Nepal', lat: 27.6710, lng: 85.4298 },
  { name: 'balaju', formatted_address: 'Balaju Industrial Area, Ring Road, Kathmandu, Nepal', lat: 27.7333, lng: 85.3000 },
  { name: 'kalanki', formatted_address: 'Kalanki Chowk, Ring Road, Kathmandu, Nepal', lat: 27.6937, lng: 85.2816 },
  { name: 'thankot', formatted_address: 'Thankot Tribhuvan Highway Gate, Kathmandu, Nepal', lat: 27.6975, lng: 85.2111 },
  { name: 'thamel', formatted_address: 'Thamel, Kathmandu 44600, Nepal', lat: 27.7154, lng: 85.3123 },
  { name: 'airport', formatted_address: 'Tribhuvan International Airport Cargo Gate, Kathmandu, Nepal', lat: 27.6966, lng: 85.3591 },
  { name: 'chabahil', formatted_address: 'Chabahil Chowk, Kathmandu, Nepal', lat: 27.7176, lng: 85.3471 },
  { name: 'bouddha', formatted_address: 'Boudhanath, Kathmandu 44600, Nepal', lat: 27.7215, lng: 85.3620 },
  { name: 'maharajgunj', formatted_address: 'Maharajgunj Ring Road, Kathmandu, Nepal', lat: 27.7366, lng: 85.3304 },
  { name: 'tripureswor', formatted_address: 'Tripureshwor, Kathmandu 44600, Nepal', lat: 27.6946, lng: 85.3141 },
  { name: 'satdobato', formatted_address: 'Satdobato Ring Road, Lalitpur, Nepal', lat: 27.6588, lng: 85.3251 },
  { name: 'ekantakuna', formatted_address: 'Ekantakuna Ring Road, Lalitpur, Nepal', lat: 27.6672, lng: 85.3112 },
  { name: 'jadibuti', formatted_address: 'Jadibuti, Kathmandu-Bhaktapur Highway, Nepal', lat: 27.6751, lng: 85.3533 },
  { name: 'birgunj', formatted_address: 'Birgunj Dry Port ICD, Parsa 44300, Nepal', lat: 27.0125, lng: 84.8764 },
  { name: 'dry port', formatted_address: 'Sirsiya Dry Port ICD, Birgunj, Nepal', lat: 27.0125, lng: 84.8764 },
  { name: 'pokhara', formatted_address: 'Pokhara Industrial Estate, Kaski 33700, Nepal', lat: 28.2096, lng: 83.9856 },
  { name: 'hetauda', formatted_address: 'Hetauda Industrial District, Makwanpur, Nepal', lat: 27.4284, lng: 85.0322 },
  { name: 'bhairahawa', formatted_address: 'Siddharthanagar / Bhairahawa ICP, Rupandehi, Nepal', lat: 27.5065, lng: 83.4377 },
  { name: 'butwal', formatted_address: 'Butwal Industrial Corridor, Rupandehi, Nepal', lat: 27.6866, lng: 83.4323 },
  { name: 'biratnagar', formatted_address: 'Biratnagar ICP & Industrial Zone, Morang, Nepal', lat: 26.4525, lng: 87.2718 },
  { name: 'chitwan', formatted_address: 'Bharatpur Logistics Hub, Chitwan, Nepal', lat: 27.6833, lng: 84.4333 },
  { name: 'bharatpur', formatted_address: 'Bharatpur Metropolitan City, Chitwan, Nepal', lat: 27.6833, lng: 84.4333 },
  { name: 'nepalgunj', formatted_address: 'Nepalgunj Customs Corridor, Banke, Nepal', lat: 28.0500, lng: 81.6167 },
  { name: 'itahari', formatted_address: 'Itahari Transport Chowk, Sunsari, Nepal', lat: 26.6646, lng: 87.2718 },
  { name: 'dharan', formatted_address: 'Dharan Industrial Zone, Sunsari, Nepal', lat: 26.8126, lng: 87.2835 },
  { name: 'kathmandu', formatted_address: 'Kathmandu Valley Center, Bagmati, Nepal', lat: 27.7172, lng: 85.3240 },
];

const CACHE_TTL_MS = 60 * 60_000;
const FAILURE_LATCH_MS = 10 * 60_000;

interface GeocodeCacheEntry {
  expiresAt: number;
  payload: Record<string, unknown>;
}
interface RouteCacheEntry {
  expiresAt: number;
  payload: Record<string, unknown>;
}
const geocodeCache = new Map<string, GeocodeCacheEntry>();
const routeCache = new Map<string, RouteCacheEntry>();
const failedLatch = new Map<string, { until: number; quotaExceeded: boolean }>();

function lookupNepalGazetteer(query: string): GazetteerPlace {
  const lower = query.toLowerCase();
  for (const place of NEPAL_GAZETTEER) {
    if (lower.includes(place.name)) {
      return place;
    }
  }
  // Deterministic micro-offset inside Kathmandu Valley for unmatched local landmarks
  let hash = 0;
  for (let i = 0; i < lower.length; i++) {
    hash = (hash * 31 + lower.charCodeAt(i)) % 10000;
  }
  const latOffset = ((hash % 80) - 40) * 0.0005;
  const lngOffset = ((Math.floor(hash / 80) % 80) - 40) * 0.0005;
  return {
    name: lower,
    formatted_address: `${query.trim()}`,
    lat: Math.round((27.7172 + latOffset) * 100000) / 100000,
    lng: Math.round((85.324 + lngOffset) * 100000) / 100000,
  };
}

function getServerMapsApiKey(): string {
  return (
    config.GOOGLE_MAPS_API_KEY ||
    process.env.GOOGLE_MAPS_API_KEY ||
    process.env.VITE_GOOGLE_MAPS_API_KEY ||
    ''
  ).trim();
}

function formatDurationSeconds(seconds: number): { duration_text: string; duration_minutes: number } {
  const mins = Math.max(5, Math.round(seconds / 60));
  if (mins < 60) {
    return { duration_text: `${mins} min`, duration_minutes: mins };
  }
  const hrs = Math.floor(mins / 60);
  const rem = mins % 60;
  return {
    duration_text: rem > 0 ? `${hrs} hr ${rem} min` : `${hrs} hr`,
    duration_minutes: mins,
  };
}

// =========================================================================
// 1. FORWARD GEOCODING (Server-side Geocoding API v4 + Nepal fallback)
// =========================================================================
router.get('/geocode', async (req, res) => {
  try {
    const address = String(req.query.address || '').trim();
    if (address.length < 2 || address.length > 500) {
      return res.status(400).json({ found: false, detail: 'Valid address query (2-500 chars) is required.' });
    }

    const cacheKey = `geo:${address.toLowerCase()}`;
    const cached = geocodeCache.get(cacheKey);
    if (cached && cached.expiresAt > Date.now()) {
      return res.json(cached.payload);
    }

    const apiKey = getServerMapsApiKey();
    const latch = failedLatch.get(cacheKey);
    let quotaExceeded = false;

    if (apiKey && (!latch || latch.until <= Date.now())) {
      try {
        // Modern Geocoding API v4 (no legacy google.maps.Geocoder JS class)
        const endpoint = `https://geocode.googleapis.com/v4/geocode/address/${encodeURIComponent(
          address
        )}?regionCode=np&languageCode=en`;
        const resp = await fetch(endpoint, {
          method: 'GET',
          headers: {
            'Content-Type': 'application/json',
            'X-Goog-Api-Key': apiKey,
            'X-Goog-FieldMask': 'results.placeId,results.location,results.formattedAddress',
            'X-Goog-Maps-Solution-ID': 'gmp_mcp_codeassist_v1_aistudio',
          },
          signal: AbortSignal.timeout(5000),
        });

        const data = (await resp.json().catch(() => ({}))) as {
          results?: Array<{
            placeId?: string;
            formattedAddress?: string;
            location?: { latitude?: number; longitude?: number };
          }>;
          error?: { status?: string; code?: number };
        };

        if (resp.status === 429 || data?.error?.status === 'RESOURCE_EXHAUSTED') {
          quotaExceeded = true;
          failedLatch.set(cacheKey, { until: Date.now() + FAILURE_LATCH_MS, quotaExceeded: true });
        } else if (resp.status === 403 || resp.status === 400) {
          // Halt on 403/400 without automatic retries
          failedLatch.set(cacheKey, { until: Date.now() + FAILURE_LATCH_MS, quotaExceeded: false });
        } else if (resp.ok && data.results && data.results[0]?.location) {
          const top = data.results[0];
          const payload = {
            found: true,
            lat: Number(top.location!.latitude),
            lng: Number(top.location!.longitude),
            formatted_address: top.formattedAddress || address,
            place_id: top.placeId || null,
            source: 'google_geocoding_v4',
          };
          geocodeCache.set(cacheKey, { expiresAt: Date.now() + CACHE_TTL_MS, payload });
          return res.json(payload);
        }
      } catch {
        // Network or timeout fallback to Nepal gazetteer
      }
    } else if (latch?.quotaExceeded) {
      quotaExceeded = true;
    }

    const fallback = lookupNepalGazetteer(address);
    const payload: Record<string, unknown> = {
      found: true,
      lat: fallback.lat,
      lng: fallback.lng,
      formatted_address: fallback.formatted_address,
      source: 'nepal_gazetteer_estimate',
      ...(quotaExceeded ? { quota_exceeded: true } : {}),
    };
    if (!quotaExceeded) {
      geocodeCache.set(cacheKey, { expiresAt: Date.now() + CACHE_TTL_MS, payload });
    }
    return res.json(payload);
  } catch (error: unknown) {
    const message = error instanceof Error ? error.message : 'Geocoding failed.';
    return res.status(500).json({ found: false, detail: message });
  }
});

// =========================================================================
// 2. ROAD DISTANCE & ETA (Routes API computeRoutes + Nepal fallback)
// =========================================================================
router.get('/route-distance', async (req, res) => {
  try {
    const origin = String(req.query.origin || '').trim();
    const destination = String(req.query.destination || '').trim();
    if (origin.length < 2 || destination.length < 2 || origin.length > 400 || destination.length > 400) {
      return res.status(400).json({ detail: 'Valid origin and destination addresses are required.' });
    }

    const cacheKey = `route:${origin.toLowerCase()}->${destination.toLowerCase()}`;
    const cached = routeCache.get(cacheKey);
    if (cached && cached.expiresAt > Date.now()) {
      return res.json(cached.payload);
    }

    const apiKey = getServerMapsApiKey();
    const latch = failedLatch.get(cacheKey);
    let quotaExceeded = false;

    if (apiKey && (!latch || latch.until <= Date.now())) {
      try {
        // Modern Routes API v2 computeRoutes (replaces legacy DistanceMatrixService)
        const resp = await fetch('https://routes.googleapis.com/directions/v2:computeRoutes', {
          method: 'POST',
          headers: {
            'Content-Type': 'application/json',
            'X-Goog-Api-Key': apiKey,
            'X-Goog-FieldMask': 'routes.distanceMeters,routes.duration',
            'X-Goog-Maps-Solution-ID': 'gmp_mcp_codeassist_v1_aistudio',
          },
          body: JSON.stringify({
            origin: { address: origin },
            destination: { address: destination },
            travelMode: 'DRIVE',
            routingPreference: 'TRAFFIC_AWARE',
            regionCode: 'np',
            languageCode: 'en-US',
            units: 'METRIC',
          }),
          signal: AbortSignal.timeout(5000),
        });

        const data = (await resp.json().catch(() => ({}))) as {
          routes?: Array<{ distanceMeters?: number; duration?: string }>;
          error?: { status?: string; code?: number };
        };

        if (resp.status === 429 || data?.error?.status === 'RESOURCE_EXHAUSTED') {
          quotaExceeded = true;
          failedLatch.set(cacheKey, { until: Date.now() + FAILURE_LATCH_MS, quotaExceeded: true });
        } else if (resp.status === 403 || resp.status === 400) {
          // Halt on 403/400 without automatic retries
          failedLatch.set(cacheKey, { until: Date.now() + FAILURE_LATCH_MS, quotaExceeded: false });
        } else if (resp.ok && data.routes && data.routes[0]?.distanceMeters) {
          const top = data.routes[0];
          const km = Math.max(1, Math.round((Number(top.distanceMeters) / 1000) * 10) / 10);
          const sec = Number(String(top.duration || '900s').replace(/[^0-9.]/g, '')) || km * 150;
          const dur = formatDurationSeconds(sec);
          const payload = {
            origin,
            destination,
            distance_km: km,
            duration_text: dur.duration_text,
            duration_minutes: dur.duration_minutes,
            source: 'google_distance_matrix',
          };
          routeCache.set(cacheKey, { expiresAt: Date.now() + CACHE_TTL_MS, payload });
          return res.json(payload);
        }
      } catch {
        // Fallback to Haversine road-winding estimate
      }
    } else if (latch?.quotaExceeded) {
      quotaExceeded = true;
    }

    const p1 = lookupNepalGazetteer(origin);
    const p2 = lookupNepalGazetteer(destination);
    const straightKm = haversineKm(p1.lat, p1.lng, p2.lat, p2.lng);
    const roadKm = Math.max(3.5, Math.round(straightKm * 1.38 * 10) / 10);
    // Average Nepal commercial freight speed ~26 km/h inside valley / highways
    const estSeconds = Math.round((roadKm / 26) * 3600);
    const dur = formatDurationSeconds(estSeconds);

    const payload: Record<string, unknown> = {
      origin,
      destination,
      distance_km: roadKm,
      duration_text: dur.duration_text,
      duration_minutes: dur.duration_minutes,
      source: 'haversine_estimate',
      ...(quotaExceeded ? { quota_exceeded: true } : {}),
    };
    if (!quotaExceeded) {
      routeCache.set(cacheKey, { expiresAt: Date.now() + CACHE_TTL_MS, payload });
    }
    return res.json(payload);
  } catch (error: unknown) {
    const message = error instanceof Error ? error.message : 'Route distance calculation failed.';
    return res.status(500).json({ detail: message });
  }
});

export default router;
