import { NextResponse } from "next/server";
import { SESSION_COOKIE, authConfig, cookieOptions, isHttps, createSessionToken, safeEqual, safeNext, seeOther } from "@/lib/session";

/**
 * POST /auth/login (the /login form). Checks the password once and sets the long-lived session cookie.
 * Brute force: every wrong attempt waits 1 s, and an IP with 10 wrong attempts in 15 minutes is locked out until the
 * window passes. (In-memory: one frontend container, so that is enough.)
 */
const WINDOW_MS = 15 * 60_000;
const MAX_FAILS = 10;
const fails = new Map<string, { n: number; since: number }>();

function clientIp(req: Request): string {
  return req.headers.get("cf-connecting-ip") ?? req.headers.get("x-forwarded-for")?.split(",")[0]?.trim() ?? "unknown";
}

function back(error: string, next: string): Response {
  const q = new URLSearchParams({ error });
  if (next !== "/") q.set("next", next);
  return seeOther(`/login?${q}`);
}

export async function POST(req: Request) {
  const cfg = authConfig();
  const form = await req.formData().catch(() => null);
  const next = safeNext(form?.get("next")?.toString());
  if (!cfg) return seeOther(next); // gate off (local dev)

  const ip = clientIp(req);
  const now = Date.now();
  const rec = fails.get(ip);
  if (rec && now - rec.since > WINDOW_MS) fails.delete(ip);
  if ((fails.get(ip)?.n ?? 0) >= MAX_FAILS) return back("locked", next);

  const user = form?.get("user")?.toString() ?? "";
  const pass = form?.get("password")?.toString() ?? "";
  if (!(safeEqual(user, cfg.user) && safeEqual(pass, cfg.pass))) {
    const r = fails.get(ip) ?? { n: 0, since: now };
    r.n += 1;
    fails.set(ip, r);
    if (fails.size > 10_000) fails.clear(); // memory guard
    await new Promise((ok) => setTimeout(ok, 1000));
    return back("wrong", next);
  }

  fails.delete(ip);
  const res = new NextResponse(null, { status: 303, headers: { Location: next, "Cache-Control": "no-store" } });
  res.cookies.set(SESSION_COOKIE, await createSessionToken(cfg.secret), cookieOptions(isHttps(req)));
  return res;
}
