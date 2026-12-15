import { NextResponse } from "next/server";
import type { NextRequest } from "next/server";
import { RENEW_BELOW_DAYS, SESSION_COOKIE, authConfig, cookieOptions, isHttps, createSessionToken, safeEqual, verifySessionToken } from "@/lib/session";

/**
 * Password gate for the whole app, including Server Actions and /api/feed.
 *
 * Why it exists: this app has no user accounts, but its Server Actions can mark tasks complete and trigger LLM
 * generation (which costs money). On the public internet that must not be open. Set BASIC_AUTH_USER and
 * BASIC_AUTH_PASSWORD in the frontend's environment; when they are unset (local dev) the gate is off.
 *
 * How: you log in once on /login and get a signed, HttpOnly session cookie valid for a year (see lib/session.ts),
 * renewed automatically while you use the site. "Log out" in the menu clears it. An `Authorization: Basic` header
 * with the same user/password is still accepted, so scripts and `curl -u` keep working. Always serve over HTTPS.
 */
const PUBLIC = ["/login", "/auth/login", "/auth/logout"];

export async function proxy(request: NextRequest) {
  const cfg = authConfig();
  if (!cfg) return NextResponse.next();
  const { pathname, search } = request.nextUrl;
  if (PUBLIC.includes(pathname)) return NextResponse.next();

  const left = await verifySessionToken(request.cookies.get(SESSION_COOKIE)?.value, cfg.secret);
  if (left !== null) {
    const res = NextResponse.next();
    // Sliding expiry: keep an active browser logged in for good.
    if (left < RENEW_BELOW_DAYS * 86_400) res.cookies.set(SESSION_COOKIE, await createSessionToken(cfg.secret), cookieOptions(isHttps(request)));
    return res;
  }

  const [scheme, encoded] = (request.headers.get("authorization") ?? "").split(" ");
  if (scheme === "Basic" && encoded) {
    try {
      const decoded = atob(encoded);
      const i = decoded.indexOf(":");
      if (i > -1 && safeEqual(decoded.slice(0, i), cfg.user) && safeEqual(decoded.slice(i + 1), cfg.pass)) return NextResponse.next();
    } catch {
      /* malformed header: fall through */
    }
  }

  // A person opening a page goes to the login form; anything else (fetches, Server Actions) gets a plain 401.
  const wantsPage = request.method === "GET" && (request.headers.get("accept") ?? "").includes("text/html");
  if (wantsPage) {
    // Proxy redirects must be absolute; nextUrl is built from the Host header the browser sent, so it stays on the domain.
    const url = request.nextUrl.clone();
    url.pathname = "/login";
    url.search = pathname === "/" ? "" : `?${new URLSearchParams({ next: pathname + search })}`;
    return NextResponse.redirect(url, 303);
  }
  return new NextResponse("Authentication required", { status: 401 });
}

export const config = {
  // Everything except Next's static assets (which contain no data).
  matcher: ["/((?!_next/static|_next/image|favicon.ico).*)"],
};
