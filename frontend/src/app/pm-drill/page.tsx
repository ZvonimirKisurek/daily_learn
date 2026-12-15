import type { Metadata } from "next";
import { Suspense } from "react";
import { Calculator } from "lucide-react";
import { ApiProblem } from "@/components/api-problem";
import { MathDrillView } from "@/components/mastery/math-drill";
import { Skeleton } from "@/components/ui/skeleton";
import { attempt, getPmDrill } from "@/lib/api";

export const metadata: Metadata = { title: "PM drill" };

export default function PmDrillPage() {
  return (
    <div className="mx-auto max-w-3xl">
      <header className="mb-8">
        <div className="eyebrow mb-3 flex items-center gap-2 !text-amber-300"><Calculator className="size-3.5" /> Project Management katas · ~10 minutes</div>
        <h1 className="text-4xl font-semibold tracking-tight"><span className="gradient-text">The numbers behind the plan</span></h1>
        <p className="mt-3 max-w-2xl text-muted-foreground">
          Five calculations a project, program or portfolio manager does every week: earned value, the critical path and float, PERT estimates,
          expected monetary value, NPV and payback, WSJF, velocity. Work them on paper. They are generated and graded by code, so every answer key
          is exact. New topics unlock as you climb the Project Management path, and topics you miss come back in the next days&apos; drills.
        </p>
      </header>
      <Suspense fallback={<div className="space-y-4">{[0, 1, 2].map((i) => <Skeleton key={i} className="h-44 rounded-2xl" />)}</div>}><Drill /></Suspense>
    </div>
  );
}

async function Drill() {
  const [drill, err] = await attempt(getPmDrill());
  if (!drill) return <ApiProblem error={err} />;
  return (
    <>
      <p className="mb-4 text-sm text-muted-foreground">{drill.attempted}/{drill.total} attempted · {drill.correct} correct on the first try</p>
      <MathDrillView drill={drill} kind="pm" />
    </>
  );
}
