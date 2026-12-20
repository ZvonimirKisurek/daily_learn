import type { Metadata } from "next";
import { notFound } from "next/navigation";
import { Suspense } from "react";
import { ApiProblem } from "@/components/api-problem";
import { ReadingSkeleton } from "@/components/practice/skeletons";
import { ReadingView } from "@/components/reading/reading-view";
import { ApiError, attempt, getAudioScript, getTask } from "@/lib/api";

export const metadata: Metadata = { title: "Chapter" };

/** `params` is per-request data, so (with Cache Components) it is read inside <Suspense>; the shell paints first. */
export default function ReadPage({ params, searchParams }: { params: Promise<{ taskId: string }>; searchParams: Promise<{ listen?: string }> }) {
  return <Suspense fallback={<ReadingSkeleton />}><Content params={params} searchParams={searchParams} /></Suspense>;
}

async function Content({ params, searchParams }: { params: Promise<{ taskId: string }>; searchParams: Promise<{ listen?: string }> }) {
  const [{ taskId }, { listen }] = await Promise.all([params, searchParams]);
  // the audio script is optional: an older API without it just means no Listen panel
  const [[detail, err], [audio]] = await Promise.all([attempt(getTask(taskId)), attempt(getAudioScript(taskId))]);
  if (err instanceof ApiError && (err.status === 404 || err.status === 422)) notFound();
  if (!detail) return <ApiProblem error={err} />;
  if (!detail.reading) notFound();
  return <ReadingView detail={detail} audio={audio} listen={listen !== undefined} />;
}
