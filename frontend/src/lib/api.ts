import "server-only";

import { withTrack, type Track } from "./tracks";
import type {
  AuditItem, AuditReviewInput, NextLesson, Completion, Exam, ExamKind, ExamResult,
  GradeResult, Habit, KataDebugResult, KataDetail, KataList, KataSubmitResult, LearningPath, Mastery, MathAnswer, MathDrill, MemoResult, Progress, QuizResult, RecallCheck, Retro, RetroInput, ReviewCard, ReviewQuiz, ReviewQuizAnswer, ReviewQuizResult, Skill, SubmissionResult,
  AudioScript, TaskDetail, Today,
} from "./types";

/**
 * Server-side client for the FastAPI backend.
 *
 * `server-only` makes the build fail if a Client Component ever imports this file, so API_TOKEN can never
 * ship to the browser. The browser talks only to Next.js; Next.js (server components and server actions) talks to FastAPI. That is why the backend needs no browser-facing auth and why
 * CORS never comes into play on the main path.
 */
const BASE = process.env.API_URL ?? "http://localhost:8000";
const TOKEN = process.env.API_TOKEN ?? "";

export type ApiErrorKind = "network" | "auth" | "client" | "server";

export class ApiError extends Error {
  constructor(public kind: ApiErrorKind, public status: number | null, message: string) {
    super(message);
    this.name = "ApiError";
  }
}

async function request<T>(path: string, init: RequestInit = {}, timeoutMs = 15_000): Promise<T> {
  let res: Response;
  try {
    res = await fetch(`${BASE}${path}`, {
      ...init,
      cache: "no-store", // personal, live data: never serve a stale briefing or completion state
      signal: AbortSignal.timeout(timeoutMs),
      headers: { "Content-Type": "application/json", ...(TOKEN ? { Authorization: `Bearer ${TOKEN}` } : {}), ...init.headers },
    });
  } catch {
    throw new ApiError("network", null, `Cannot reach the API at ${BASE}. Is uvicorn running?`);
  }
  if (!res.ok) {
    const detail = await res.json().then((j) => (typeof j.detail === "string" ? j.detail : "")).catch(() => "");
    if (res.status === 401) throw new ApiError("auth", 401, "The API rejected API_TOKEN. Check it matches the backend's API_TOKEN.");
    throw new ApiError(res.status >= 500 ? "server" : "client", res.status, detail || `API error ${res.status}`);
  }
  return res.json() as Promise<T>;
}

export const getToday = (track: Track = "ai") => request<Today>(withTrack("/api/today", track));
/** Where you stopped: the oldest unfinished lesson (lessons are done in order), or today's when all are done. */
export const getNext = (track: Track = "ai") => request<NextLesson>(withTrack("/api/next", track));
/** Every YYYY-MM-DD that has a stored briefing (oldest first). Drives which calendar cells are clickable. */
export const getHistory = (track: Track = "ai") => request<string[]>(withTrack("/api/briefings/history", track));
/** One day's briefing, same shape as getToday(). Rejects with ApiError(status 404) for a date with no stored briefing. */
/** Every YYYY-MM-DD whose lesson is fully finished. The calendar shows these green, unfinished ones yellow. */
export const getDoneDays = (track: Track = "ai") => request<string[]>(withTrack("/api/briefings/done", track));
export const getDay = (date: string, track: Track = "ai") => request<Today>(withTrack(`/api/briefings/${date}`, track));
export const getSkills = () => request<Skill[]>("/api/skills");
export const completeTask = (id: string) => request<Completion>(`/api/tasks/${id}/complete`, { method: "POST" });
export const getTask = (id: string) => request<TaskDetail>(`/api/tasks/${id}`);
/** Grading is an LLM call that can take 10-60 s, so this one request gets a long timeout. */
export const submitTask = (id: string, submission: string, testOutput?: string) =>
  request<SubmissionResult>(`/api/tasks/${id}/submit`, { method: "POST", body: JSON.stringify({ submission, test_output: testOutput || null }) }, 150_000);
/** Learning path: level, XP, streak, knowledge score, exam status and every level's status. */
export const getProgress = (track: Track = "ai") => request<Progress>(withTrack("/api/progress", track));
/** Two grading passes (10-60 s each on the subscription): long timeout. */
export const submitMemo = (id: string, memo: string) =>
  request<MemoResult>(`/api/tasks/${id}/memo`, { method: "POST", body: JSON.stringify({ memo }) }, 240_000);
export const submitQuiz = (id: string, answers: number[]) =>
  request<QuizResult>(`/api/tasks/${id}/quiz`, { method: "POST", body: JSON.stringify({ answers }) });
/** Hands-free lessons: the words the voice reads, and whether a natural-voice MP3 can be (or already is) made. */
export const getAudioScript = (id: string) => request<AudioScript>(`/api/tasks/${id}/audio/script`);
/** Makes the MP3 the first time (text-to-speech of a whole chapter: 20-90 s), instant afterwards. */
export const prepareAudio = (id: string) => request<{ ready: boolean; bytes: number }>(`/api/tasks/${id}/audio/prepare`, { method: "POST" }, 240_000);
/** The stored MP3 as raw bytes (route handler /audio/[taskId] serves it to the browser with Range support). */
export async function getAudioBytes(id: string): Promise<ArrayBuffer> {
  const res = await fetch(`${BASE}/api/tasks/${id}/audio`, {
    cache: "no-store", signal: AbortSignal.timeout(240_000), headers: TOKEN ? { Authorization: `Bearer ${TOKEN}` } : {},
  }).catch(() => { throw new ApiError("network", null, `Cannot reach the API at ${BASE}.`); });
  if (!res.ok) throw new ApiError(res.status >= 500 ? "server" : "client", res.status, `audio ${res.status}`);
  return res.arrayBuffer();
}
/** The voice quiz: is this one answer right? Records nothing; a wrong answer does not reveal the right option. */
export const checkQuizAnswer = (id: string, question: number, answer: number) =>
  request<{ correct: boolean; explanation: string | null }>(`/api/tasks/${id}/quiz/check`, { method: "POST", body: JSON.stringify({ question, answer }) });
/** A level exam may be written by the LLM on the spot (10-40 s): long timeout. */
export const startExam = (kind: ExamKind, track: Track = "ai") =>
  request<Exam>("/api/exams/start", { method: "POST", body: JSON.stringify({ kind, track }) }, 150_000);
export const submitExam = (id: string, answers: number[]) =>
  request<ExamResult>(`/api/exams/${id}/submit`, { method: "POST", body: JSON.stringify({ answers }) });
export const saveNotes = (id: string, notes: string) =>
  request<{ notes: string; updated_at: string | null }>(`/api/tasks/${id}/notes`, { method: "PUT", body: JSON.stringify({ notes }) });
export const queueBriefing = (track: Track = "ai") =>
  request<{ queued: boolean; reason: string | null }>(withTrack("/api/briefing/generate", track), { method: "POST" });


/** Await a promise into a [value, error] tuple so Server Components can branch without JSX inside try/catch. */
export async function attempt<T>(p: Promise<T>): Promise<[T, null] | [null, unknown]> {
  try {
    return [await p, null];
  } catch (e) {
    return [null, e];
  }
}

// ---------------------------------------------------------------------------- mastery loop
export const getMastery = () => request<Mastery>("/api/mastery");
/** Streak, freezes, active days this month and today's goal for every active path. */
export const getHabit = () => request<Habit>("/api/habit");
export const getReviews = (limit?: number) => request<ReviewCard[]>(`/api/reviews${limit ? `?limit=${limit}` : ""}`);
export const getReviewReference = (id: string) => request<{ id: string; context: string }>(`/api/reviews/${id}/reference`);
/** An LLM call (a few seconds); schedules nothing. */
export const checkReview = (id: string, answer: string) =>
  request<RecallCheck>(`/api/reviews/${id}/check`, { method: "POST", body: JSON.stringify({ answer }) }, 90_000);
export const gradeReview = (id: string, grade: number, answer: string, feedback: RecallCheck | null) =>
  request<GradeResult>(`/api/reviews/${id}/grade`, { method: "POST", body: JSON.stringify({ grade, answer, feedback }) });
/** The first call per card writes the quiz with an LLM (a few seconds); later calls are cached. */
export const getReviewQuiz = (id: string) => request<ReviewQuiz>(`/api/reviews/${id}/quiz`, {}, 90_000);
/** A written answer that is not an accepted spelling is judged by an LLM (a few seconds). */
export const answerReviewQuiz = (id: string, variant: number, answer: ReviewQuizAnswer) =>
  request<ReviewQuizResult>(`/api/reviews/${id}/quiz`, { method: "POST", body: JSON.stringify({ variant, ...answer }) }, 90_000);
export const suspendReview = (id: string, suspended: boolean) =>
  request<ReviewCard>(`/api/reviews/${id}/suspend`, { method: "POST", body: JSON.stringify({ suspended }) });
export const getRetro = (weekStart: string) => request<Retro>(`/api/retro/${weekStart}`);
export const putRetro = (weekStart: string, body: RetroInput) => request<Retro>(`/api/retro/${weekStart}`, { method: "PUT", body: JSON.stringify(body) });
export const getMath = () => request<MathDrill>("/api/math/today");
/** Code katas: the library with progress, one kata, a pasted pytest run (graded by code), and revealing the solution. */
export const getKatas = () => request<KataList>("/api/katas");
export const getKata = (id: string) => request<KataDetail>(`/api/katas/${encodeURIComponent(id)}`);
export const submitKata = (id: string, testOutput: string) =>
  request<KataSubmitResult>(`/api/katas/${encodeURIComponent(id)}/submit`, { method: "POST", body: JSON.stringify({ test_output: testOutput }) });
/** Debug mode: an AI applies the fix prompt (10-60 s), then the tests run: long timeout. */
export const debugKata = (id: string, markedLines: number[], prompt: string) =>
  request<KataDebugResult>(`/api/katas/${encodeURIComponent(id)}/debug`, { method: "POST", body: JSON.stringify({ marked_lines: markedLines, prompt }) }, 150_000);
export const revealKata = (id: string) => request<KataDetail>(`/api/katas/${encodeURIComponent(id)}/reveal`, { method: "POST" });
export const answerMath = (day: string, idx: number, answer: string) =>
  request<MathAnswer>(`/api/math/${day}/${idx}/answer`, { method: "POST", body: JSON.stringify({ answer }) });
/** Learning paths: which ones the learner takes; and the Project Management path's daily drill (same shape as math). */
export const getPaths = () => request<LearningPath[]>("/api/paths");
export const setPath = (track: Track, active: boolean) => request<LearningPath[]>(`/api/paths/${track}`, { method: "PUT", body: JSON.stringify({ active }) });
export const getPmDrill = () => request<MathDrill>("/api/pm-drill/today");
export const answerPmDrill = (day: string, idx: number, answer: string) =>
  request<MathAnswer>(`/api/pm-drill/${day}/${idx}/answer`, { method: "POST", body: JSON.stringify({ answer }) });

// ---------------------------------------------------------------------------- content audit
export const getAuditQueue = () => request<AuditItem[]>("/api/audit/queue", {}, 30_000);
export const getAuditItem = (type: string, id: string) => request<Record<string, unknown>>(`/api/audit/item/${encodeURIComponent(type)}/${encodeURIComponent(id)}`);
export const postAuditReview = (body: AuditReviewInput) => request<{ recorded: boolean }>("/api/audit/reviews", { method: "POST", body: JSON.stringify(body) });
