import type { Metadata } from "next";
import { Suspense } from "react";
import { BrainCircuit } from "lucide-react";
import { ApiProblem } from "@/components/api-problem";
import { Mascot } from "@/components/mascot";
import { ReviewSession } from "@/components/mastery/review-session";
import { Skeleton } from "@/components/ui/skeleton";
import { attempt, getMastery, getReviews } from "@/lib/api";

export const metadata: Metadata = { title: "Review" };
export const maxDuration = 120; // the optional AI check is an LLM call made by a Server Action on this route

export default function ReviewPage() {
  return (
    <div className="mx-auto max-w-3xl">
      <header className="mb-6 flex items-center gap-4 sm:mb-8">
        <Mascot mood="nudge" className="size-16 sm:size-20" />
        <div className="min-w-0">
          <div className="eyebrow mb-1 flex items-center gap-2 !text-violet"><BrainCircuit className="size-3.5" /> Spaced review</div>
          <h1 className="text-3xl tracking-tight sm:text-4xl"><span className="gradient-text">Quiz yourself, then learn</span></h1>
          <p className="mt-1 text-sm text-muted-foreground">Five quick questions. Pulling an answer from memory is what makes it stick.</p>
        </div>
      </header>
      {/* the why, for whoever wants it, without pushing the first question below the fold on a phone */}
      <details className="group mb-5 rounded-2xl border border-white/[0.07] bg-white/[0.02] px-4 py-2.5 text-sm text-muted-foreground">
        <summary className="cursor-pointer select-none font-semibold text-foreground/80 marker:text-muted-foreground">How review works</summary>
        <p className="mt-2 leading-relaxed">
          Questions from your chapters, primary sources and weekly teach-back, scheduled at growing intervals. Retrieving an answer from
          memory is what builds durable knowledge; rereading only feels like it does. Each card is a quick question that changes every time you see it: pick one,
          true/false, select all that apply, match the pairs, or write the answer. Missed cards are reshuffled back into the round. Five cards a day. If more than 50 overdue cards pile up, new lessons lock and you can keep reviewing past five until they unlock.
        </p>
      </details>
      <Suspense fallback={<Skeleton className="h-96 rounded-2xl" />}><Session /></Suspense>
    </div>
  );
}

async function Session() {
  const [[cards, err], [mastery]] = await Promise.all([attempt(getReviews(5)), attempt(getMastery())]);
  if (!cards) return <ApiProblem error={err} />;
  return (
    <>
      {mastery && (
        <p className="mb-4 text-sm text-muted-foreground">
          {mastery.reviews.active} active cards · {mastery.reviews.next_7_days} due in the next 7 days · 30-day retention{" "}
          {mastery.reviews.retention_30d === null ? "–" : `${Math.round(mastery.reviews.retention_30d * 100)}%`}
        </p>
      )}
      <ReviewSession key={cards.map((c) => c.id).join()} initial={cards} waiting={mastery?.reviews.due ?? 0} />{/* remount on "another round" */}
    </>
  );
}
