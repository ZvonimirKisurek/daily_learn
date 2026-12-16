import { Suspense } from "react";
import { ApiProblem } from "@/components/api-problem";
import { MasteryCard } from "@/components/mastery/mastery-card";
import { MissionBoard } from "@/components/mission/mission-board";
import { PendingBriefing } from "@/components/mission/pending-briefing";
import { RestDay } from "@/components/mission/rest-day";
import { CommandCenterSkeleton } from "@/components/mission/skeletons";
import { WeeklyThemeCard } from "@/components/mission/weekly-theme-card";
import { LearningCalendar } from "@/components/calendar/learning-calendar";
import { Coach } from "@/components/progress/coach";
import { DailyGoalCard, StreakCard } from "@/components/progress/habit-card";
import { LevelCard } from "@/components/progress/level-card";
import { SkillProgress } from "@/components/skills/skill-progress";
import Link from "next/link";
import { attempt, getDoneDays, getHabit, getHistory, getMastery, getNext, getPaths, getProgress } from "@/lib/api";
import { TRACK_ACCENT, TRACK_LABEL, TRACK_SHORT, TRACKS, type Track } from "@/lib/tracks";
import type { NextLesson, Progress } from "@/lib/types";
import { cn, longDate } from "@/lib/utils";

/**
 * The Command Center: every path the learner takes (/paths), each at the lesson where you stopped. Lessons go in order: the oldest unfinished
 * day comes first, and today's lesson appears only once every earlier one is finished (/api/next).
 *   - This page and <CommandCenter> are Server Components: they call the API on the server (token stays secret,
 *     no client waterfall), and their output is HTML streamed to the browser.
 *   - Only the pieces that need interactivity are Client Components: MissionBoard (optimistic checkboxes),
 *     PendingBriefing (polling), SkillProgress (Recharts). They receive server data as serialisable props.
 */
export default function Page() {
  return (
    <Suspense fallback={<CommandCenterSkeleton />}>
      <CommandCenter />
    </Suspense>
  );
}

async function CommandCenter() {
  // which paths the learner takes (falls back to all of them if the API is older), then each path's lesson + progress;
  // the habit, mastery and calendar data are optional (the page still works if they fail)
  const [paths] = await attempt(getPaths());
  const tracks: Track[] = paths ? paths.filter((p) => p.active).map((p) => p.track) : TRACKS;
  const [[data, err], [mastery], [habit], [calendar]] = await Promise.all([
    attempt(Promise.all(tracks.map((t) => Promise.all([getNext(t), getProgress(t)])))), attempt(getMastery()), attempt(getHabit()),
    attempt(Promise.all(tracks.map(async (t) => { const [days, done] = await Promise.all([getHistory(t), getDoneDays(t)]); return { track: t, days, done }; })))]);
  if (!data) return <ApiProblem error={err} />;
  const ai = data[0][0];  // any path's /next carries the date, the skills and (on the AI path) the weekly theme
  const theme = data.find((_, i) => tracks[i] === "ai")?.[0].weekly_theme;
  return (
    <div className="grid grid-cols-1 gap-8 lg:grid-cols-[minmax(0,1fr)_380px]">
      <div className="space-y-12">
        <div className="space-y-4 sm:space-y-5">
          <Coach habit={habit} mastery={mastery}>
            <p className="mb-1.5 flex flex-wrap items-baseline justify-between gap-x-3 gap-y-0.5 text-[11px] font-semibold uppercase tracking-wider text-muted-foreground">
              <span>{longDate(ai.today)}</span>
              <Link href="/paths" className="tap normal-case tracking-normal underline-offset-4 hover:text-foreground hover:underline">
                {tracks.map((t) => TRACK_SHORT[t]).join(" + ")} · change
              </Link>
            </p>
          </Coach>
          {/* the streak and the calendar share one row, on phones too */}
          <div className="grid grid-cols-[minmax(0,5fr)_minmax(0,7fr)] gap-3 sm:gap-4">
            {habit && <StreakCard h={habit} className="rise [--d:.08s]" />}
            {calendar && <LearningCalendar tracks={calendar} today={ai.today} className={cn("rise [--d:.14s]", !habit && "col-span-2")} />}
          </div>
          {habit && <div className="rise [--d:.2s]"><DailyGoalCard h={habit} /></div>}
          {mastery && <div className="rise [--d:.26s]"><MasteryCard m={mastery} /></div>}
        </div>
        {tracks.map((t, i) => <TrackLesson key={t} track={t} next={data[i][0]} progress={data[i][1]} />)}
        {theme && <WeeklyThemeCard weekly={theme} today={ai.today} />}
      </div>
      {/* One skill graph per track */}
      <aside className="space-y-6 lg:self-start">
        {tracks.map((t) => (
          <SkillProgress key={t} skills={ai.skills.filter((s) => s.track === t)} title={`${TRACK_SHORT[t]} skill matrix`}
            accent={TRACK_ACCENT[t]} />
        ))}
      </aside>
    </div>
  );
}

function TrackLesson({ track, next, progress }: { track: Track; next: NextLesson; progress: Progress }) {
  const behind = next.unfinished - (next.mode === "today" ? 1 : 0);
  return (
    <section id={`track-${track}`} className="scroll-mt-20 space-y-5" aria-label={TRACK_LABEL[track]}>
      <div className="flex flex-wrap items-baseline justify-between gap-2 border-b border-white/[0.07] pb-2">
        <h2 className={cn("text-xl font-extrabold tracking-tight", track === "pm" ? "text-amber-200" : "text-primary")}>{TRACK_LABEL[track]}</h2>
        <span className="font-mono text-[11px] text-muted-foreground">
          {next.mode === "continue" ? `continuing where you stopped${behind > 1 ? ` · ${behind} lessons to catch up` : ""}` : "up to date"}
        </span>
      </div>
      {/* the lesson first: it is what you came for; the level card (progress, exam) under it */}
      {next.state === "ready" && next.briefing
        ? <MissionBoard briefing={next.briefing} heading={next.mode === "continue" ? `Continue · ${longDate(next.date)}` : "Today's Lesson"} />
        : next.state === "rest" ? <RestDay track={track} /> : <PendingBriefing track={track} />}
      <LevelCard progress={progress} />
    </section>
  );
}
