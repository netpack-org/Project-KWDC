export interface SendEmailResult {
  dispatched: boolean;
  provider: 'BREVO' | 'DEV_OUTBOX';
  senderEmail?: string;
  messageId?: string;
  error?: string;
}

let cachedVerifiedSender: { email: string; name?: string } | null = null;

async function resolveSender(apiKey: string): Promise<{ email: string; name: string }> {
  const configuredEmail = (process.env.BREVO_SENDER_EMAIL || '').trim();
  const configuredName = (process.env.BREVO_SENDER_NAME || 'KTM-WDC').trim();
  if (configuredEmail) {
    return { email: configuredEmail, name: configuredName };
  }

  if (cachedVerifiedSender) {
    return {
      email: cachedVerifiedSender.email,
      name: configuredName || cachedVerifiedSender.name || 'KTM-WDC',
    };
  }

  try {
    const res = await fetch('https://api.brevo.com/v3/senders', {
      headers: {
        accept: 'application/json',
        'api-key': apiKey,
      },
    });
    if (res.ok) {
      const data = (await res.json()) as {
        senders?: Array<{ email?: string; name?: string; active?: boolean }>;
      };
      const activeSender =
        data.senders?.find((s) => s.active && s.email) || data.senders?.find((s) => s.email);
      if (activeSender?.email) {
        cachedVerifiedSender = {
          email: activeSender.email,
          name: activeSender.name,
        };
        return {
          email: activeSender.email,
          name: configuredName || activeSender.name || 'KTM-WDC',
        };
      }
    }
  } catch (err) {
    console.error('Failed to query Brevo verified senders:', err);
  }

  return { email: 'noreply@kwdc.com.np', name: configuredName };
}

export async function sendOtpEmail(opts: {
  toEmail: string;
  toName: string;
  otpCode: string;
  purpose: 'VERIFY_ACCOUNT' | 'RESET_PASSWORD';
}): Promise<SendEmailResult> {
  const apiKey = (process.env.BREVO_API_KEY || '').trim();

  if (!apiKey) {
    return {
      dispatched: false,
      provider: 'DEV_OUTBOX',
      error: 'BREVO_API_KEY is not configured in environment variables.',
    };
  }

  const sender = await resolveSender(apiKey);
  const isReset = opts.purpose === 'RESET_PASSWORD';
  const subject = isReset
    ? 'KTM-WDC Password Reset Verification Code'
    : 'Verify Your KTM-WDC Account (6-Digit OTP)';

  const heading = isReset ? 'Reset Your Password' : 'Verify Your KTM-WDC Account';
  const intro = isReset
    ? 'We received a request to reset your KTM-WDC account password. Enter the 6-digit code below:'
    : 'Welcome to Kathmandu Warehousing & Distribution Center (KTM-WDC). Enter the 6-digit OTP below to verify your email address:';

  const htmlContent = `
    <div style="font-family: Inter, Arial, sans-serif; max-width: 520px; margin: 0 auto; padding: 24px; border: 1px solid #e2e8f0; border-radius: 12px; background: #ffffff; color: #0f172a;">
      <div style="margin-bottom: 16px;">
        <span style="display: inline-block; padding: 4px 10px; border-radius: 999px; background: #fff7ed; color: #ea580c; font-size: 12px; font-weight: 700;">KTM-WDC</span>
      </div>
      <h2 style="margin: 0 0 8px 0; font-size: 20px; color: #0f172a;">${heading}</h2>
      <p style="margin: 0 0 20px 0; font-size: 14px; line-height: 1.5; color: #475569;">Namaste ${escapeHtml(opts.toName)},<br/>${intro}</p>
      <div style="text-align: center; padding: 18px; background: #f8fafc; border: 1px solid #cbd5e1; border-radius: 10px; margin-bottom: 20px;">
        <div style="font-family: monospace; font-size: 32px; font-weight: 700; letter-spacing: 8px; color: #ea580c;">${escapeHtml(opts.otpCode)}</div>
        <div style="font-size: 12px; color: #64748b; margin-top: 6px;">Valid for 15 minutes</div>
      </div>
      <p style="margin: 0; font-size: 12px; color: #64748b;">If you did not request this code, you can safely ignore this email.</p>
    </div>
  `;

  try {
    const response = await fetch('https://api.brevo.com/v3/smtp/email', {
      method: 'POST',
      headers: {
        accept: 'application/json',
        'api-key': apiKey,
        'content-type': 'application/json',
      },
      body: JSON.stringify({
        sender: { name: sender.name, email: sender.email },
        to: [{ email: opts.toEmail, name: opts.toName || opts.toEmail }],
        subject,
        htmlContent,
      }),
    });

    if (!response.ok) {
      const errText = await response.text();
      console.error('Brevo email API failed:', response.status, sender.email, errText);
      return {
        dispatched: false,
        provider: 'BREVO',
        senderEmail: sender.email,
        error: `Brevo rejected (${response.status}) using sender ${sender.email}. Verify sender in Brevo or set BREVO_SENDER_EMAIL.`,
      };
    }

    const resultJson = (await response.json().catch(() => ({}))) as { messageId?: string };
    return {
      dispatched: true,
      provider: 'BREVO',
      senderEmail: sender.email,
      messageId: resultJson.messageId,
    };
  } catch (error: unknown) {
    console.error('Brevo email request error:', error);
    return {
      dispatched: false,
      provider: 'BREVO',
      senderEmail: sender.email,
      error: 'Unable to reach Brevo SMTP API.',
    };
  }
}

function escapeHtml(str: string): string {
  return String(str)
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;')
    .replace(/'/g, '&#39;');
}
