"use client";

import { useEffect, useState } from "react";
import { ArrowRight, Check, CheckCircle2, Loader2, PenLine, TriangleAlert, XCircle } from "lucide-react";
import { Mascot } from "@/components/mascot";
import { Button } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/skeleton";
import type { ReviewQuiz, ReviewQuizAnswer, ReviewQuizResult } from "@/lib/types";
import { cn } from "@/lib/utils";

const LETTERS = ["A", "B", "C", "D", "E"];
const PAIR = ["bg-sky-400/20 border-sky-400/60", "bg-violet-400/20 border-violet-400/60", "bg-amber-300/20 border-amber-300/60", "bg-pink-400/20 border-pink-400/60"];
const TITLE = { mcq: "Pick one", true_false: "True or false?", multi: "Select all that apply", match: "Connect the pairs", write: "Write it" } as const;
const opt = "flex items-start gap-3 rounded-xl border border-white/10 bg-white/[0.02] px-4 py-3 text-left text-[15px] transition-colors enabled:hover:border-primary/50 enabled:hover:bg-primary/5";
const key = "mt-0.5 inline-flex size-6 shrink-0 items-center justify-center rounded-md border border-white/15 text-xs text-muted-foreground";

/**
 * One review question, five kinds. Interaction state lives here (remounted per card); the server marks the answer.
 *   mcq / true_false: click (or 1-4) answers at once.   multi: toggle (1-5), then Check (Enter).
 *   match: click a left item, then its partner on the right (or the other way round); click a pair again to undo.
 *   write: type 1-3 words, Enter. Close answers pass; a synonym the server's list lacks is judged by the AI.
 * Select all passes at 75% of options right. A pass that is not perfect shows "Close enough" (graded hard).
 */
const PRAISE = ["Nailed it!", "Spot on!", "Exactly right!", "You remembered!", "Perfect!"];

export function QuizView({ quiz, result, pending, error, onSubmit, onNext, onWrite }: {
  quiz: ReviewQuiz | null; result: ReviewQuizResult | null; pending: boolean; error: string | null;
  onSubmit: (a: ReviewQuizAnswer) => void; onNext: () => void; onWrite: () => void;
}) {
  const [picked, setPicked] = useState<number[]>([]);
  const [pairs, setPairs] = useState<Record<number, number>>({});  // pairs[left] = right position
  const [armed, setArmed] = useState<{ side: "l" | "r"; i: number } | null>(null);
  const [text, setText] = useState("");

  const kind = quiz?.kind;
  const ready = !!quiz && !result && !pending && (
    kind === "multi" ? picked.length > 0 : kind === "match" ? quiz.options.every((_, l) => l in pairs) : kind === "write" ? text.trim().length > 0 : false);

  function pick(i: number) {
    if (!quiz || result || pending) return;
    if (kind === "mcq" || kind === "true_false") { setPicked([i]); onSubmit({ choices: [i], text: "" }); }
    else if (kind === "multi") setPicked((p) => (p.includes(i) ? p.filter((x) => x !== i) : [...p, i]));
  }
  function leftOf(r: number) { const e = Object.entries(pairs).find(([, x]) => x === r); return e ? Number(e[0]) : -1; }
  function connect(side: "l" | "r", i: number) {
    if (result || pending) return;
    const pairedLeft = side === "l" ? (i in pairs ? i : -1) : leftOf(i);
    if (pairedLeft >= 0) {  // clicking a connected item undoes that pair
      setPairs((p) => { const n = { ...p }; delete n[pairedLeft]; return n; });
      setArmed(null);
      return;
    }
    if (!armed || armed.side === side) return setArmed({ side, i });
    const [l, r] = side === "l" ? [i, armed.i] : [armed.i, i];
    setPairs((p) => ({ ...p, [l]: r }));
    setArmed(null);
  }
  function check() {
    if (!ready) return;
    if (kind === "multi") onSubmit({ choices: picked, text: "" });
    else if (kind === "match" && quiz) onSubmit({ choices: quiz.options.map((_, l) => pairs[l]), text: "" });
    else if (kind === "write") onSubmit({ choices: [], text });
  }

  useEffect(() => {
    function onKey(e: KeyboardEvent) {
      if (!quiz) return;
      if (e.key === "Enter") {
        if (result) { e.preventDefault(); onNext(); } else if (ready) { e.preventDefault(); check(); }
        return;
      }
      if (e.target instanceof HTMLTextAreaElement || e.target instanceof HTMLInputElement) return;
      const n = Number(e.key);
      if (!result && (kind === "mcq" || kind === "true_false" || kind === "multi") && n >= 1 && n <= quiz.options.length) pick(n - 1);
    }
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  });

  if (!quiz) {
    return (
      <div className="space-y-3" aria-busy>
        <p className="text-sm text-muted-foreground">Writing quick questions for this card…</p>
        <Skeleton className="h-7 w-3/4" />
        <div className="grid grid-cols-1 gap-2 sm:grid-cols-2">{[0, 1, 2, 3].map((i) => <Skeleton key={i} className="h-14 rounded-xl" />)}</div>
        <Button variant="ghost" onClick={onWrite}><PenLine /> Don&apos;t wait: answer in my own words</Button>
      </div>
    );
  }

  const ans = result?.answers ?? [];
  return (
    <div>
      <div className="eyebrow mb-2 !text-xs">{TITLE[quiz.kind]}</div>
      <h2 className="text-xl font-semibold leading-snug">{quiz.question}</h2>

      {(kind === "mcq" || kind === "true_false" || kind === "multi") && (
        <div className={cn("mt-5 grid gap-2", kind === "true_false" ? "grid-cols-2" : "sm:grid-cols-2")}>
          {quiz.options.map((o, i) => {
            const on = picked.includes(i), isRight = ans.includes(i);
            return (
              <button key={i} onClick={() => pick(i)} disabled={!!result || pending} aria-pressed={on}
                className={cn(opt,
                  !result && on && "border-primary/60 bg-primary/10",
                  result && isRight && (on ? "border-emerald-400/60 bg-emerald-400/10" : "border-dashed border-emerald-400/60"),
                  result && on && !isRight && "border-red-400/60 bg-red-400/10",
                  result && !isRight && !on && "opacity-50")}>
                <span className={cn(key, kind === "multi" && on && !result && "border-primary bg-primary/20 text-foreground")}>
                  {pending && on && kind !== "multi" ? <Loader2 className="size-3.5 animate-spin" /> : kind === "multi" ? (on ? <Check className="size-3.5" /> : i + 1) : kind === "true_false" ? i + 1 : LETTERS[i]}
                </span>
                <span className="flex-1">{o}</span>
                {result && kind === "multi" && isRight && !on && <span className="self-center text-xs text-emerald-300">missed</span>}
              </button>
            );
          })}
        </div>
      )}

      {kind === "match" && (
        <div className="mt-5 grid grid-cols-2 gap-x-3 gap-y-2">
          {quiz.options.map((left, l) => {
            const r = pairs[l] ?? null;
            const ok = result ? r === ans[l] : null;
            return [
              <button key={`l${l}`} onClick={() => connect("l", l)} disabled={!!result || pending}
                className={cn(opt, r !== null && !result && PAIR[l % PAIR.length], armed?.side === "l" && armed.i === l && "ring-2 ring-primary/60",
                  ok === true && "border-emerald-400/60 bg-emerald-400/10", ok === false && "border-red-400/60 bg-red-400/10")}>
                <span className="flex-1">{left}</span>
                {result && (ok ? <CheckCircle2 className="size-4 shrink-0 text-emerald-300" /> : <XCircle className="size-4 shrink-0 text-red-300" />)}
              </button>,
              <button key={`r${l}`} onClick={() => connect("r", l)} disabled={!!result || pending}
                className={cn(opt, !result && leftOf(l) >= 0 && PAIR[leftOf(l) % PAIR.length], armed?.side === "r" && armed.i === l && "ring-2 ring-primary/60",
                  result && "opacity-80")}>
                <span className="flex-1">{quiz.right[l]}</span>
              </button>,
            ];
          })}
        </div>
      )}
      {kind === "match" && result && !result.correct && (
        <ul className="mt-3 space-y-1 rounded-xl border border-white/10 bg-white/[0.02] p-3 text-sm">
          <li className="eyebrow !text-xs">Correct pairs</li>
          {quiz.options.map((left, l) => <li key={l}><span className="text-foreground">{left}</span> <span className="text-muted-foreground">→</span> {quiz.right[ans[l]]}</li>)}
        </ul>
      )}

      {kind === "write" && (
        <input value={text} onChange={(e) => setText(e.target.value)} disabled={!!result || pending} autoFocus maxLength={300}
          placeholder="1-3 words, from memory" aria-label="Your answer"
          className={cn("mt-5 w-full rounded-xl border border-white/10 bg-black/20 px-4 py-3 text-[15px] outline-none focus:border-primary/50",
            result && (result.correct ? "border-emerald-400/60" : "border-red-400/60"))} />
      )}

      {error && <p role="alert" className="mt-3 flex items-start gap-2 text-sm text-destructive"><TriangleAlert className="mt-0.5 size-4 shrink-0" /> {error}</p>}

      {result ? (
        <div className={cn("pop mt-5 rounded-2xl border-2 p-4", result.correct ? "border-primary/40 bg-primary/[0.08]" : "border-destructive/40 bg-destructive/[0.07]")}>
          {/* instant, friendly feedback: the mascot reacts, the words stay honest */}
          <div className="mb-2 flex items-center gap-3">
            <Mascot mood={result.correct ? "cheer" : "nudge"} size={52} still decorative />
            <div className="min-w-0">
              <p className={cn("flex items-center gap-1.5 font-[family-name:var(--font-display)] text-lg font-extrabold leading-tight", result.correct ? "text-primary" : "text-destructive")}>
                {result.correct ? <CheckCircle2 className="size-5 shrink-0" /> : <XCircle className="size-5 shrink-0" />}
                {result.correct ? (result.grade >= 3 ? PRAISE[quiz.variant % PRAISE.length] : "Close enough!") : "Not quite."}
              </p>
              <p className="text-xs text-muted-foreground">
                {result.correct ? (result.grade >= 3 ? "That memory just got stronger." : "Counts as right. It comes back a bit sooner.") : "No problem: this card comes back later in this round."}
              </p>
            </div>
          </div>
          {kind === "write" && result.grade < 3 && <p className="text-sm text-muted-foreground">Answer: <span className="text-foreground">{result.accepted.join(" / ")}</span></p>}
          {result.feedback && <p className="mt-1 text-sm text-muted-foreground">{result.feedback}</p>}
          <p className="mt-1 text-[15px] leading-relaxed">{result.explanation}</p>
          <div className="mt-4 flex items-center justify-end gap-3">
            <span className="text-xs text-muted-foreground">Enter</span>
            <Button onClick={onNext} autoFocus={kind !== "write"}>Next <ArrowRight /></Button>
          </div>
        </div>
      ) : (
        <div className="mt-3 flex flex-wrap items-center justify-between gap-2 text-xs text-muted-foreground">
          {kind === "mcq" || kind === "true_false" ? <span>Keys {kind === "true_false" ? "1-2" : "1-4"} to answer</span> : (
            <Button size="sm" onClick={check} disabled={!ready}>{pending ? <Loader2 className="animate-spin" /> : <Check />} Check <span className="text-xs opacity-60">Enter</span></Button>
          )}
          <button onClick={onWrite} className="inline-flex items-center gap-1 hover:text-foreground"><PenLine className="size-3.5" /> Explain it in my own words instead</button>
        </div>
      )}
    </div>
  );
}
