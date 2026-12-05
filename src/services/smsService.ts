/**
 * Transactional SMS: Sparrow SMS (Nepal) → Twilio → sandbox outbox (logged only).
 * Provider is chosen from env vars; the caller always logs the result to sms_outbox.
 */
export type SmsProvider = 'SPARROW_SMS' | 'TWILIO' | 'SANDBOX_OUTBOX';

export function getSmsProvider(): SmsProvider {
  if ((process.env.SPARROW_SMS_TOKEN || '').trim()) return 'SPARROW_SMS';
  if (
    (process.env.TWILIO_ACCOUNT_SID || '').trim() &&
    (process.env.TWILIO_AUTH_TOKEN || '').trim() &&
    (process.env.TWILIO_FROM_NUMBER || '').trim()
  ) {
    return 'TWILIO';
  }
  return 'SANDBOX_OUTBOX';
}

function normalizeNepalPhone(phone: string): string {
  const cleaned = String(phone || '').replace(/[\s-]/g, '');
  if (cleaned.startsWith('+977')) return cleaned.slice(4);
  if (cleaned.startsWith('977') && cleaned.length >= 13) return cleaned.slice(3);
  return cleaned;
}

export async function sendSms(phone: string, message: string): Promise<{ status: string; provider: SmsProvider }> {
  const provider = getSmsProvider();
  try {
    if (provider === 'SPARROW_SMS') {
      const body = new URLSearchParams({
        token: process.env.SPARROW_SMS_TOKEN!.trim(),
        from: (process.env.SPARROW_SMS_FROM || 'KWDC').trim(),
        to: normalizeNepalPhone(phone),
        text: message,
      });
      const r = await fetch('https://api.sparrowsms.com/v2/sms/', { method: 'POST', body, signal: AbortSignal.timeout(10_000) });
      return { status: r.ok ? 'SENT' : `FAILED_${r.status}`, provider };
    }
    if (provider === 'TWILIO') {
      const sid = process.env.TWILIO_ACCOUNT_SID!.trim();
      const tok = process.env.TWILIO_AUTH_TOKEN!.trim();
      const to = phone.trim().startsWith('+') ? phone.trim().replace(/[\s-]/g, '') : `+977${normalizeNepalPhone(phone)}`;
      const r = await fetch(`https://api.twilio.com/2010-04-01/Accounts/${sid}/Messages.json`, {
        method: 'POST',
        headers: { Authorization: `Basic ${Buffer.from(`${sid}:${tok}`).toString('base64')}` },
        body: new URLSearchParams({ From: process.env.TWILIO_FROM_NUMBER!.trim(), To: to, Body: message }),
        signal: AbortSignal.timeout(10_000),
      });
      return { status: r.ok ? 'SENT' : `FAILED_${r.status}`, provider };
    }
  } catch (err) {
    console.error(`[SMS] ${provider} send failed:`, err);
    return { status: 'ERROR', provider };
  }
  return { status: 'QUEUED_SANDBOX', provider };
}
