import { ShieldAlert } from "lucide-react";

/**
 * Shown on Project Management lessons and wherever you write something that is graded. PM topics touch contracts,
 * procurement, people and finance, where the rules depend on the country and the company; and everything you submit is
 * sent to Claude (Anthropic) to be graded.
 */
export function AdviceNotice({ submit = false, advice = true }: { submit?: boolean; advice?: boolean }) {
  return (
    <p className="flex items-start gap-2 rounded-xl border border-white/[0.08] bg-white/[0.02] px-3.5 py-2.5 text-xs leading-relaxed text-muted-foreground">
      <ShieldAlert className="mt-0.5 size-3.5 shrink-0" />
      <span>
        {advice && "Educational material, not legal, contractual, HR or financial advice. Contract, employment and finance rules differ by country and company: check yours, or ask a professional, before acting on it."}
        {submit && " What you submit is sent to Claude (Anthropic) to be graded. If it involves real people, customers or confidential numbers, describe a fictional company instead."}
      </span>
    </p>
  );
}
