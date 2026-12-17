"use client";

import { useState, useTransition } from "react";
import { CircleCheck, Loader2, PenLine, TriangleAlert } from "lucide-react";
import { submitMemoAction } from "@/app/actions";
import { AdviceNotice } from "@/components/advice-notice";
import { Markdown } from "@/components/markdown";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import type { InsightMeta, MemoResult, Task } from "@/lib/types";
import { cn } from "@/lib/utils";
import { ExternalLink, H } from "./task-bodies";

const MIN = 150, MAX = 250;
// Same rule as the server (Python's Unicode \w): letters in any language, so "kašnjenje" is one word, not two.
const countWords = (s: string) => (s.match(/[\p{L}\p{M}\p{N}_]+(?:['’-]+[\p{L}\p{M}\p{N}_]+)*/gu) ?? []).length;
const CITE = /\[(\d{1,2})\]/g;

/**
 * The lesson's third part: YOUR memo on a real decision (150-250 words, citing the articles as [1], [2]). The rules are
 * checked by code and then it counts; two independent AI passes give feedback that is advisory only.
 */
export function MemoForm({ m, task, locked, management }: { m: InsightMeta; task: Task; locked: string | null; management: boolean }) {
  const [text, setText] = useState("");
  const [result, setResult] = useState<MemoResult | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [pending, start] = useTransition();
  const n = countWords(text);
  const cited = [...text.matchAll(CITE)].map((c) => Number(c[1]));
  const badCite = cited.filter((c) => c < 1 || c > m.evidence.length);
  // Why the button is still grey, in words (it used to stay disabled without saying why).
  const why = n < MIN ? `${MIN - n} more word${MIN - n === 1 ? "" : "s"} needed`
    : n > MAX ? `${n - MAX} word${n - MAX === 1 ? "" : "s"} too many`
    : !cited.length ? `cite at least one article as [1]${m.evidence.length > 1 ? `-[${m.evidence.length}]` : ""}`
    : badCite.length ? `there is no article [${badCite[0]}]; this lesson has ${m.evidence.length}` : null;
  const ok = why === null;

  function send() {
    setError(null);
    start(async () => {
      const r = await submitMemoAction(task.id, text);
      if (r.ok) setResult(r.data);
      else setError(r.error);
    });
  }

  const e = result?.evaluation;
  return (
    <div className="text-sm leading-relaxed">
      <p className="mb-3 rounded-lg border border-warn/20 bg-warn/5 px-3.5 py-2.5 text-warn/90"><span className="eyebrow mr-2 !text-warn/80">Decide</span>{m.headline}</p>
      <p className="text-muted-foreground">{m.thesis}</p>
      <H>Evidence (cite as [1], [2] ...)</H>
      <ol className="space-y-1.5">
        {m.evidence.map((a, i) => (
          <li key={a.ref_id} className="flex gap-2"><span className="font-mono text-xs text-muted-foreground">[{i + 1}]</span>
            <span>{a.url ? <ExternalLink href={a.url}>{a.title}</ExternalLink> : a.title} <span className="text-xs text-muted-foreground">· {a.source}</span></span></li>
        ))}
      </ol>

      {task.completed && !result ? (
        <p className="mt-4 flex items-center gap-2 text-primary"><CircleCheck className="size-4" /> Memo handed in{task.evaluation_score ? ` · advisory score ${task.evaluation_score}/10` : ""}.</p>
      ) : !result && (
        <>
          <H>Your memo</H>
          <p className="mb-2 text-xs text-muted-foreground">Recommend one course of action in the first two sentences, use at least one fact from the articles, and name the main cost or risk (with a number if you can) or what would change your mind.</p>
          <textarea value={text} onChange={(ev) => setText(ev.target.value)} disabled={!!locked || pending} rows={9} maxLength={4000}
            placeholder={locked ?? "We should ... because ... [1]. The trade-off is ..."}
            className="w-full rounded-xl border border-white/10 bg-white/[0.03] p-3 text-sm outline-none focus:border-primary/50 disabled:opacity-60" />
          <div className="mt-2 flex flex-wrap items-center justify-between gap-2">
            <span className={cn("font-mono text-xs", n > MAX || (n > 0 && n < MIN) ? "text-warn" : "text-muted-foreground")}>
              {n} / {MIN}-{MAX} words{n > 0 && why && !locked ? <span className="text-warn"> · {why}</span> : null}
            </span>
            <Button onClick={send} disabled={!ok || !!locked || pending}>{pending ? <><Loader2 className="animate-spin" /> Two readers are grading (up to 2 min)</> : <><PenLine /> Hand in the memo</>}</Button>
          </div>
          <div className="mt-3"><AdviceNotice submit advice={management} /></div>
        </>
      )}
      {error && <p role="alert" className="mt-3 flex items-center gap-2 text-destructive"><TriangleAlert className="size-4" /> {error}</p>}

      {result && (
        <div className="mt-4 space-y-2">
          <p className="flex items-center gap-2 text-primary"><CircleCheck className="size-4" /> Handed in: it counts for the lesson (+{result.xp} XP).</p>
          {!e ? <p className="text-muted-foreground">AI feedback is not available right now; your memo still counts.</p> : (
            <>
              <div className="flex flex-wrap items-center gap-2">
                <Badge variant={e.passed ? "primary" : "warn"}>Advisory score {e.score}/10</Badge>
                {e.provisional && <Badge variant="warn">provisional: the two readers disagreed ({e.pass_scores.join(" vs ")})</Badge>}
                {e.autofail.map((a) => <Badge key={a} variant="warn">{a}</Badge>)}
              </div>
              <p>{e.summary}</p>
              <Markdown compact>{e.feedback_markdown}</Markdown>
              <p className="text-xs text-muted-foreground">Feedback only: it does not block your progress. Disagree? Note it in the weekly retro.</p>
            </>
          )}
        </div>
      )}
    </div>
  );
}
