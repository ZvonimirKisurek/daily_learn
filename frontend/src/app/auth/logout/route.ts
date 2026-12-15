import { NextResponse } from "next/server";
import { SESSION_COOKIE, cookieOptions, isHttps } from "@/lib/session";

/** POST /auth/logout: forgets the login on THIS browser. (To log out every device, change BASIC_AUTH_PASSWORD.) */
export async function POST(req: Request) {
  const res = new NextResponse(null, { status: 303, headers: { Location: "/login?out=1", "Cache-Control": "no-store" } });
  res.cookies.set(SESSION_COOKIE, "", { ...cookieOptions(isHttps(req)), maxAge: 0 });
  return res;
}
