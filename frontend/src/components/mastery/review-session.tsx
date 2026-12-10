"use client";

import { useState, useTransition } from "react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { AnimatePresence, motion } from "framer-motion";
import { ArrowRight, BookOpen, CheckCircle2, EyeOff, HelpCircle, Loader2, Sparkles, TriangleAlert, Wand2 } from "lucide-react";
import { checkReviewAction, gradeReviewAction, revealReferenceAction, suspendReviewAction } from "@/app/actions";
import { Markdown } from "@/components/markdown";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { skillLabel } from "@/lib/skills";
import type { RecallCheck, ReviewCard } from "@/lib/types";
import { cn } from "@/lib/utils";

const SOURCE: Record<ReviewCard["source"], string> = { chapter: "Chapter question", teachback: "Teach-back", primary_source: "Primary source" };
const GRADES = [
  { g: 1, label: "Again", hint: "could not recall", cls: "border-red-400/40 hover:bg-red-400/10" },
  { g: 2, label: "Hard", hint: "with real effort", cls: "border-amber-300/40 hover:bg-amber-300/10" },
  { g: 3, label: "Good", hint: "recalled correctly", cls: "border-emerald-400/40 hover:bg-emerald-400/10" },
  { g: 4, label: "Easy", hint: "instant, certain", cls: "border-sky-400/40 hover:bg-sky-400/10" },
];
const VERDICT = { correct: "text-emerald-300", partial: "text-amber-300", incorrect: "text-red-300" } as const;
const MIN_CHARS = 3; // the backend's floor for an answer (anything above "again" needs one)

/**
 * One card at a time, and recall is required, not optional:
 *   1. type an answer from memory (a few words is enough), Ctrl/Cmd+Enter checks it;
 *   2. the AI judges it against the source and proposes the grade; you can lower it, or raise it by one step at most;
 *   3. "I don't know" shows the answer and schedules the card as "again".
 * The source stays hidden until you have committed to an answer, and the answer locks once checked.
 * If the AI check is unavailable, the source opens and you grade yourself against it (still only with an answer).
 */
export function ReviewSession({ initial }: { initial: ReviewCard[] }) {
  const [queue, setQueue] = useState(initial);
  const [answer, setAnswer] = useState("");
  const [check, setCheck] = useState<RecallCheck | null>(null);
  const [reference, setReference] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [done, setDone] = useState(0);
  const [gaveUp, setGaveUp] = useState(false);
  const [checkFailed, setCheckFailed] = useState(false);
  const [remaining, setRemaining] = useState(0);  // still due after this short session
  const router = useRouter();
  const [pending, start] = useTransition();
  const card = queue[0];

  function reset() { setAnswer(""); setCheck(null); setReference(null); setError(null); setGaveUp(false); setCheckFailed(false); }
  const typed = answer.trim().length >= MIN_CHARS;
  const committed = !!check || gaveUp || checkFailed;  // past the "recall" step: the source may be shown

  function runCheck() {
    if (!card || !typed || check) return;
    setError(null);
    start(async () => {
      const r = await checkReviewAction(card.id, answer);
      if (r.ok) return setCheck(r.data);
      setError(r.error);
      setCheckFailed(true);  // fall back to self-grading against the source
      if (card.has_reference) { const ref = await revealReferenceAction(card.id); if (ref.ok) setReference(ref.data); }
    });
  }
  function dontKnow() {
    if (!card) return;
    setGaveUp(true);
    if (card.has_reference) reveal();
  }
  function reveal() {
    if (!card) return;
    start(async () => {
      const r = await revealReferenceAction(card.id);
      if (r.ok) setReference(r.data); else setError(r.error);
    });
  }
  function grade(g: number) {
    if (!card) return;
    start(async () => {
      const r = await gradeReviewAction(card.id, g, gaveUp ? "" : answer, check);
      if (!r.ok) return setError(r.error);
      setDone((n) => n + 1);
      setRemaining(r.data.remaining_due);
      setQueue((q) => (g === 1 ? [...q.slice(1), { ...card, lapses: card.lapses + 1 }] : q.slice(1)));  // "again" comes back this session
      reset();
    });
  }
  function suspend() {
    if (!card) return;
    start(async () => {
      const r = await suspendReviewAction(card.id);
      if (!r.ok) return setError(r.error);
      setQueue((q) => q.slice(1));
      reset();
    });
  }

  if (!card) {
    return (
      <motion.div initial={{ opacity: 0, y: 10 }} animate={{ opacity: 1, y: 0 }} className="glass rounded-2xl p-8 text-center">
        <CheckCircle2 className="mx-auto mb-3 size-10 text-primary" />
        <p className="text-lg font-semibold">{done ? `Done: ${done} review${done === 1 ? "" : "s"} today.` : "Nothing is due."}</p>
        <p className="mt-1 text-sm text-muted-foreground">Cards come back just before you would forget them. New ones arrive with every chapter.</p>
        {remaining > 0 && <Button className="mt-5" onClick={() => { setDone(0); router.refresh(); }}>Another short round ({remaining} still due) <ArrowRight /></Button>}
        <Link href="/" className="mt-5 block text-sm text-primary underline-offset-4 hover:underline">Back to today&apos;s mission</Link>
      </motion.div>
    );
  }

  return (
    <div className="space-y-5">
      <div className="flex items-center justify-between text-sm text-muted-foreground">
        <span>{queue.length} left{done ? ` · ${done} done` : ""}</span>
        <button onClick={suspend} disabled={pending} className="inline-flex items-center gap-1.5 text-xs hover:text-foreground"><EyeOff className="size-3.5" /> Suspend this card</button>
      </div>
      <AnimatePresence mode="wait">
        <motion.section key={card.id + card.lapses} initial={{ opacity: 0, y: 12 }} animate={{ opacity: 1, y: 0 }} exit={{ opacity: 0, y: -8 }} className="glass rounded-2xl p-6">
          <div className="mb-3 flex flex-wrap items-center gap-2">
            <Badge variant={card.source === "teachback" ? "violet" : card.source === "primary_source" ? "info" : "primary"}>{SOURCE[card.source]}</Badge>
            <Badge variant="outline">{skillLabel(card.skill_slug)}</Badge>
            {card.reps > 0 && <Badge variant="outline">interval {Math.round(card.interval_days)}d</Badge>}
            {card.lapses > 0 && <Badge variant="warn">{card.lapses} lapse{card.lapses === 1 ? "" : "s"}</Badge>}
          </div>
          <h2 className="text-xl font-semibold leading-snug">{card.prompt}</h2>

          <label className="mt-5 block">
            <span className="eyebrow mb-2 block">Your answer, from memory</span>
            <textarea value={answer} onChange={(e) => setAnswer(e.target.value)} rows={3} disabled={pending || committed} autoFocus
              onKeyDown={(e) => { if (e.key === "Enter" && (e.metaKey || e.ctrlKey)) { e.preventDefault(); runCheck(); } }}
              placeholder="A few words or one sentence is enough. No notes: the effort of recalling is what makes it stick."
              className="w-full resize-y rounded-xl border border-white/10 bg-black/20 p-4 text-[15px] leading-relaxed outline-none focus:border-primary/50 disabled:opacity-70" />
          </label>

          {!committed && (
            <div className="mt-3 flex flex-wrap items-center gap-2">
              <Button onClick={runCheck} disabled={pending || !typed}>
                {pending ? <Loader2 className="animate-spin" /> : <Wand2 />} Check answer
              </Button>
              <Button variant="ghost" onClick={dontKnow} disabled={pending}><HelpCircle /> I don&apos;t know</Button>
              <span className="text-xs text-muted-foreground">Ctrl/⌘ + Enter to check</span>
            </div>
          )}

          {error && <p role="alert" className="mt-3 flex items-start gap-2 text-sm text-destructive"><TriangleAlert className="mt-0.5 size-4 shrink-0" /> {error}</p>}

          {check && (
            <div className="mt-5 rounded-xl border border-white/10 bg-white/[0.03] p-4">
              <div className={cn("eyebrow mb-2 flex items-center gap-1.5 !text-xs", VERDICT[check.verdict])}><Sparkles className="size-3.5" /> {check.verdict}</div>
              <p className="text-[15px]">{check.feedback}</p>
              {check.missing_points.length > 0 && <ul className="mt-2 list-disc space-y-1 pl-5 text-sm text-muted-foreground">{check.missing_points.map((p) => <li key={p}>{p}</li>)}</ul>}
              <div className="mt-3 border-t border-white/10 pt-3"><div className="eyebrow mb-1 !text-xs">Model answer</div><p className="text-[15px] leading-relaxed">{check.model_answer}</p></div>
            </div>
          )}
          {committed && (
            <div className="mt-3 flex flex-wrap gap-3 text-xs text-muted-foreground">
              {card.has_reference && !reference && <button onClick={reveal} disabled={pending} className="inline-flex items-center gap-1 hover:text-foreground"><BookOpen className="size-3.5" /> Show the source</button>}
              {card.task_id && card.source !== "teachback" && <Link href={`/read/${card.task_id}`} className="underline-offset-4 hover:underline">open the chapter</Link>}
            </div>
          )}
          {reference && (
            <details open className="mt-3 rounded-xl border border-white/10 bg-white/[0.02]">
              <summary className="cursor-pointer px-4 py-3 text-sm text-muted-foreground">Source text</summary>
              <div className="max-h-96 overflow-y-auto border-t border-white/10 px-4 pb-4 pt-3"><Markdown compact>{reference}</Markdown></div>
            </details>
          )}

          {gaveUp && (
            <div className="mt-6 flex items-center justify-between gap-3">
              <p className="text-sm text-muted-foreground">
                {card.has_reference ? "Read the answer, then move on." : "No source is stored for this card: open the chapter, or suspend it if it is low value."} It comes back later this session.
              </p>
              <Button onClick={() => grade(1)} disabled={pending} autoFocus>Next <ArrowRight /></Button>
            </div>
          )}
          {(check || checkFailed) && (
            <div className="mt-6">
              <div className="eyebrow mb-2">{check ? `Grade: AI suggests ${GRADES[check.suggested_grade - 1].label}` : "Compare with the source, then grade yourself"}</div>
              <div className="grid grid-cols-2 gap-2 sm:grid-cols-4">
                {GRADES.map(({ g, label, hint, cls }) => {
                  const allowed = !check || g <= check.suggested_grade + 1;  // can't inflate an AI verdict (backend enforces it too)
                  const suggested = check?.suggested_grade === g;
                  return (
                    <button key={g} onClick={() => grade(g)} disabled={pending || !allowed} autoFocus={suggested}
                      className={cn("rounded-xl border bg-white/[0.02] px-3 py-2.5 text-left transition-colors disabled:opacity-30", cls, suggested && "ring-2 ring-white/30")}>
                      <div className="font-medium">{label}</div><div className="text-xs text-muted-foreground">{hint}</div>
                    </button>
                  );
                })}
              </div>
            </div>
          )}
        </motion.section>
      </AnimatePresence>
    </div>
  );
}
