import Link from "next/link";
import { ArrowRight, BrainCircuit, Check, Snowflake } from "lucide-react";
import { Mascot } from "@/components/mascot";
import { StreakFlame } from "./streak-flame";
import type { Habit, HabitDayState } from "@/lib/types";
import { cn } from "@/lib/utils";

const DAY_LABEL: Record<HabitDayState, string> = {
  active: "recalled something", frozen: "covered by a freeze", rest: "rest day", missed: "missed", today: "today, not done yet",
};
const weekday = (iso: string) => "SMTWTFS"[new Date(`${iso}T00:00:00Z`).getUTCDay()];

/** Words for a milestone day. Plain and adult: what the number means, not confetti. */
export function milestoneLine(n: number) {
  if (n < 7) return `${n} days in a row. The habit is forming.`;
  if (n < 30) return `${n} days in a row. That's how a routine gets built.`;
  if (n < 100) return `${n} days in a row. You've practised recall on more days than most people ever do.`;
  return `${n} days in a row. This is part of who you are now.`;
}

/**
 * The streak (Server Component). As Duolingo learned, the STREAK is kept by two minutes of real recall (one card
 * answered right); the bigger daily GOAL is a separate card. Freezes are earned, never bought, and a broken streak is a
 * fresh start, not a loss screen. Built to share a row with the calendar, so it stays readable at ~150px wide.
 */
export function StreakCard({ h, className }: { h: Habit; className?: string }) {
  const s = h.streak;
  const week = h.recent.slice(-7);
  return (
    <section aria-labelledby="streak-h" className={cn("glass relative flex flex-col overflow-hidden rounded-3xl p-3 sm:p-5", s.milestone && "ring-1 ring-flame/50", className)}>
      <div aria-hidden className={cn("pointer-events-none absolute -left-12 -top-14 size-44 rounded-full blur-2xl", s.kept_today ? "bg-flame/25" : "bg-white/[0.04]")} />
      <div className="relative flex items-center gap-2 sm:gap-3">
        <StreakFlame lit={s.kept_today || s.current > 0} className={cn("h-11 w-10 sm:h-16 sm:w-14", !s.kept_today && s.current > 0 && "opacity-60")} />
        <div className="min-w-0 leading-none">
          <div className={cn("font-[family-name:var(--font-display)] text-[34px] font-black tabular-nums sm:text-5xl", s.current > 0 ? "gradient-warm" : "text-muted-foreground")}>{s.current}</div>
          <h2 id="streak-h" className="mt-1 text-xs font-extrabold sm:text-sm">day streak</h2>
        </div>
      </div>

      <p className={cn("relative mt-2 text-[11px] font-semibold leading-snug sm:mt-3 sm:text-sm", s.kept_today ? "text-primary" : "text-muted-foreground")}>
        {s.kept_today ? <span className="inline-flex items-center gap-1"><Check className="size-3.5" strokeWidth={3} /> Kept for today</span>
          : s.current > 0 ? "1 review card keeps it" : "1 right answer starts it"}
      </p>

      {/* the next milestone, close enough to want (goal-gradient: effort rises as the goal gets near) */}
      {s.next_milestone && s.current > 0 && (
        <div className="relative mt-3" title={`Next milestone: ${s.next_milestone} days`}>
          <div className="mb-1 flex items-baseline justify-between gap-1 text-[10px] font-bold text-muted-foreground sm:text-xs">
            <span>next: {s.next_milestone}</span><span>{s.next_milestone - s.current}d to go</span>
          </div>
          <div className="h-1.5 overflow-hidden rounded-full bg-white/[0.07] sm:h-2">
            <div className="bar-fill h-full rounded-full bg-warm" style={{ width: `${Math.min(100, Math.round((s.current / s.next_milestone) * 100))}%` }} />
          </div>
        </div>
      )}

      <p className="relative mt-3 hidden text-xs text-muted-foreground sm:block">{h.month.active_days} of {h.month.days_so_far} days active this month</p>

      {/* this week: one missed day is not a cliff */}
      <ol aria-label="Last 7 days" className="relative mt-auto flex justify-between pt-3">
        {week.map((d, i) => (
          <li key={d.day} title={`${d.day}: ${DAY_LABEL[d.state]}`} className="flex flex-col items-center gap-1">
            <span className={cn("pop grid size-[15px] place-items-center rounded-full sm:size-7",
              d.state === "active" && "bg-warm text-white",
              d.state === "frozen" && "bg-sky-400/80 text-white",
              d.state === "rest" && "border border-dashed border-white/20",
              d.state === "missed" && "bg-white/[0.07]",
              d.state === "today" && "bg-white/[0.06] ring-2 ring-flame/70")} style={{ ["--d" as string]: `${i * 0.05}s` }}>
              {d.state === "active" && <Check className="size-2 sm:size-4" strokeWidth={4} />}
              {d.state === "frozen" && <Snowflake className="size-2 sm:size-4" strokeWidth={3} />}
            </span>
            <span aria-hidden className="text-[9px] font-bold text-muted-foreground sm:text-[10px]">{weekday(d.day)}</span>
            <span className="sr-only">{d.day}: {DAY_LABEL[d.state]}</span>
          </li>
        ))}
      </ol>

      <div className="relative mt-2.5 flex flex-wrap items-center justify-between gap-x-2 gap-y-1 border-t border-white/[0.07] pt-2.5 text-[10px] text-muted-foreground sm:text-xs"
        title={`A freeze covers a missed day automatically. You earn one every 7 streak days and can hold ${s.freezes_max}.`}>
        <span className="inline-flex items-center gap-0.5">
          {Array.from({ length: s.freezes_max }, (_, i) => (
            <Snowflake key={i} aria-hidden className={cn("size-3 sm:size-3.5", i < s.freezes ? "text-sky-300" : "text-white/15")} />
          ))}
          <span className="ml-1">{s.freezes}/{s.freezes_max}<span className="hidden sm:inline"> freezes</span></span>
        </span>
        <span>best {s.best}</span>
      </div>
    </section>
  );
}

/** A ring that fills as today's goal gets done. */
function Ring({ value, total }: { value: number; total: number }) {
  const r = 22, c = 2 * Math.PI * r, frac = total ? value / total : 1;
  return (
    <svg viewBox="0 0 56 56" className="size-14 shrink-0 -rotate-90" aria-hidden>
      <defs>
        <linearGradient id="goal-ring" x1="0" y1="0" x2="1" y2="1"><stop offset="0" stopColor="#7cf5b4" /><stop offset="1" stopColor="#3ddc84" /></linearGradient>
      </defs>
      <circle cx="28" cy="28" r={r} fill="none" stroke="rgb(255 255 255 / 0.08)" strokeWidth="6" />
      <circle cx="28" cy="28" r={r} fill="none" stroke="url(#goal-ring)" strokeWidth="6" strokeLinecap="round"
        strokeDasharray={c} strokeDashoffset={c * (1 - frac)} style={{ transition: "stroke-dashoffset 1s cubic-bezier(.22,1,.36,1)" }} />
    </svg>
  );
}

const Tick = ({ on }: { on: boolean }) => (
  <span className={cn("grid size-6 shrink-0 place-items-center rounded-full transition-colors", on ? "bg-primary text-primary-foreground shadow-[0_2px_0_0_var(--primary-shade)]" : "border-2 border-white/15")}>
    {on && <Check className="size-3.5" strokeWidth={3.5} />}
  </span>
);

/** Today's goal: the due reviews plus one lesson step in every path. */
export function DailyGoalCard({ h }: { h: Habit }) {
  const g = h.goal;
  const reviewsDone = !g.reviews.target || g.reviews.done >= g.reviews.target;
  const steps = g.tracks.filter((t) => t.state !== "none");
  const total = 1 + steps.length;
  const value = (reviewsDone ? 1 : 0) + steps.filter((t) => t.state === "done").length;
  const reviewPct = g.reviews.target ? Math.min(100, Math.round((g.reviews.done / g.reviews.target) * 100)) : 100;
  return (
    <section aria-labelledby="goal-h" className={cn("glass relative overflow-hidden rounded-3xl p-4 sm:p-5", g.met && "ring-1 ring-primary/40")}>
      <div className="flex items-center gap-3.5">
        <div className="relative grid place-items-center">
          <Ring value={value} total={total} />
          <span className="absolute font-[family-name:var(--font-display)] text-sm font-black tabular-nums">{value}/{total}</span>
        </div>
        <div className="min-w-0 flex-1">
          <h2 id="goal-h" className="text-lg font-extrabold leading-tight">{g.met ? "Daily goal complete" : "Today's goal"}</h2>
          <p className="text-sm text-muted-foreground">{g.met ? "Everything for today is done. Rest is part of learning." : "Reviews first, then one step in every path."}</p>
        </div>
        {g.met && <Mascot mood="cheer" size={52} decorative className="hidden sm:block" />}
      </div>
      <ul className="mt-4 space-y-2 text-sm">
        <li>
          <Link href="/review" className="group flex items-center gap-3 rounded-2xl border border-white/[0.07] bg-white/[0.03] px-3 py-2.5 transition-colors hover:border-violet/40 hover:bg-violet/[0.07]">
            <Tick on={reviewsDone} />
            <BrainCircuit className="wiggle-on-hover size-4 shrink-0 text-violet" />
            <span className="min-w-0 flex-1">
              <span className="flex items-baseline justify-between gap-2">
                <span className="font-semibold">Review cards</span>
                <span className="font-mono text-xs text-muted-foreground">{g.reviews.target ? `${g.reviews.done}/${g.reviews.target}` : "none due"}</span>
              </span>
              <span className="mt-1.5 block h-2 overflow-hidden rounded-full bg-white/[0.07]">
                <span className="bar-fill block h-full rounded-full bg-gradient-to-r from-violet-400 to-fuchsia-400" style={{ width: `${reviewPct}%` }} />
              </span>
            </span>
            <ArrowRight className="size-4 shrink-0 text-muted-foreground transition-transform group-hover:translate-x-0.5" />
          </Link>
        </li>
        {g.tracks.map((t) => (
          <li key={t.track}>
            <a href={`#track-${t.track}`} className="group flex items-center gap-3 rounded-2xl border border-white/[0.07] bg-white/[0.03] px-3 py-2.5 transition-colors hover:border-primary/40 hover:bg-primary/[0.06]">
              <Tick on={t.state === "done"} />
              <span className={cn("min-w-0 flex-1 truncate font-semibold", t.state === "done" && "text-muted-foreground line-through decoration-white/30")}>One lesson step · {t.label}</span>
              <span className={cn("shrink-0 rounded-full px-2.5 py-0.5 text-xs font-bold",
                t.state === "done" ? "bg-primary/15 text-primary" : t.state === "open" ? "bg-warn/15 text-warn" : "text-muted-foreground")}>
                {t.state === "done" ? "done" : t.state === "open" ? "to do" : "nothing today"}
              </span>
            </a>
          </li>
        ))}
      </ul>
    </section>
  );
}
