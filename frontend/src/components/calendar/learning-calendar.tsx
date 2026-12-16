"use client";

import Link from "next/link";
import { useMemo, useState } from "react";
import { ChevronLeft, ChevronRight } from "lucide-react";
import { TRACK_SHORT, withTrack, type Track } from "@/lib/tracks";
import { cn } from "@/lib/utils";

const WEEKDAYS = ["M", "T", "W", "T", "F", "S", "S"];
const pad = (n: number) => String(n).padStart(2, "0");
const monthLabel = (y: number, m: number) =>
  new Intl.DateTimeFormat("en-US", { month: "short", year: "numeric", timeZone: "UTC" }).format(new Date(Date.UTC(y, m, 1)));

export interface CalendarTrack { track: Track; days: string[]; done: string[] }

/**
 * The learning calendar as a Command Center widget (it used to be its own page). Sits in one row with the streak card,
 * so it is built to stay readable at ~200px wide on a phone.
 *
 * Client Component because the visible month and the chosen path are state. The data is NOT fetched here: the page (a
 * Server Component) calls the API with the secret token and passes each path's days down as props.
 *
 * `today` comes from the SERVER (the learner's configured TIMEZONE), never from `new Date()` in the browser, so the
 * calendar agrees with the scheduler about which day is "today". Date maths uses UTC calendar fields, so a browser's
 * local DST/offset can never shift a cell by a day.
 */
export function LearningCalendar({ tracks, today, className }: { tracks: CalendarTrack[]; today: string; className?: string }) {
  const [active, setActive] = useState<Track>(tracks[0]?.track ?? "ai");
  const cur = tracks.find((t) => t.track === active) ?? tracks[0] ?? { track: "ai" as Track, days: [], done: [] };
  const have = useMemo(() => new Set(cur.days), [cur.days]);
  const finished = useMemo(() => new Set(cur.done), [cur.done]);
  const [ty, tm] = [Number(today.slice(0, 4)), Number(today.slice(5, 7)) - 1];
  const [view, setView] = useState({ y: ty, m: tm });

  // Navigation bounds: from the earliest month with a lesson on any path (or this month) to the current month.
  const first = tracks.map((t) => t.days[0]).filter(Boolean).sort()[0] ?? today;
  const minIdx = Number(first.slice(0, 4)) * 12 + Number(first.slice(5, 7)) - 1;
  const idx = view.y * 12 + view.m;
  const step = (d: number) => setView(({ y, m }) => { const n = y * 12 + m + d; return { y: Math.floor(n / 12), m: n % 12 }; });

  const lead = (new Date(Date.UTC(view.y, view.m, 1)).getUTCDay() + 6) % 7; // blank cells before the 1st (weeks start Monday)
  const count = new Date(Date.UTC(view.y, view.m + 1, 0)).getUTCDate();
  const cells: (number | null)[] = [...Array<null>(lead).fill(null), ...Array.from({ length: count }, (_, i) => i + 1)];
  const prefix = `${view.y}-${pad(view.m + 1)}`;
  const inMonth = cur.days.filter((d) => d.startsWith(prefix));
  const doneInMonth = inMonth.filter((d) => finished.has(d)).length;

  const navBtn = "grid size-7 place-items-center rounded-lg text-muted-foreground transition-colors hover:bg-white/10 hover:text-foreground disabled:pointer-events-none disabled:opacity-25";
  return (
    <section id="calendar" aria-label="Learning calendar" className={cn("glass scroll-mt-20 rounded-3xl p-3 sm:p-5", className)}>
      <div className="mb-2 flex items-center justify-between gap-1 sm:mb-3">
        <button onClick={() => step(-1)} disabled={idx <= minIdx} aria-label="Previous month" className={navBtn}><ChevronLeft className="size-4" /></button>
        <div className="min-w-0 text-center leading-tight">
          <h2 className="truncate text-sm font-bold sm:text-base">{monthLabel(view.y, view.m)}</h2>
          <p className="truncate text-[10px] text-muted-foreground sm:text-[11px]">{doneInMonth}/{inMonth.length} lessons done</p>
        </div>
        <button onClick={() => step(1)} disabled={idx >= ty * 12 + tm} aria-label="Next month" className={navBtn}><ChevronRight className="size-4" /></button>
      </div>

      <div className="grid grid-cols-7 gap-0.5 text-center sm:gap-1">
        {WEEKDAYS.map((w, i) => <span key={i} aria-hidden className="pb-0.5 text-[9px] font-semibold text-muted-foreground/70 sm:text-[10px]">{w}</span>)}
        {cells.map((d, i) => {
          if (d === null) return <span key={`b${i}`} aria-hidden />;
          const key = `${prefix}-${pad(d)}`;
          const isToday = key === today;
          const has = have.has(key);
          const ok = finished.has(key);  // green = whole lesson done, yellow = still open
          const base = "relative grid aspect-square place-items-center rounded-md text-[11px] tabular-nums sm:aspect-auto sm:h-9 sm:rounded-lg sm:text-[13px]";
          // Today always links to the top of the Command Center (its lesson may still be pending). A past day is a link
          // only if a lesson exists; otherwise it is plain, dimmed text, so there is nothing to click.
          if (isToday || has)
            return (
              <Link key={key} href={withTrack(isToday ? "/" : `/day/${key}`, cur.track)} aria-current={isToday ? "date" : undefined}
                aria-label={`${key}${isToday ? " (today)" : ""}${has ? (ok ? ", finished" : ", not finished") : ""}`}
                className={cn(base, "font-bold transition-transform hover:scale-110",
                  !has ? "text-foreground hover:bg-white/10"
                    : ok ? "bg-primary text-primary-foreground shadow-[0_2px_0_0_var(--primary-shade)]"
                    : "bg-warn/20 text-warn ring-1 ring-inset ring-warn/50",
                  isToday && "ring-2 ring-pink ring-offset-1 ring-offset-background")}>
                {d}
              </Link>
            );
          return <span key={key} aria-label={`${key}, no lesson`} className={cn(base, "text-muted-foreground/35")}>{d}</span>;
        })}
      </div>

      <div className="mt-2.5 flex flex-wrap items-center justify-between gap-x-2 gap-y-1.5 sm:mt-3">
        <div className="flex items-center gap-2 text-[10px] text-muted-foreground sm:gap-3 sm:text-[11px]">
          <span className="inline-flex items-center gap-1"><span className="size-2.5 rounded-[3px] bg-primary" /> done</span>
          <span className="inline-flex items-center gap-1"><span className="size-2.5 rounded-[3px] bg-warn/40 ring-1 ring-warn/60" /> open</span>
        </div>
        {tracks.length > 1 && (
          <div role="tablist" aria-label="Path" className="flex rounded-full bg-white/[0.06] p-0.5 text-[10px] font-bold sm:text-[11px]">
            {tracks.map((t) => (
              <button key={t.track} role="tab" aria-selected={t.track === cur.track} onClick={() => setActive(t.track)}
                className={cn("rounded-full px-2 py-0.5 transition-colors", t.track === cur.track ? "bg-white text-[#0b0a18]" : "text-muted-foreground hover:text-foreground")}>
                {TRACK_SHORT[t.track]}
              </button>
            ))}
          </div>
        )}
      </div>
    </section>
  );
}
