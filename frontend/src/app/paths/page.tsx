import type { Metadata } from "next";
import Link from "next/link";
import { Suspense } from "react";
import { BrainCircuit, KanbanSquare, Milestone } from "lucide-react";
import { ApiProblem } from "@/components/api-problem";
import { PathToggle } from "@/components/paths/path-toggle";
import { Badge } from "@/components/ui/badge";
import { Skeleton } from "@/components/ui/skeleton";
import { attempt, getPaths } from "@/lib/api";
import { withTrack } from "@/lib/tracks";
import { cn } from "@/lib/utils";

export const metadata: Metadata = { title: "Your paths" };

const ICON = { ai: BrainCircuit, pm: KanbanSquare } as const;

export default function PathsPage() {
  return (
    <div className="mx-auto max-w-3xl">
      <header className="mb-8">
        <div className="eyebrow mb-3 flex items-center gap-2"><Milestone className="size-3.5" /> Learning paths</div>
        <h1 className="text-4xl font-semibold tracking-tight"><span className="gradient-text">Choose what you are becoming</span></h1>
        <p className="mt-3 max-w-2xl text-muted-foreground">
          Each path is its own career ladder: daily lessons, a level exam to move up, a skill matrix, a feed and review cards. Take one or
          several. Pausing a path keeps everything you earned; its lessons stop and its review cards wait until you take it again.
        </p>
      </header>
      <Suspense fallback={<div className="space-y-4">{[0, 1].map((i) => <Skeleton key={i} className="h-40 rounded-2xl" />)}</div>}><Paths /></Suspense>
    </div>
  );
}

async function Paths() {
  const [paths, err] = await attempt(getPaths());
  if (!paths) return <ApiProblem error={err} />;
  return (
    <div className="space-y-4">
      {paths.map((p) => {
        const Icon = ICON[p.track];
        return (
          <section key={p.track} className={cn("glass rounded-2xl p-5", p.active && (p.track === "pm" ? "ring-1 ring-amber-400/30" : "ring-1 ring-primary/30"))}>
            <div className="flex flex-wrap items-start justify-between gap-4">
              <div className="min-w-0 space-y-1.5">
                <h2 className={cn("flex items-center gap-2 text-lg font-semibold", p.track === "pm" ? "text-amber-200" : "text-primary")}>
                  <Icon className="size-5" /> {p.label}
                </h2>
                <p className="text-sm text-muted-foreground">{p.blurb}</p>
                <div className="flex flex-wrap items-center gap-2 pt-1 text-sm">
                  <Badge variant="outline">Level {p.level} of {p.levels_total}</Badge>
                  <Badge variant="outline">{p.tier_name}</Badge>
                  <span className="text-muted-foreground">{p.level_title}</span>
                </div>
                <p className="pt-1 text-sm">
                  <Link href={withTrack("/path", p.track)} className="tap text-info underline-offset-4 hover:underline">See the whole path</Link>
                  {!p.placement_taken && (
                    <> · <Link href={withTrack("/exam/placement", p.track)} className="tap text-info underline-offset-4 hover:underline">Take the placement exam</Link> to skip what you know</>
                  )}
                </p>
              </div>
              <PathToggle track={p.track} active={p.active} />
            </div>
          </section>
        );
      })}
      <p className="text-sm text-muted-foreground">More paths (such as software engineering leadership) can be added later; each one is a level ladder, a placement exam and a source list.</p>
    </div>
  );
}
