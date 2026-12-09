import type { Metadata } from "next";
import Link from "next/link";
import { Suspense } from "react";
import { Bug, CheckCircle2, Circle, Code2, Eye } from "lucide-react";
import { ApiProblem } from "@/components/api-problem";
import { Badge } from "@/components/ui/badge";
import { Skeleton } from "@/components/ui/skeleton";
import { attempt, getKatas } from "@/lib/api";
import type { KataSummary } from "@/lib/types";

export const metadata: Metadata = { title: "Code katas" };

export default function KatasPage() {
  return (
    <div className="mx-auto max-w-3xl">
      <header className="mb-8">
        <div className="eyebrow mb-3 flex items-center gap-2 !text-primary"><Code2 className="size-3.5" /> Code katas · 10-30 minutes each</div>
        <h1 className="text-4xl font-semibold tracking-tight"><span className="gradient-text">Find the bug, prompt the fix</span></h1>
        <p className="mt-3 max-w-2xl text-muted-foreground">
          Katas marked with a bug icon are real ML code with one realistic bug and a bug report from a teammate. Read the code and
          the failing tests, click the line with the bug, and write the fix as a prompt. An AI applies only what your prompt says,
          then the tests run and decide the pass. All of it happens in the browser. Prefer to type the code yourself? Every kata
          also has a &quot;Write it yourself&quot; mode.
        </p>
      </header>
      <Suspense fallback={<div className="space-y-4">{[0, 1, 2].map((i) => <Skeleton key={i} className="h-40 rounded-2xl" />)}</div>}><Library /></Suspense>
    </div>
  );
}

function Row({ k }: { k: KataSummary }) {
  const p = k.progress;
  return (
    <li>
      <Link href={`/katas/${k.id}`} className="flex items-start gap-3 rounded-xl px-3 py-3 transition-colors hover:bg-white/[0.04]">
        {p.passed ? <CheckCircle2 className="mt-0.5 size-5 shrink-0 text-primary" aria-label="passed" /> : <Circle className="mt-0.5 size-5 shrink-0 text-muted-foreground" aria-label="not passed yet" />}
        <div className="min-w-0 flex-1">
          <div className="flex items-center gap-1.5 font-medium leading-snug">{k.debug_title && <Bug className="size-3.5 shrink-0 text-amber-300" aria-label="has a bug hunt" />}{k.debug_title ?? k.title}</div>
          <div className="mt-1 text-xs text-muted-foreground">{k.debug_title ? `${k.title} · ` : ""}{k.topic}</div>
          <div className="mt-2 flex flex-wrap gap-1.5">
            <Badge variant="outline">{k.minutes} min</Badge>
            <Badge variant="outline">{"●".repeat(k.difficulty)}{"○".repeat(3 - k.difficulty)}</Badge>
            {k.requires.map((r) => <Badge key={r} variant="info">{r}</Badge>)}
            {!p.passed && p.attempts > 0 && <Badge variant="warn">{p.attempts} {p.attempts === 1 ? "run" : "runs"} submitted</Badge>}
            {p.solution_revealed && <Badge variant="violet"><Eye className="size-3" /> solution seen</Badge>}
          </div>
        </div>
      </Link>
    </li>
  );
}

async function Library() {
  const [data, err] = await attempt(getKatas());
  if (!data) return <ApiProblem error={err} />;
  const all = data.levels.flatMap((l) => l.katas);
  const done = all.filter((k) => k.progress.passed).length;
  return (
    <>
      <p className="mb-4 text-sm text-muted-foreground">{done}/{all.length} passed{data.current_level ? ` · you are on level ${data.current_level}` : ""}</p>
      {!data.tracking && (
        <p role="status" className="mb-6 rounded-xl border border-warn/30 bg-warn/5 px-4 py-3 text-sm text-warn">
          Progress is not saved yet: the kata_progress migration has not been applied on the server. You can still read and solve every kata.
        </p>
      )}
      <div className="space-y-6">
        {data.levels.map((lv) => (
          <section key={lv.level} className="glass rounded-2xl p-4 sm:p-5">
            <h2 className="mb-2 flex flex-wrap items-baseline gap-2 px-3 text-lg font-semibold">
              Level {lv.level} · {lv.title}
              {data.current_level === lv.level && <Badge variant="primary">your level</Badge>}
              {data.current_level !== null && lv.level > data.current_level && <Badge variant="outline">ahead of your level</Badge>}
            </h2>
            <ul className="divide-y divide-white/[0.05]">{lv.katas.map((k) => <Row key={k.id} k={k} />)}</ul>
          </section>
        ))}
      </div>
    </>
  );
}
