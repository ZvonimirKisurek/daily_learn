import Link from "next/link";
import { BrainCircuit, Calculator, CalendarCheck2, History, Lock, Sigma, Unlock } from "lucide-react";
import { skillLabel } from "@/lib/skills";
import type { CatchupItem, Mastery } from "@/lib/types";
import { cn } from "@/lib/utils";

const pct = (v: number | null) => (v === null ? "–" : `${Math.round(v * 100)}%`);

// Each tile gets its own colour, so the four habits read at a glance (and the icon wiggles when you point at it).
function Tile({ href, icon: Icon, title, value, sub, alert, tone }: { href: string; icon: typeof Sigma; title: string; value: string; sub: string; alert?: boolean; tone: string }) {
  return (
    <Link href={href} className={cn("group rounded-2xl border p-3.5 transition-[background-color,border-color,transform] duration-200 hover:-translate-y-0.5 hover:bg-white/[0.05]",
      alert ? "border-warn/40 bg-warn/[0.07]" : "border-white/[0.08] bg-white/[0.03]")}>
      <div className="mb-2 flex items-center gap-2">
        <span className={cn("wiggle-on-hover grid size-8 place-items-center rounded-xl", tone)}><Icon className="size-4" /></span>
        <span className="text-xs font-bold text-muted-foreground">{title}</span>
      </div>
      <div className="font-[family-name:var(--font-display)] text-2xl font-black tabular-nums">{value}</div>
      <div className="mt-0.5 text-xs text-muted-foreground">{sub}</div>
    </Link>
  );
}

const KIND = { reading: "Chapter", hands_on: "Lab", insight: "Essay" } as const;
const href = (t: CatchupItem) => (t.kind === "reading" ? `/read/${t.id}` : t.kind === "hands_on" ? `/practice/${t.id}` : `/day/${t.day}`);

/** Lessons you did not finish recently. They stay doable until they expire, oldest first. */
function Catchup({ items }: { items: CatchupItem[] }) {
  return (
    <div className="mt-4 rounded-xl border border-info/25 bg-info/[0.04] p-3.5">
      <div className="eyebrow mb-2 flex items-center gap-1.5 !text-info"><History className="size-3.5" /> Catch-up · {items.length} unfinished lesson{items.length === 1 ? "" : "s"}</div>
      <ul className="space-y-1.5 text-sm">
        {items.slice(0, 6).map((t) => (
          <li key={t.id} className="flex flex-wrap items-baseline justify-between gap-x-3">
            <Link href={href(t)} className="min-w-0 truncate underline-offset-4 hover:underline">
              <span className="mr-2 font-mono text-xs text-muted-foreground">{t.day.slice(5)} · {KIND[t.kind]}</span>{t.title}
            </Link>
            <span className="text-xs text-muted-foreground">{skillLabel(t.skill_slug)} · {t.expires_on ? `until ${t.expires_on.slice(5)}` : "any time"}</span>
          </li>
        ))}
      </ul>
      {items.length > 6 && <p className="mt-1.5 text-xs text-muted-foreground">+{items.length - 6} more in the calendar above</p>}
    </div>
  );
}

/**
 * The mastery loop at a glance (Server Component). The gate explains itself: when new work is locked, the reasons
 * come from the API, and every tile links to the page that unlocks it.
 */
export function MasteryCard({ m }: { m: Mastery }) {
  const r = m.reviews;
  const retroOwed = m.retro.required && !m.retro.submitted;
  return (
    <section className={cn("glass rounded-3xl p-4 sm:p-5", m.gate.locked && "ring-1 ring-warn/40")} aria-label="Mastery loop">
      <div className="mb-4 flex flex-wrap items-center justify-between gap-2">
        <h2 className="flex items-center gap-2 text-lg font-extrabold">
          {m.gate.locked ? <Lock className="size-4 text-warn" /> : <Unlock className="size-4 text-primary" />}
          {m.gate.locked ? "New work is locked" : "Mastery loop"}
        </h2>
        <span className="hidden text-xs text-muted-foreground sm:inline">retrieval before new material · spacing · objective feedback</span>
      </div>
      {m.gate.locked && (
        <ul className="mb-4 space-y-1.5 rounded-xl border border-warn/30 bg-warn/[0.06] p-3.5 text-sm">
          {m.gate.reasons.map((reason) => <li key={reason} className="leading-relaxed">{reason}</li>)}
        </ul>
      )}
      <div className="grid grid-cols-2 gap-3 sm:grid-cols-4">
        <Tile href="/review" icon={BrainCircuit} title="Review" tone="bg-violet/15 text-violet" alert={r.overdue > 0} value={r.due ? `${r.due} due` : "clear"}
          sub={`${r.reviewed_today} done today · retention ${pct(r.retention_30d)}`} />
        <Tile href="/math" icon={Sigma} title="Math drill" tone="bg-info/15 text-info" value={`${m.math.attempted}/${m.math.total}`}
          sub={`${m.math.correct} right today · 30-day ${pct(m.math.accuracy_30d)}`} />
        <Tile href="/pm-drill" icon={Calculator} title="PM drill" tone="bg-warn/15 text-warn" value="5 a day" sub="earned value · critical path · NPV" />
        <Tile href={`/retro?week=${m.retro.week_start}`} icon={CalendarCheck2} title="Retrospective" tone="bg-pink/15 text-pink" alert={retroOwed}
          value={retroOwed ? "owed" : m.retro.submitted ? "done" : "–"} sub={`week of ${m.retro.week_start}`} />
      </div>
      {m.catchup && m.catchup.length > 0 && <Catchup items={m.catchup} />}
    </section>
  );
}
