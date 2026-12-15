import type { Metadata } from "next";
import { Suspense } from "react";
import { LockKeyhole } from "lucide-react";
import { Button } from "@/components/ui/button";
import { safeNext } from "@/lib/session";

export const metadata: Metadata = { title: "Log in" };

const ERRORS: Record<string, string> = {
  wrong: "Wrong user name or password.",
  locked: "Too many wrong tries. Wait 15 minutes and try again.",
};

/** Log in once: the browser then stays logged in (see lib/session.ts). The form posts to /api/auth/login. */
type SearchParams = Promise<Record<string, string | string[] | undefined>>;

export default function LoginPage({ searchParams }: { searchParams: SearchParams }) {
  return (
    <div className="mx-auto mt-10 max-w-sm rounded-2xl border border-white/[0.08] bg-white/[0.02] p-6">
      <div className="mb-5 flex items-center gap-2 text-lg font-semibold">
        <LockKeyhole className="size-5 text-emerald-300" aria-hidden /> Log in
      </div>
      <Suspense fallback={null}>
        <LoginForm searchParams={searchParams} />
      </Suspense>
    </div>
  );
}

async function LoginForm({ searchParams }: { searchParams: SearchParams }) {
  const sp = await searchParams;
  const one = (v: string | string[] | undefined) => (Array.isArray(v) ? v[0] : v);
  const error = ERRORS[one(sp.error) ?? ""];
  const next = safeNext(one(sp.next));
  const out = one(sp.out) === "1";
  return (
    <form method="post" action="/api/auth/login" className="space-y-4">
      {error && <p role="alert" className="rounded-md bg-red-500/10 px-3 py-2 text-sm text-red-300">{error}</p>}
      {out && !error && <p className="rounded-md bg-white/[0.04] px-3 py-2 text-sm text-muted-foreground">You are logged out on this device.</p>}
      <input type="hidden" name="next" value={next} />
      <label className="block text-sm">
        <span className="mb-1 block text-muted-foreground">User name</span>
        <input name="user" autoComplete="username" required autoCapitalize="none" autoCorrect="off" spellCheck={false}
          className="h-11 w-full rounded-md border border-white/10 bg-black/30 px-3 text-base outline-none focus:border-emerald-400/60" />
      </label>
      <label className="block text-sm">
        <span className="mb-1 block text-muted-foreground">Password</span>
        <input name="password" type="password" autoComplete="current-password" required
          className="h-11 w-full rounded-md border border-white/10 bg-black/30 px-3 text-base outline-none focus:border-emerald-400/60" />
      </label>
      <Button type="submit" className="h-11 w-full">Log in</Button>
      <p className="text-xs text-muted-foreground">This browser stays logged in (for a year, renewed while you use it). Use Log out on shared devices.</p>
    </form>
  );
}
