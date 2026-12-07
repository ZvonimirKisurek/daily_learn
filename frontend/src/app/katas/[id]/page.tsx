import type { Metadata } from "next";
import Link from "next/link";
import { notFound } from "next/navigation";
import { Suspense } from "react";
import { ArrowLeft, ArrowRight, Code2, Compass, Languages, Target } from "lucide-react";
import { ApiProblem } from "@/components/api-problem";
import { KataWorkspace } from "@/components/katas/kata-workspace";
import { Markdown } from "@/components/markdown";
import { Reveal } from "@/components/motion";
import { Badge } from "@/components/ui/badge";
import { Skeleton } from "@/components/ui/skeleton";
import { ApiError, attempt, getKata } from "@/lib/api";

export const metadata: Metadata = { title: "Code kata" };

export default function KataPage({ params }: { params: Promise<{ id: string }> }) {
  return <Suspense fallback={<div className="grid gap-8 lg:grid-cols-2"><Skeleton className="h-96 rounded-2xl" /><Skeleton className="h-96 rounded-2xl" /></div>}><Content params={params} /></Suspense>;
}

const Block = ({ icon: Icon, title, children }: { icon: typeof Target; title: string; children: React.ReactNode }) => (
  <section className="glass rounded-2xl p-5">
    <h3 className="eyebrow mb-3 flex items-center gap-2"><Icon className="size-3.5" /> {title}</h3>
    {children}
  </section>
);

async function Content({ params }: { params: Promise<{ id: string }> }) {
  const { id } = await params;
  const [k, err] = await attempt(getKata(id));
  if (err instanceof ApiError && err.status === 404) notFound();
  if (!k) return <ApiProblem error={err} />;
  return (
    <div>
      <div className="mb-6 flex flex-wrap items-center justify-between gap-3 text-sm">
        <Link href="/katas" className="inline-flex items-center gap-1.5 text-muted-foreground transition-colors hover:text-foreground"><ArrowLeft className="size-4" /> All katas</Link>
        <div className="flex gap-4">
          {k.prev_id && <Link href={`/katas/${k.prev_id}`} className="inline-flex items-center gap-1 text-muted-foreground hover:text-foreground"><ArrowLeft className="size-3.5" /> Previous</Link>}
          {k.next_id && <Link href={`/katas/${k.next_id}`} className="inline-flex items-center gap-1 text-muted-foreground hover:text-foreground">Next <ArrowRight className="size-3.5" /></Link>}
        </div>
      </div>
      <Reveal>
        <header className="mb-8 max-w-3xl">
          <div className="eyebrow mb-3 flex items-center gap-2 !text-primary"><Code2 className="size-3.5" /> Code kata · Level {k.level} · {k.level_title}</div>
          <h1 className="text-4xl font-semibold leading-[1.1] tracking-tight sm:text-5xl"><span className="gradient-text">{k.title}</span></h1>
          <div className="mt-4 flex flex-wrap gap-2">
            <Badge variant="outline">{k.minutes} min</Badge>
            <Badge variant="outline">{k.topic}</Badge>
            <Badge variant="outline">graded by {k.test_names.length} tests</Badge>
            {k.progress.passed && <Badge variant="primary">passed</Badge>}
          </div>
        </header>
      </Reveal>
      <div className="grid gap-8 lg:grid-cols-2">
        <div className="space-y-5">
          <Block icon={Target} title="The task"><Markdown compact>{k.task}</Markdown></Block>
          <Block icon={Compass} title="Why an AI engineer needs this"><Markdown compact>{k.why}</Markdown></Block>
          <Block icon={Languages} title="From Kotlin and Swift"><Markdown compact>{k.bridge}</Markdown></Block>
        </div>
        <div className="lg:sticky lg:top-20 lg:self-start"><KataWorkspace kata={k} /></div>
      </div>
    </div>
  );
}
