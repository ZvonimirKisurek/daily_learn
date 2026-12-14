import { NextResponse } from "next/server";
import { SESSION_COOKIE, cookieOptions } from "@/lib/session";

/** POST /api/auth/logout: forgets the login on THIS browser. (To log out every device, change BASIC_AUTH_PASSWORD.) */
export async function POST() {
  const res = new NextResponse(null, { status: 303, headers: { Location: "/login?out=1", "Cache-Control": "no-store" } });
  res.cookies.set(SESSION_COOKIE, "", { ...cookieOptions(), maxAge: 0 });
  return res;
}
