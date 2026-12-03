import type { Metadata } from "next";
import { Suspense } from "react";
import { ClipboardCheck } from "lucide-react";
import { ApiProblem } from "@/components/api-problem";
import { AuditReview } from "@/components/audit/audit-review";
import { attempt, getAuditItem, getAuditQueue } from "@/lib/api";

export const metadata: Metadata = { title: "Content audit" };

/** The sampled human review queue (docs/REFACTOR_PLAN.md 5.3). One item at a time: content, checklist, verdict. */
export default function AuditPage({ searchParams }: { searchParams: Promise<{ i?: string }> }) {
  return (
    <div className="mx-auto max-w-3xl">
      <header className="mb-6">
        <div className="eyebrow mb-3 flex items-center gap-2"><ClipboardCheck className="size-3.5" /> Content audit</div>
        <h1 className="text-3xl font-semibold tracking-tight">Review queue</h1>
        <p className="mt-2 text-sm text-muted-foreground">
          Every item an automated check flagged, every open must-pass rubric, and a sample of the rest. Tick what holds, pick a verdict,
          note the minutes spent. Nothing here edits the lesson: a &quot;fix&quot; or &quot;reject&quot; marks it for repair.
        </p>
      </header>
      <Suspense fallback={<p className="text-sm text-muted-foreground">Loading the queue…</p>}><Queue searchParams={searchParams} /></Suspense>
    </div>
  );
}

async function Queue({ searchParams }: { searchParams: Promise<{ i?: string }> }) {
  const [queue, err] = await attempt(getAuditQueue());
  if (!queue) return <ApiProblem error={err} />;
  const idx = Math.min(Math.max(Number((await searchParams).i) || 0, 0), Math.max(queue.length - 1, 0));
  const item = queue[idx];
  const [content] = item ? await attempt(getAuditItem(item.type, item.id)) : [null];
  if (!item) return <p>Nothing left to review.</p>;
  return <AuditReview key={`${item.type}:${item.id}`} item={item} content={content} index={idx} total={queue.length} />;
}
