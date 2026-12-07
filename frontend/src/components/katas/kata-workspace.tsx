"use client";

import { useState, useTransition } from "react";
import { CheckCircle2, Download, Eye, FileCode2, FlaskConical, KeyRound, Lightbulb, Loader2, Send, Terminal, TriangleAlert, XCircle } from "lucide-react";
import { revealKataAction, submitKataAction } from "@/app/actions";
import { Markdown } from "@/components/markdown";
import { Button } from "@/components/ui/button";
import type { KataDetail, KataFile, KataProgress, TestReport } from "@/lib/types";
import { cn } from "@/lib/utils";

const fence = (lang: string, code: string) => "````" + lang + "\n" + code.replace(/\n+$/, "") + "\n````";

function download(file: KataFile) {
  const url = URL.createObjectURL(new Blob([file.content], { type: "text/x-python" }));
  const a = document.createElement("a");
  a.href = url;
  a.download = file.path;
  a.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

const Card = ({ icon: Icon, title, children }: { icon: typeof Terminal; title: string; children: React.ReactNode }) => (
  <section className="glass rounded-2xl p-5">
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
          {status !== "PASSED" && <span className="text-xs text-muted-foreground">{status.toLowerCase()}</span>}
        </li>
      ))}
    </ul>
  );
}

/** Set-up, hints, the pasted test run and the solution: everything that changes while you work on a kata. */
export function KataWorkspace({ kata }: { kata: KataDetail }) {
  const [progress, setProgress] = useState<KataProgress>(kata.progress);
  const [solution, setSolution] = useState<KataFile | null>(kata.solution);
  const [hints, setHints] = useState(0);
  const [output, setOutput] = useState("");
  const [summary, setSummary] = useState<string | null>(null);
  const [skillDelta, setSkillDelta] = useState<number | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [confirmReveal, setConfirmReveal] = useState(false);
  const [pending, start] = useTransition();
  const report = progress.last_report;
  const folder = kata.id.replace(/-/g, "_");

  function submit() {
    if (pending || !output.trim()) return;
    setError(null);
    start(async () => {
      const res = await submitKataAction(kata.id, output);
      if (!res.ok) return setError(res.error);
      setProgress(res.data.progress);
      setSummary(res.data.summary);
      setSkillDelta(res.data.skill?.delta ?? null);
      if (res.data.solution) setSolution(res.data.solution);
    });
  }

  function reveal() {
    setError(null);
    start(async () => {
      const res = await revealKataAction(kata.id);
      if (!res.ok) return setError(res.error);
      setProgress(res.data.progress);
      setSolution(res.data.solution);
      setConfirmReveal(false);
    });
  }

  return (
    <div className="space-y-5">
      <Card icon={Terminal} title="1 · Set up (once per kata)">
        <div className="mb-3 flex flex-wrap gap-2">
          <Button size="sm" variant="outline" onClick={() => download(kata.starter)}><Download /> {kata.starter.path}</Button>
          <Button size="sm" variant="outline" onClick={() => download(kata.tests)}><Download /> {kata.tests.path}</Button>
        </div>
        <p className="mb-2 text-sm text-muted-foreground">Put both files in one folder, then in a terminal:</p>
        <Markdown compact>{fence("bash", `mkdir ${folder} && cd ${folder}   # move the two files here\npython -m venv .venv && source .venv/bin/activate\n${kata.install_command}\n${kata.run_command}`)}</Markdown>
        <p className="mt-2 text-xs text-muted-foreground">Every test fails at first: that is the starting point. Edit {kata.starter.path} until they all pass. Do not edit the test file.</p>
      </Card>

      <Card icon={FileCode2} title="2 · The code">
        <details className="group mb-2" open={!progress.passed}>
          <summary className="cursor-pointer text-sm text-muted-foreground">Starter: {kata.starter.path}</summary>
          <div className="mt-2"><Markdown compact>{fence("python", kata.starter.content)}</Markdown></div>
        </details>
        <details className="group">
          <summary className="cursor-pointer text-sm text-muted-foreground">Tests: {kata.tests.path} ({kata.test_names.length})</summary>
          <div className="mt-2"><Markdown compact>{fence("python", kata.tests.content)}</Markdown></div>
        </details>
      </Card>

      <Card icon={Lightbulb} title={`Hints (${hints}/${kata.hints.length})`}>
        {hints === 0 && <p className="mb-3 text-sm text-muted-foreground">Stuck for more than 10 minutes? Open one hint at a time: each gives away a little more.</p>}
        <ol className="mb-3 space-y-2">{kata.hints.slice(0, hints).map((h, i) => <li key={i} className="flex gap-2 text-[15px] leading-relaxed"><span className="text-muted-foreground">{i + 1}.</span><div className="min-w-0 flex-1"><Markdown compact>{h}</Markdown></div></li>)}</ol>
        {hints < kata.hints.length && <Button size="sm" variant="ghost" onClick={() => setHints(hints + 1)}><Lightbulb /> Show hint {hints + 1}</Button>}
      </Card>

      <section className="glass overflow-hidden rounded-2xl">
        <div className="flex items-center justify-between border-b border-white/[0.07] bg-white/[0.03] px-4 py-2.5">
          <span className="eyebrow flex items-center gap-2"><FlaskConical className="size-3.5" /> 3 · pytest output</span>
          <span className="font-mono text-xs text-muted-foreground">{kata.run_command}</span>
        </div>
        <textarea value={output} onChange={(e) => setOutput(e.target.value)} spellCheck={false} rows={8} aria-label="Paste the pytest -v output"
          placeholder={`Paste the whole output of\n${kata.run_command}\ne.g. ${kata.tests.path}::${kata.test_names[0]} PASSED`}
          className="w-full resize-y bg-transparent px-4 py-3 font-mono text-[12.5px] leading-[1.6] text-[#e6edf3] outline-none placeholder:text-white/25" />
      </section>
      <div className="flex flex-wrap items-center gap-3">
        <Button size="lg" onClick={submit} disabled={pending || !output.trim()}>{pending ? <Loader2 className="animate-spin" /> : <Send />} Check my run</Button>
        <span className="text-sm text-muted-foreground">{progress.passed ? "Passed. You can keep submitting runs after a refactor." : progress.attempts ? `${progress.attempts} ${progress.attempts === 1 ? "run" : "runs"} submitted` : "No limit on runs."}</span>
      </div>
      {!kata.tracking && <p className="text-xs text-warn">Progress is not saved until the kata_progress migration is applied on the server.</p>}
      {error && <div role="alert" className="flex items-start gap-2 rounded-xl border border-destructive/30 bg-destructive/5 px-4 py-3 text-sm text-destructive"><TriangleAlert className="mt-0.5 size-4 shrink-0" /> {error}</div>}

      {report && (
        <section className={cn("rounded-2xl border px-5 py-4", report.all_passed ? "border-primary/30 bg-primary/5" : "border-warn/30 bg-warn/5")} aria-live="polite">
          <p className={cn("mb-3 font-medium", report.all_passed ? "text-primary" : "text-warn")}>
            {report.all_passed ? "All tests pass. Kata done." : `${report.passed}/${report.expected} tests pass. Keep going.`}
            {skillDelta ? <span className="ml-2 text-sm text-muted-foreground">+{skillDelta.toFixed(2)} {kata.skill}</span> : null}
          </p>
          <Report report={report} />
          {summary && !report.all_passed && report.missing.length > 0 && <p className="mt-3 text-xs text-muted-foreground">Missing tests count as not passed: paste the full output of the run command (with -v).</p>}
        </section>
      )}

      {solution ? (
        <Card icon={KeyRound} title="Solution">
          <p className="mb-3 text-sm text-muted-foreground">One clean way to do it. Compare with yours: what is simpler, what did it handle that you did not?</p>
          <Markdown compact>{fence("python", solution.content)}</Markdown>
        </Card>
      ) : (
        <div className="text-sm">
          {confirmReveal ? (
            <div className="flex flex-wrap items-center gap-3 rounded-xl border border-white/10 px-4 py-3">
              <span className="text-muted-foreground">Seeing it first means a later pass counts as practice (no skill points). Show it?</span>
              <Button size="sm" variant="outline" onClick={reveal} disabled={pending}><Eye /> Show the solution</Button>
              <Button size="sm" variant="ghost" onClick={() => setConfirmReveal(false)}>Keep trying</Button>
            </div>
          ) : (
            <button onClick={() => setConfirmReveal(true)} className="text-muted-foreground underline-offset-4 hover:text-foreground hover:underline">I&apos;m stuck: show me the solution</button>
          )}
        </div>
      )}
    </div>
  );
}
