"use client";

import { useState, useTransition } from "react";
import { Bug, CheckCircle2, Eye, FlaskConical, History, KeyRound, Lightbulb, Loader2, MessageSquareText, MousePointerClick, Send, TriangleAlert, XCircle } from "lucide-react";
import { debugKataAction, revealKataAction } from "@/app/actions";
import { Markdown } from "@/components/markdown";
import { Button } from "@/components/ui/button";
import type { KataDebug, KataDebugResult, KataDetail, KataFile, TestReport } from "@/lib/types";
import { cn } from "@/lib/utils";

const fence = (lang: string, code: string) => "````" + lang + "\n" + code.replace(/\n+$/, "") + "\n````";
const PHASES = ["Sending your prompt to the AI editor…", "Applying only what you asked for…", "Running the tests on the patched file…"];

const Card = ({ icon: Icon, title, children, className }: { icon: typeof Bug; title: string; children: React.ReactNode; className?: string }) => (
  <section className={cn("glass rounded-2xl p-5", className)}>
    <h3 className="eyebrow mb-3 flex items-center gap-2"><Icon className="size-3.5" /> {title}</h3>
    {children}
  </section>
);

function Report({ report }: { report: TestReport }) {
  return (
    <ul className="space-y-1 font-mono text-[13px]">
      {Object.entries(report.results).map(([name, status]) => (
        <li key={name} className="flex items-center gap-2">
          {status === "PASSED" ? <CheckCircle2 className="size-3.5 shrink-0 text-primary" /> : <XCircle className="size-3.5 shrink-0 text-destructive" />}
          <span className={status === "PASSED" ? "text-emerald-200/90" : "text-red-200/90"}>{name}</span>
        </li>
      ))}
    </ul>
  );
}

const Check = ({ ok, children }: { ok: boolean; children: React.ReactNode }) => (
  <li className="flex items-start gap-2 text-sm">
    {ok ? <CheckCircle2 className="mt-0.5 size-4 shrink-0 text-primary" /> : <XCircle className="mt-0.5 size-4 shrink-0 text-destructive" />}
    <span>{children}</span>
  </li>
);

/** The buggy file with clickable line numbers: click the line(s) where you think the bug is. */
function CodeView({ code, marked, bugLines, onToggle, disabled }: { code: string; marked: number[]; bugLines: number[] | null; onToggle: (n: number) => void; disabled: boolean }) {
  return (
    <div className="code-block overflow-x-auto py-2 font-mono text-[12.5px] leading-[1.7]">
      {code.replace(/\n$/, "").split("\n").map((line, i) => {
        const n = i + 1;
        const on = marked.includes(n);
        const bug = bugLines?.includes(n);
        return (
          <button key={n} type="button" onClick={() => onToggle(n)} disabled={disabled} aria-pressed={on} aria-label={`Line ${n}`}
            className={cn("flex w-full min-w-max text-left transition-colors hover:bg-white/[0.05] disabled:cursor-default",
              on && "bg-amber-300/15 hover:bg-amber-300/20", bug && "shadow-[inset_3px_0_0_rgb(248,113,113)]")}>
            <span className={cn("w-10 shrink-0 select-none pr-3 text-right", on ? "text-amber-200" : "text-white/25")}>{n}</span>
            <span className="whitespace-pre pr-4 text-[#e6edf3]">{line || " "}</span>
          </button>
        );
      })}
    </div>
  );
}

/** Bug hunt: read the report and the failing tests, mark the line, write the fix as a prompt. The tests decide. */
export function DebugWorkspace({ kata, debug }: { kata: KataDetail; debug: KataDebug }) {
  const [marked, setMarked] = useState<number[]>([]);
  const [prompt, setPrompt] = useState("");
  const [result, setResult] = useState<KataDebugResult | null>(null);
  const [hints, setHints] = useState(0);
  const [phase, setPhase] = useState(0);
  const [error, setError] = useState<string | null>(null);
  const [passed, setPassed] = useState(kata.progress.passed);
  const [explanation, setExplanation] = useState(debug.explanation);
  const [bugLines, setBugLines] = useState(debug.bug_lines);
  const [solution, setSolution] = useState<KataFile | null>(kata.solution);
  const [confirmReveal, setConfirmReveal] = useState(false);
  const [pending, start] = useTransition();
  const max = debug.max_marked_lines;
  const canSubmit = !pending && marked.length > 0 && prompt.trim().length >= 15;

  function toggle(n: number) {
    setMarked((m) => (m.includes(n) ? m.filter((x) => x !== n) : m.length >= max ? m : [...m, n].sort((a, b) => a - b)));
  }

  function submit() {
    if (!canSubmit) return;
    setError(null);
    setPhase(0);
    const timer = setInterval(() => setPhase((p) => Math.min(p + 1, PHASES.length - 1)), 6000);
    start(async () => {
      const res = await debugKataAction(kata.id, marked, prompt);
      clearInterval(timer);
      if (!res.ok) return setError(res.error);
      setResult(res.data);
      if (res.data.progress.passed) setPassed(true);
      if (res.data.explanation) setExplanation(res.data.explanation);
      if (res.data.bug_lines) setBugLines(res.data.bug_lines);
      if (res.data.solution) setSolution(res.data.solution);
    });
  }

  function reveal() {
    setError(null);
    start(async () => {
      const res = await revealKataAction(kata.id);
      if (!res.ok) return setError(res.error);
      setExplanation(res.data.debug?.explanation ?? null);
      setBugLines(res.data.debug?.bug_lines ?? null);
      setSolution(res.data.solution);
      setConfirmReveal(false);
    });
  }

  return (
    <div className="grid grid-cols-1 gap-8 lg:grid-cols-2">
      <div className="space-y-5">
        <Card icon={Bug} title="The bug report">
          <Markdown compact>{debug.symptom}</Markdown>
        </Card>
        <Card icon={FlaskConical} title="What the tests say (on the buggy file)">
          <details>
            <summary className="cursor-pointer text-sm text-muted-foreground">Show the pytest output</summary>
            <div className="mt-2"><Markdown compact>{fence("text", debug.failing_output)}</Markdown></div>
          </details>
          <details className="mt-2">
            <summary className="cursor-pointer text-sm text-muted-foreground">Show the tests ({kata.tests.path})</summary>
            <div className="mt-2"><Markdown compact>{fence("python", kata.tests.content)}</Markdown></div>
          </details>
        </Card>
        <Card icon={Lightbulb} title={`Hints (${hints}/${debug.hints.length})`}>
          {hints === 0 && <p className="mb-3 text-sm text-muted-foreground">Stuck? Open one at a time.</p>}
          <ol className="mb-3 space-y-2">{debug.hints.slice(0, hints).map((h, i) => <li key={i} className="flex gap-2 text-[15px] leading-relaxed"><span className="text-muted-foreground">{i + 1}.</span><div className="min-w-0 flex-1"><Markdown compact>{h}</Markdown></div></li>)}</ol>
          {hints < debug.hints.length && <Button size="sm" variant="ghost" onClick={() => setHints(hints + 1)}><Lightbulb /> Show hint {hints + 1}</Button>}
        </Card>
        {explanation && (
          <Card icon={KeyRound} title="What was wrong" className="border border-primary/20">
            <Markdown compact>{explanation}</Markdown>
            {solution && <details className="mt-3"><summary className="cursor-pointer text-sm text-muted-foreground">The correct file</summary><div className="mt-2"><Markdown compact>{fence("python", solution.content)}</Markdown></div></details>}
          </Card>
        )}
        {debug.attempts.length > 0 && (
          <Card icon={History} title="Your earlier prompts">
            <ul className="space-y-3">{debug.attempts.map((a) => (
              <li key={a.created_at} className="text-sm">
                <div className="flex items-center gap-2 text-xs text-muted-foreground">
                  {a.passed ? <CheckCircle2 className="size-3.5 text-primary" /> : <XCircle className="size-3.5 text-destructive" />}
                  lines {a.marked_lines.join(", ")} · <span suppressHydrationWarning>{new Date(a.created_at).toLocaleString()}</span>
                </div>
                <p className="mt-1 whitespace-pre-wrap">{a.prompt}</p>
              </li>
            ))}</ul>
          </Card>
        )}
      </div>

      <div className="space-y-5">
        <Card icon={MousePointerClick} title={`1 · Click the line(s) with the bug (up to ${max})`}>
          <CodeView code={debug.code} marked={marked} bugLines={bugLines} onToggle={toggle} disabled={pending} />
          <p className="mt-2 text-xs text-muted-foreground">{marked.length ? `Marked: line ${marked.join(", ")}.` : "Nothing marked yet."}{bugLines ? " The red bar shows where the bug was." : ""}</p>
        </Card>

        <section className="glass overflow-hidden rounded-2xl">
          <div className="border-b border-white/[0.07] bg-white/[0.03] px-4 py-2.5">
            <span className="eyebrow flex items-center gap-2"><MessageSquareText className="size-3.5" /> 2 · Your fix prompt for the AI</span>
          </div>
          <textarea value={prompt} onChange={(e) => setPrompt(e.target.value)} rows={5} maxLength={2000} disabled={pending}
            aria-label="Your fix prompt" placeholder={"Say what is wrong and exactly what to change, as you would to a coding assistant.\nFor example: \"In <function>, <what is wrong and why>. On line <n>, change <this> to <that>.\""}
            className="w-full resize-y bg-transparent px-4 py-3 text-[14px] leading-[1.6] outline-none placeholder:text-white/25" />
        </section>
        <p className="text-xs text-muted-foreground">The AI applies only the change you describe. &quot;Fix the bug&quot; changes nothing. Then the {kata.test_names.length} tests run on the result.</p>
        <div className="flex flex-wrap items-center gap-3">
          <Button size="lg" onClick={submit} disabled={!canSubmit}>{pending ? <Loader2 className="animate-spin" /> : <Send />} Apply my fix</Button>
          {pending ? <span role="status" className="text-sm text-muted-foreground">{PHASES[phase]}</span>
            : <span className="text-sm text-muted-foreground">{passed ? "Passed. You can keep practising prompts." : marked.length === 0 ? "Mark a line first." : prompt.trim().length < 15 ? "Write the prompt." : "No limit on tries."}</span>}
        </div>
        {!kata.tracking && <p className="text-xs text-warn">Progress is not saved until the kata migrations are applied on the server.</p>}
        {error && <div role="alert" className="flex items-start gap-2 rounded-xl border border-destructive/30 bg-destructive/5 px-4 py-3 text-sm text-destructive"><TriangleAlert className="mt-0.5 size-4 shrink-0" /> {error}</div>}

        {result && (
          <section className={cn("space-y-4 rounded-2xl border px-5 py-4", result.passed ? "border-primary/30 bg-primary/5" : "border-warn/30 bg-warn/5")} aria-live="polite">
            <p className={cn("font-medium", result.passed ? "text-primary" : "text-warn")}>
              {result.passed ? "Fixed. The bug is found and every test passes." : "Not fixed yet."}
              {result.skill ? <span className="ml-2 text-sm text-muted-foreground">+{result.skill.delta.toFixed(2)} {result.skill.slug}</span> : null}
            </p>
            <ul className="space-y-1.5">
              <Check ok={result.located}>{result.located ? "You marked the right line." : "The line(s) you marked are not where the bug is."}</Check>
              <Check ok={result.applied}>{result.applied ? `The AI applied your change: ${result.note}` : `Nothing was changed: ${result.note}`}</Check>
              {result.applied && <Check ok={!result.too_big}>{result.too_big ? `The change touched ${result.changed_lines} lines. Ask for a smaller, precise change.` : `Small change (${result.changed_lines} line${result.changed_lines === 1 ? "" : "s"}).`}</Check>}
              {result.report && <Check ok={result.report.all_passed}>{result.report.passed}/{result.report.expected} tests pass.</Check>}
            </ul>
            {result.patch && <Markdown compact>{fence("diff", result.patch)}</Markdown>}
            {result.report && !result.report.all_passed && <Report report={result.report} />}
          </section>
        )}

        {!explanation && (
          <div className="text-sm">
            {confirmReveal ? (
              <div className="flex flex-wrap items-center gap-3 rounded-xl border border-white/10 px-4 py-3">
                <span className="text-muted-foreground">Seeing the answer first means a later pass counts as practice (no skill points). Show it?</span>
                <Button size="sm" variant="outline" onClick={reveal} disabled={pending}><Eye /> Show the answer</Button>
                <Button size="sm" variant="ghost" onClick={() => setConfirmReveal(false)}>Keep trying</Button>
              </div>
            ) : (
              <button onClick={() => setConfirmReveal(true)} className="text-muted-foreground underline-offset-4 hover:text-foreground hover:underline">I&apos;m stuck: show me the bug</button>
            )}
          </div>
        )}
      </div>
    </div>
  );
}
