import type { Metadata } from "next";
import Link from "next/link";
import { Suspense } from "react";
import { CheckCircle2, Circle, Code2, Eye } from "lucide-react";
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
        <div className="eyebrow mb-3 flex items-center gap-2 !text-primary"><Code2 className="size-3.5" /> Code katas · 20-30 minutes each</div>
        <h1 className="text-4xl font-semibold tracking-tight"><span className="gradient-text">Write the code yourself</span></h1>
        <p className="mt-3 max-w-2xl text-muted-foreground">
          Hand-written exercises that follow the learning path: a task, a starter file, three hints, a test suite and a solution.
          You code on your own machine, run the tests and paste the output. Only the tests decide the pass, and every suite is
          proven against its solution, so a red test always means the code still needs work.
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
          <div className="font-medium leading-snug">{k.title}</div>
          <div className="mt-1 text-xs text-muted-foreground">{k.topic}</div>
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
