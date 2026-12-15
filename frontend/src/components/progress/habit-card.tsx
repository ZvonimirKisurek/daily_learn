import Link from "next/link";
import { ArrowRight, BrainCircuit, Check, Flame, Snowflake, Sparkles, Sunrise } from "lucide-react";
import type { Habit, HabitDayState } from "@/lib/types";
import { cn } from "@/lib/utils";

const DAY_TONE: Record<HabitDayState, string> = {
  active: "bg-orange-400/80",
  frozen: "bg-sky-400/70",
  rest: "border border-dashed border-white/15",
  missed: "bg-white/[0.06]",
  today: "bg-white/[0.06] ring-1 ring-orange-400/60",
};
const DAY_LABEL: Record<HabitDayState, string> = {
  active: "recalled something", frozen: "covered by a freeze", rest: "rest day", missed: "missed", today: "today, not done yet",
};

/** Words for a milestone day. Plain and adult: what the number means, not confetti. */
function milestoneLine(n: number) {
  if (n < 7) return `${n} days in a row. The habit is forming.`;
  if (n < 30) return `${n} days in a row. That's how a routine gets built.`;
  if (n < 100) return `${n} days in a row. You've practised recall on more days than most people ever do.`;
  return `${n} days in a row. This is part of who you are now.`;
}

/**
 * The daily habit (Server Component). Two separate things, as Duolingo learned: the STREAK is kept by two minutes of
 * real recall (one card answered right), the GOAL is today's reviews plus one lesson task in every path.
 * Freezes are earned, never bought, and a broken streak is a fresh start, not a loss screen.
 */
export function HabitCard({ h }: { h: Habit }) {
  const s = h.streak;
  const g = h.goal;
  const reviewPct = g.reviews.target ? Math.min(100, Math.round((g.reviews.done / g.reviews.target) * 100)) : 100;
  return (
    <section aria-labelledby="habit-h" className={cn("glass relative overflow-hidden rounded-2xl p-5", s.milestone && "ring-1 ring-orange-400/40")}>
      <div aria-hidden className="pointer-events-none absolute -left-16 -top-20 size-56 rounded-full bg-gradient-to-br from-orange-400/15 to-transparent blur-2xl" />
      <div className="relative space-y-4">
        {/* streak */}
        <div className="flex flex-wrap items-start justify-between gap-3">
          <div className="flex items-center gap-3">
            <div className={cn("grid size-11 shrink-0 place-items-center rounded-xl", s.kept_today ? "bg-orange-400/15" : "bg-white/[0.05]")}>
              <Flame className={cn("size-6", s.kept_today ? "text-orange-400" : "text-muted-foreground")} />
            </div>
            <div className="leading-tight">
              <h2 id="habit-h" className="text-xl font-semibold tracking-tight">
                {s.current > 0 ? `${s.current}-day streak` : "Start a streak today"}
              </h2>
              <p className="mt-0.5 text-sm text-muted-foreground">
                {s.kept_today ? "Kept for today." : s.current > 0 ? "Answer one review card to keep it. It takes about 2 minutes." : "Answer one review card right. That's the whole minimum."}
              </p>
            </div>
          </div>
          <div className="flex items-center gap-1.5" title={`A freeze covers a missed day automatically. You earn one every 7 streak days and can hold ${s.freezes_max}.`}>
            {Array.from({ length: s.freezes_max }, (_, i) => (
              <Snowflake key={i} aria-hidden className={cn("size-4", i < s.freezes ? "text-sky-300" : "text-white/15")} />
            ))}
            <span className="ml-1 text-xs text-muted-foreground">
              {s.freezes}/{s.freezes_max} freezes{s.days_to_next_freeze ? ` · next in ${s.days_to_next_freeze}d` : ""}
            </span>
          </div>
        </div>

        {s.milestone && (
          <p className="flex items-start gap-2 rounded-xl border border-orange-400/30 bg-orange-400/[0.07] px-3.5 py-2.5 text-sm">
            <Sparkles className="mt-0.5 size-4 shrink-0 text-orange-300" /> {milestoneLine(s.milestone)}
          </p>
        )}
        {h.fresh_start && (
          <p className="flex items-start gap-2 rounded-xl border border-white/10 bg-white/[0.03] px-3.5 py-2.5 text-sm">
            <Sunrise className="mt-0.5 size-4 shrink-0 text-amber-200" />
            <span>
              Fresh start. Your last streak was {h.fresh_start.previous} days{h.fresh_start.best > h.fresh_start.previous ? ` (best ${h.fresh_start.best})` : ""}.
              What you learned is still there. One card today starts the next one.
            </span>
          </p>
        )}

        {/* the last 14 days, and this month: one missed day is not a cliff */}
        <div className="flex flex-wrap items-center justify-between gap-2">
          <ol aria-label="Last 14 days" className="flex gap-1">
            {h.recent.map((d) => (
              <li key={d.day} title={`${d.day}: ${DAY_LABEL[d.state]}`} className={cn("size-3.5 rounded-[4px]", DAY_TONE[d.state])}>
                <span className="sr-only">{d.day}: {DAY_LABEL[d.state]}</span>
              </li>
            ))}
          </ol>
          <span className="text-xs text-muted-foreground">
            {h.month.active_days} of {h.month.days_so_far} days active this month · best streak {s.best}
          </span>
        </div>

        {/* today's goal: reviews + one lesson task in every path */}
        <div className="rounded-xl border border-white/[0.08] bg-white/[0.02] p-3.5">
          <div className="mb-2.5 flex items-center justify-between gap-2">
            <span className="eyebrow">Today&apos;s goal</span>
            {g.met && <span className="inline-flex items-center gap-1 text-xs font-medium text-primary"><Check className="size-3.5" /> done for today</span>}
          </div>
          <ul className="space-y-2.5 text-sm">
            <li>
              <Link href="/review" className="group flex items-center gap-3">
                <BrainCircuit className="size-4 shrink-0 text-violet" />
                <span className="min-w-0 flex-1">
                  <span className="flex items-baseline justify-between gap-2">
                    <span>Review cards</span>
                    <span className="font-mono text-xs text-muted-foreground">
                      {g.reviews.target ? `${g.reviews.done}/${g.reviews.target}` : "none due"}
                    </span>
                  </span>
                  <span className="mt-1 block h-1.5 overflow-hidden rounded-full bg-white/[0.06]">
                    <span className="block h-full rounded-full bg-violet-400/80 transition-all" style={{ width: `${reviewPct}%` }} />
                  </span>
                </span>
                <ArrowRight className="size-3.5 shrink-0 text-muted-foreground transition-transform group-hover:translate-x-0.5" />
              </Link>
            </li>
            {g.tracks.map((t) => (
              <li key={t.track} className="flex items-center justify-between gap-3">
                <a href={`#track-${t.track}`} className="min-w-0 truncate underline-offset-4 hover:underline">One lesson step · {t.label}</a>
                <span className={cn("shrink-0 rounded-md px-2 py-0.5 text-xs",
                  t.state === "done" ? "bg-primary/15 text-primary" : t.state === "open" ? "bg-white/[0.06] text-foreground" : "text-muted-foreground")}>
                  {t.state === "done" ? "done" : t.state === "open" ? "waiting" : "nothing today"}
                </span>
              </li>
            ))}
          </ul>
        </div>
      </div>
    </section>
  );
}
