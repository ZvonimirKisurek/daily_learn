/**
 * "Remember me" login: a signed, long-lived session cookie instead of HTTP Basic auth.
 *
 * Basic auth is forgotten whenever the browser (or a phone's tab) is closed, so the password had to be typed again
 * and again. Now the password is checked once on /login and the browser gets an HttpOnly cookie that lasts a year
 * and is renewed automatically while you keep using the site.
 *
 * The cookie holds no password, only `v1.<expiry>.<signature>`: an HMAC-SHA256 of the expiry under a key derived from
 * SESSION_SECRET (or, if that is unset, from BASIC_AUTH_USER + BASIC_AUTH_PASSWORD). It cannot be forged without the
 * key, and changing the password (or SESSION_SECRET) logs out every device at once.
 *
 * Web Crypto only (no Node APIs), so this runs in the proxy and in route handlers alike.
 */

export const SESSION_COOKIE = "mle_session";
export const SESSION_DAYS = 365;
/** Re-issue the cookie when less than this many days are left, so an active user is never logged out. */
export const RENEW_BELOW_DAYS = 300;
const DAY = 86_400;

export function authConfig(): { user: string; pass: string; secret: string } | null {
  const user = process.env.BASIC_AUTH_USER;
  const pass = process.env.BASIC_AUTH_PASSWORD;
  if (!user || !pass) return null; // gate off (local dev)
  return { user, pass, secret: process.env.SESSION_SECRET || `mle-session|${user}|${pass}` };
}

const enc = new TextEncoder();

async function hmacKey(secret: string): Promise<CryptoKey> {
  return crypto.subtle.importKey("raw", enc.encode(secret), { name: "HMAC", hash: "SHA-256" }, false, ["sign", "verify"]);
}

function b64url(buf: ArrayBuffer): string {
  let s = "";
  for (const b of new Uint8Array(buf)) s += String.fromCharCode(b);
  return btoa(s).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");
}

function fromB64url(s: string): Uint8Array<ArrayBuffer> | null {
  try {
    const bin = atob(s.replace(/-/g, "+").replace(/_/g, "/"));
    const out = new Uint8Array(bin.length);
    for (let i = 0; i < bin.length; i++) out[i] = bin.charCodeAt(i);
    return out;
  } catch {
    return null;
  }
}

export function nowSec(): number {
  return Math.floor(Date.now() / 1000);
}

export async function createSessionToken(secret: string, now = nowSec()): Promise<string> {
  const payload = `v1.${now + SESSION_DAYS * DAY}`;
  const sig = await crypto.subtle.sign("HMAC", await hmacKey(secret), enc.encode(payload));
  return `${payload}.${b64url(sig)}`;
}

/** Seconds of validity left, or null if the token is missing, forged, malformed or expired. */
export async function verifySessionToken(token: string | undefined, secret: string, now = nowSec()): Promise<number | null> {
  if (!token) return null;
  const parts = token.split(".");
  if (parts.length !== 3 || parts[0] !== "v1" || !/^\d{1,12}$/.test(parts[1])) return null;
  const sig = fromB64url(parts[2]);
  if (!sig) return null;
  // crypto.subtle.verify compares in constant time.
  const ok = await crypto.subtle.verify("HMAC", await hmacKey(secret), sig, enc.encode(`v1.${parts[1]}`));
  if (!ok) return null;
  const left = Number(parts[1]) - now;
  return left > 0 ? left : null;
}

/** Constant-time-ish string comparison: no early exit on the first differing character. */
export function safeEqual(a: string, b: string): boolean {
  let diff = a.length ^ b.length;
  for (let i = 0; i < Math.max(a.length, b.length); i++) diff |= (a.charCodeAt(i) || 0) ^ (b.charCodeAt(i) || 0);
  return diff === 0;
}

/**
 * Was this request made over HTTPS? Behind Caddy / Tailscale Funnel / Cloudflare the app itself only sees http, so
 * trust X-Forwarded-Proto first. Over plain http (e.g. the Tailscale IP http://100.x.x.x:8090) a Secure cookie is
 * silently dropped by the browser and the login form just comes back, so Secure is only set when the request is https.
 */
export function isHttps(req: { headers: Headers; url: string }): boolean {
  const fwd = req.headers.get("x-forwarded-proto")?.split(",")[0]?.trim().toLowerCase();
  if (fwd) return fwd === "https";
  return req.url.startsWith("https:");
}

export function cookieOptions(secure: boolean) {
  return {
    httpOnly: true, // page scripts can't read it
    secure, // only over https, otherwise the browser would drop the cookie (see isHttps)
    sameSite: "lax" as const, // not sent on cross-site POSTs: blocks CSRF on Server Actions
    path: "/",
    maxAge: SESSION_DAYS * DAY,
  };
}

/** Only same-site relative paths, so /login?next=https://evil.example can't bounce you elsewhere. */
export function safeNext(next: string | null | undefined): string {
  if (!next || !next.startsWith("/") || next.startsWith("//") || next.startsWith("/\\")) return "/";
  if (next.startsWith("/login") || next.startsWith("/auth/")) return "/";
  return next;
}

/**
 * 303 redirect with a RELATIVE Location. Behind Cloudflare + Caddy the server may see its own internal host
 * (e.g. localhost:3000) in request.url; a relative Location always stays on the domain the browser used.
 */
export function seeOther(location: string): Response {
  return new Response(null, { status: 303, headers: { Location: location, "Cache-Control": "no-store" } });
}
