"use client";

import { useState, useTransition } from "react";
import { useRouter } from "next/navigation";
import { submitAuditReviewAction } from "@/app/actions";
import type { AuditItem, AuditReviewInput } from "@/lib/types";

const VERDICTS: AuditReviewInput["verdict"][] = ["approve", "fix", "reject", "flag"];

export function AuditReview({ item, content, index, total }: { item: AuditItem; content: Record<string, unknown> | null; index: number; total: number }) {
  const router = useRouter();
  const [checks, setChecks] = useState<Record<string, boolean>>({});
  const [reviewer, setReviewer] = useState(() => (typeof window === "undefined" ? "" : localStorage.getItem("auditReviewer") ?? ""));
  const [role, setRole] = useState<"R1" | "R2">("R2");
  const [notes, setNotes] = useState("");
  const [minutes, setMinutes] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [pending, start] = useTransition();
  const next = () => router.push(`/audit?i=${Math.min(index, total - 2)}`);

  function send(verdict: AuditReviewInput["verdict"]) {
    setError(null);
    start(async () => {
      try { localStorage.setItem("auditReviewer", reviewer); } catch { /* private mode */ }
      const res = await submitAuditReviewAction({
        artifact_type: item.type, artifact_id: item.id, reviewer, role, verdict, checklist: checks,
        notes: notes.trim() || null, minutes: minutes ? Number(minutes) : null,
      });
      if (!res.ok) return setError(res.error);
      next();
    });
  }

  return (
    <article className="space-y-4 rounded-2xl border p-5">
      <div className="flex flex-wrap items-center justify-between gap-2 text-sm">
        <span className="font-mono">{item.type} · {index + 1}/{total}</span>
        <span className="text-muted-foreground">{item.why}</span>
      </div>
      {item.r0 && <pre className="overflow-x-auto rounded-lg bg-warn/10 p-3 text-xs">Automated check: {JSON.stringify(item.r0)}</pre>}
      <pre className="max-h-[28rem] overflow-auto whitespace-pre-wrap rounded-lg bg-muted p-3 text-xs">{content ? JSON.stringify(content, null, 2) : "Content not found."}</pre>
      <fieldset className="space-y-1">
        <legend className="mb-1 text-sm font-medium">Checklist</legend>
        {item.checklist.map((c) => (
          <label key={c} className="flex items-start gap-2 text-sm">
            <input type="checkbox" checked={!!checks[c]} onChange={(e) => setChecks((x) => ({ ...x, [c]: e.target.checked }))} className="mt-1" /> {c}
          </label>
        ))}
      </fieldset>
      <div className="grid grid-cols-1 gap-2 sm:grid-cols-3">
        <input suppressHydrationWarning aria-label="Reviewer" placeholder="Your name" value={reviewer} onChange={(e) => setReviewer(e.target.value)} className="rounded-md border bg-transparent px-2 py-2 text-sm sm:py-1" />
        <select aria-label="Role" value={role} onChange={(e) => setRole(e.target.value as "R1" | "R2")} className="rounded-md border bg-transparent px-2 py-2 text-sm sm:py-1">
          <option value="R2">R2 outside reviewer</option><option value="R1">R1 learner</option>
        </select>
        <input aria-label="Minutes" type="number" min={0} max={600} placeholder="Minutes" value={minutes} onChange={(e) => setMinutes(e.target.value)} className="rounded-md border bg-transparent px-2 py-2 text-sm sm:py-1" />
      </div>
      <textarea aria-label="Notes" placeholder="Notes: what is wrong, the correct answer, a source" value={notes} onChange={(e) => setNotes(e.target.value)} rows={3} className="w-full rounded-md border bg-transparent px-2 py-2 text-sm sm:py-1" />
      {error && <p role="alert" className="text-sm text-destructive">{error}</p>}
      <div className="flex flex-wrap gap-2">
        {VERDICTS.map((v) => (
          <button key={v} type="button" disabled={pending || !reviewer.trim()} onClick={() => send(v)} className="rounded-md border px-3 py-2 text-sm capitalize sm:py-1 disabled:opacity-50">{v}</button>
        ))}
        {index + 1 < total && <button type="button" onClick={() => router.push(`/audit?i=${index + 1}`)} className="tap ml-auto px-2 text-sm text-muted-foreground underline">Skip</button>}
      </div>
    </article>
  );
}
