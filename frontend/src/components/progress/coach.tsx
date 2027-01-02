import Link from "next/link";
import { ArrowRight } from "lucide-react";
import { Mascot, type MascotMood } from "@/components/mascot";
import { buttonVariants } from "@/components/ui/button";
import type { Habit, Mastery } from "@/lib/types";
import { cn } from "@/lib/utils";
import { milestoneLine } from "./habit-card";

interface Line { mood: MascotMood; title: string; body?: string; cta?: { href: string; label: string } }

/**
 * What the coach says right now. One clear next action, the smallest one that keeps the habit (cue -> tiny action ->
 * visible reward), in plain words. No guilt, no loss screens.
 */
function coachLine(h: Habit | null, m: Mastery | null): Line {
  if (!h) return { mood: "happy", title: "Welcome back!", body: "Your lessons are below, picking up where you stopped." };
  const s = h.streak;
  const g = h.goal;
  if (m?.gate.locked)
    return { mood: "nudge", title: "Last week's retrospective first.", body: "New lessons unlock once you hand it in.", cta: { href: `/retro?week=${m.retro.week_start}`, label: "Open the retrospective" } };
  if (s.milestone) return { mood: "cheer", title: `${s.milestone}-day streak!`, body: milestoneLine(s.milestone), cta: g.met ? undefined : { href: "/review", label: "Keep going" } };
  if (h.fresh_start && !s.kept_today)
    return { mood: "nudge", title: "Fresh start today.", body: `Your last streak was ${h.fresh_start.previous} days. What you learned is still there. One card starts the next one.`, cta: { href: "/review", label: "Answer one card" } };
  if (!s.kept_today)
    return s.current > 0
      ? { mood: "nudge", title: `Keep your ${s.current}-day streak alive!`, body: "One review card does it. About 2 minutes.", cta: { href: "/review", label: "Keep my streak" } }
      : { mood: "nudge", title: "Start a streak today!", body: "Answer one review card right. That's the whole minimum.", cta: { href: "/review", label: "Start my streak" } };
  if (g.met) return { mood: "cheer", title: "All done for today!", body: "Sleep is when memories settle. See you tomorrow." };
  const reviewsLeft = g.reviews.target - g.reviews.done;
  const open = g.tracks.find((t) => t.state === "open");
  return {
    mood: "happy", title: "Streak safe for today!",
    body: reviewsLeft > 0 ? `${reviewsLeft} more review card${reviewsLeft === 1 ? "" : "s"} to hit today's goal.` : open ? `One step in ${open.label} hits today's goal.` : "Nice work.",
    cta: reviewsLeft > 0 ? { href: "/review", label: "Finish reviews" } : open ? { href: `#track-${open.track}`, label: "Next lesson step" } : undefined,
  };
}

/** The Command Center's hero: the mascot and one line of coaching with a big, obvious next step. */
export function Coach({ habit, mastery, children }: { habit: Habit | null; mastery: Mastery | null; children?: React.ReactNode }) {
  const line = coachLine(habit, mastery);
  return (
    <section aria-label="Your coach" className="rise flex items-center gap-3 sm:gap-5">
      <Mascot mood={line.mood} className="size-20 sm:size-28" />
      <div className="bubble min-w-0 flex-1 p-3.5 sm:p-5">
        {children}
        <p className="font-[family-name:var(--font-display)] text-lg font-extrabold leading-tight sm:text-2xl">{line.title}</p>
        {line.body && <p className="mt-1 text-sm text-muted-foreground sm:text-[15px]">{line.body}</p>}
        {line.cta && (
          <Link href={line.cta.href} className={cn(buttonVariants({ size: "lg" }), "mt-3 w-full sm:w-auto")}>
            {line.cta.label} <ArrowRight />
          </Link>
        )}
      </div>
    </section>
  );
}
