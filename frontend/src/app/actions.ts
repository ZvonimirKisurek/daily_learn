"use server";

import { refresh } from "next/cache";
import {
  answerMath, answerPmDrill, setPath, postAuditReview, ApiError, answerReviewQuiz, checkReview, completeTask, getReviewQuiz, getReviewReference, getTask, gradeReview,
  putRetro, debugKata, revealKata, submitKata, queueBriefing, saveNotes, startExam, submitExam, submitMemo, submitQuiz, submitTask, suspendReview, checkQuizAnswer, prepareAudio,
} from "@/lib/api";
import { parseTrack, type Track } from "@/lib/tracks";
import type {
  AuditReviewInput, Completion, Exam, ExamKind, ExamResult, GradeResult, KataDebugResult, KataDetail, KataSubmitResult, LearningPath, MathAnswer, MemoResult, QuizResult, RecallCheck, Retro, ReviewQuiz, ReviewQuizAnswer, ReviewQuizResult,
  RetroInput, SubmissionResult,
} from "@/lib/types";

const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;

export type ActionResult<T> = { ok: true; data: T } | { ok: false; error: string };

const message = (e: unknown) => (e instanceof ApiError ? e.message : "Unexpected error");

/**
 * Server Actions are public HTTP endpoints under the hood: treat arguments as untrusted and validate them.
 * `refresh()` re-renders this page's Server Components so every consumer (checklist, progress, skill chart)
 * gets fresh data from the API in the same round trip as the action's response.
 */
export async function completeTaskAction(taskId: string): Promise<ActionResult<Completion>> {
  if (!UUID.test(taskId)) return { ok: false, error: "Invalid task id" };
  try {
    const data = await completeTask(taskId);
    refresh();
    return { ok: true, data };
  } catch (e) {
    return { ok: false, error: message(e) };
  }
}

const validAnswers = (a: unknown): a is number[] => Array.isArray(a) && a.length <= 40 && a.every((x) => Number.isInteger(x) && x >= 0 && x < 10);

/** The lesson's memo: code checks the rules, then it counts; the AI feedback is advisory. */
export async function submitMemoAction(taskId: string, memo: string): Promise<ActionResult<MemoResult>> {
  if (!UUID.test(taskId)) return { ok: false, error: "Invalid task id" };
  if (typeof memo !== "string" || memo.trim().length < 20 || memo.length > 4000) return { ok: false, error: "Write the memo first (150-250 words)." };
  try {
    const data = await submitMemo(taskId, memo);
    refresh();
    return { ok: true, data };
  } catch (e) {
    return { ok: false, error: message(e) };
  }
}

/** Reading quiz: passing completes the chapter and unlocks the hands-on exercise. */
export async function submitQuizAction(taskId: string, answers: number[]): Promise<ActionResult<QuizResult>> {
  if (!UUID.test(taskId)) return { ok: false, error: "Invalid task id" };
  if (!validAnswers(answers)) return { ok: false, error: "Answer every question first." };
  try {
    const data = await submitQuiz(taskId, answers);
    if (data.passed) refresh();
    return { ok: true, data };
  } catch (e) {
    return { ok: false, error: message(e) };
  }
}

export async function startExamAction(kind: ExamKind, track: Track = "ai"): Promise<ActionResult<Exam>> {
  if (kind !== "placement" && kind !== "level") return { ok: false, error: "Unknown exam" };
  try {
    return { ok: true, data: await startExam(kind, parseTrack(track)) };
  } catch (e) {
    return { ok: false, error: message(e) };
  }
}

export async function submitExamAction(examId: string, answers: number[]): Promise<ActionResult<ExamResult>> {
  if (!UUID.test(examId)) return { ok: false, error: "Invalid exam id" };
  if (!validAnswers(answers)) return { ok: false, error: "Answer every question first." };
  try {
    // No refresh(): it would re-render the exam page as "already taken" and wipe the result screen. Every other page
    // fetches with cache: "no-store", so the new level shows up as soon as the learner navigates.
    return { ok: true, data: await submitExam(examId, answers) };
  } catch (e) {
    return { ok: false, error: message(e) };
  }
}

export async function generateBriefingAction(track: Track = "ai"): Promise<ActionResult<{ queued: boolean }>> {
  try {
    const r = await queueBriefing(parseTrack(track));
    if (!r.queued) refresh(); // "already generated": the page just needs to re-render
    return { ok: true, data: { queued: r.queued } };
  } catch (e) {
    return { ok: false, error: message(e) };
  }
}

/**
 * Submit hands-on work for AI grading. The skill matrix moves only if the (verified) grade passes; on a pass we
 * refresh() so every server-rendered view that shows skills or task state is re-fetched.
 */
export async function submitTaskAction(taskId: string, submission: string, testOutput?: string): Promise<ActionResult<SubmissionResult>> {
  if (!UUID.test(taskId)) return { ok: false, error: "Invalid task id" };
  if (submission.trim().length < 20) return { ok: false, error: "Paste your code and its output first (at least 20 characters)." };
  if (submission.length > 20_000) return { ok: false, error: "That is over the 20,000-character limit." };
  if (testOutput && testOutput.length > 30_000) return { ok: false, error: "The pytest output is over 30,000 characters; paste only the -v run." };
  try {
    const data = await submitTask(taskId, submission, testOutput);
    refresh();
    return { ok: true, data };
  } catch (e) {
    return { ok: false, error: message(e) };
  }
}

/**
 * Notebook auto-save. Deliberately NO refresh(): re-rendering the chapter on every pause in typing would be wasteful
 * and could disturb scroll position. The client already holds the text it just sent.
 */
export async function saveNotesAction(taskId: string, notes: string): Promise<ActionResult<{ updatedAt: string | null }>> {
  if (!UUID.test(taskId)) return { ok: false, error: "Invalid task id" };
  if (notes.length > 50_000) return { ok: false, error: "Notes are limited to 50,000 characters." };
  try {
    const r = await saveNotes(taskId, notes);
    return { ok: true, data: { updatedAt: r.updated_at } };
  } catch (e) {
    return { ok: false, error: message(e) };
  }
}

/** Loads what the global notebook needs for any chapter or lab: its title and the saved notes. */
export async function loadNotebookAction(taskId: string): Promise<ActionResult<{ title: string; notes: string }>> {
  if (!UUID.test(taskId)) return { ok: false, error: "Invalid task id" };
  try {
    const d = await getTask(taskId);
    return { ok: true, data: { title: d.reading?.chapter_title ?? d.hands_on?.title ?? "Notes", notes: d.notes } };
  } catch (e) {
    return { ok: false, error: message(e) };
  }
}

// ---------------------------------------------------------------------------- mastery loop
const DATE = /^\d{4}-\d{2}-\d{2}$/;

/** AI check of an answer written from memory. No refresh(): nothing is scheduled until the learner grades. */
export async function checkReviewAction(cardId: string, answer: string): Promise<ActionResult<RecallCheck>> {
  if (!UUID.test(cardId)) return { ok: false, error: "Invalid card id" };
  if (answer.trim().length < 3) return { ok: false, error: "Write your answer first." };
  try {
    return { ok: true, data: await checkReview(cardId, answer.slice(0, 4000)) };
  } catch (e) {
    return { ok: false, error: message(e) };
  }
}

export async function revealReferenceAction(cardId: string): Promise<ActionResult<string>> {
  if (!UUID.test(cardId)) return { ok: false, error: "Invalid card id" };
  try {
    return { ok: true, data: (await getReviewReference(cardId)).context };
  } catch (e) {
    return { ok: false, error: message(e) };
  }
}

/** No refresh() here: the review session advances client-side; the summary re-renders when the queue is empty. */
export async function gradeReviewAction(cardId: string, grade: number, answer: string, feedback: RecallCheck | null): Promise<ActionResult<GradeResult>> {
  if (!UUID.test(cardId)) return { ok: false, error: "Invalid card id" };
  if (![1, 2, 3, 4].includes(grade)) return { ok: false, error: "Invalid grade" };
  try {
    return { ok: true, data: await gradeReview(cardId, grade, answer.slice(0, 4000), feedback) };
  } catch (e) {
    return { ok: false, error: message(e) };
  }
}

export async function reviewQuizAction(cardId: string): Promise<ActionResult<ReviewQuiz>> {
  if (!UUID.test(cardId)) return { ok: false, error: "Invalid card id" };
  try {
    return { ok: true, data: await getReviewQuiz(cardId) };
  } catch (e) {
    return { ok: false, error: message(e) };
  }
}

/** Marked and scheduled by the server (right = good, wrong = again). */
export async function answerReviewQuizAction(cardId: string, variant: number, answer: ReviewQuizAnswer): Promise<ActionResult<ReviewQuizResult>> {
  const choices = Array.isArray(answer?.choices) ? answer.choices : [];
  if (!UUID.test(cardId) || !Number.isInteger(variant) || choices.length > 5 || !choices.every(Number.isInteger)) return { ok: false, error: "Invalid answer" };
  try {
    return { ok: true, data: await answerReviewQuiz(cardId, variant, { choices, text: String(answer.text ?? "").slice(0, 300) }) };
  } catch (e) {
    return { ok: false, error: message(e) };
  }
}

export async function suspendReviewAction(cardId: string): Promise<ActionResult<null>> {
  if (!UUID.test(cardId)) return { ok: false, error: "Invalid card id" };
  try {
    await suspendReview(cardId, true);
    return { ok: true, data: null };
  } catch (e) {
    return { ok: false, error: message(e) };
  }
}

export async function submitRetroAction(weekStart: string, body: RetroInput): Promise<ActionResult<Retro>> {
  if (!DATE.test(weekStart)) return { ok: false, error: "Invalid week" };
  if (body.reflection.trim().length < 50) return { ok: false, error: "Write at least 50 characters of reflection." };
  if (body.decision.trim().length < 10) return { ok: false, error: "Write the decision for next week (at least 10 characters)." };
  try {
    const data = await putRetro(weekStart, { ...body, public_artifact_url: body.public_artifact_url?.trim() || null });
    refresh();
    return { ok: true, data };
  } catch (e) {
    return { ok: false, error: message(e) };
  }
}

export async function answerMathAction(day: string, idx: number, answer: string): Promise<ActionResult<MathAnswer>> {
  if (!DATE.test(day) || !Number.isInteger(idx) || idx < 0 || idx > 9) return { ok: false, error: "Invalid problem" };
  if (!answer.trim()) return { ok: false, error: "Enter a number." };
  try {
    const data = await answerMath(day, idx, answer.trim().slice(0, 60));
    refresh();  // the drill header and the dashboard tile re-render; each problem card keeps its own client state
    return { ok: true, data };
  } catch (e) {
    return { ok: false, error: message(e) };
  }
}

export async function answerPmDrillAction(day: string, idx: number, answer: string): Promise<ActionResult<MathAnswer>> {
  if (!DATE.test(day) || !Number.isInteger(idx) || idx < 0 || idx > 9) return { ok: false, error: "Invalid problem" };
  if (!answer.trim()) return { ok: false, error: "Enter a number." };
  try {
    const data = await answerPmDrill(day, idx, answer.trim().slice(0, 60));
    refresh();
    return { ok: true, data };
  } catch (e) {
    return { ok: false, error: message(e) };
  }
}

/** Take or drop a learning path. The API refuses to drop the last active one. */
export async function setPathAction(track: string, active: boolean): Promise<ActionResult<LearningPath[]>> {
  const t = parseTrack(track);
  if (t !== track) return { ok: false, error: "Unknown path" };
  try {
    const data = await setPath(t, active);
    refresh();
    return { ok: true, data };
  } catch (e) {
    return { ok: false, error: message(e) };
  }
}

const KATA_ID = /^[a-z0-9]+(-[a-z0-9]+)*$/;

/** A pasted `pytest -v` run for a code kata: the backend counts the PASSED lines by test name. */
export async function submitKataAction(id: string, testOutput: string): Promise<ActionResult<KataSubmitResult>> {
  if (!KATA_ID.test(id) || id.length > 60) return { ok: false, error: "Invalid kata" };
  if (!testOutput.trim()) return { ok: false, error: "Paste the pytest output first." };
  try {
    const data = await submitKata(id, testOutput.slice(0, 30_000));
    refresh();
    return { ok: true, data };
  } catch (e) {
    return { ok: false, error: message(e) };
  }
}

/** Debug mode: the marked line(s) and the fix prompt. The backend has an AI apply only what the prompt says, then runs the tests. */
export async function debugKataAction(id: string, markedLines: number[], prompt: string): Promise<ActionResult<KataDebugResult>> {
  if (!KATA_ID.test(id) || id.length > 60) return { ok: false, error: "Invalid kata" };
  const lines = [...new Set(markedLines)].filter((n) => Number.isInteger(n) && n > 0 && n < 1000);
  if (lines.length < 1 || lines.length > 3) return { ok: false, error: "Mark 1 to 3 lines where you think the bug is." };
  if (prompt.trim().length < 15) return { ok: false, error: "Write the fix prompt: where the bug is, why it is wrong, what to change." };
  try {
    const data = await debugKata(id, lines, prompt.trim().slice(0, 2000));
    refresh();
    return { ok: true, data };
  } catch (e) {
    return { ok: false, error: message(e) };
  }
}

export async function revealKataAction(id: string): Promise<ActionResult<KataDetail>> {
  if (!KATA_ID.test(id) || id.length > 60) return { ok: false, error: "Invalid kata" };
  try {
    const data = await revealKata(id);
    refresh();
    return { ok: true, data };
  } catch (e) {
    return { ok: false, error: message(e) };
  }
}

const AUDIT_TYPES = ["quiz_item", "exam_item", "rubric", "reading", "code_task"];

/** Record a reviewer's verdict on one audit item (R1 = you, R2 = an outside reviewer). */
export async function submitAuditReviewAction(body: AuditReviewInput): Promise<ActionResult<{ recorded: boolean }>> {
  if (!AUDIT_TYPES.includes(body.artifact_type) || !/^[0-9a-f-]{36}(#\d+)?$/i.test(body.artifact_id) || !body.reviewer.trim())
    return { ok: false, error: "Invalid review" };
  try {
    const data = await postAuditReview({ ...body, reviewer: body.reviewer.trim().slice(0, 80) });
    refresh();
    return { ok: true, data };
  } catch (e) {
    return { ok: false, error: message(e) };
  }
}

/** Voice quiz: check one spoken answer (nothing is recorded; passing still goes through submitQuizAction). */
export async function checkQuizAnswerAction(taskId: string, question: number, answer: number): Promise<ActionResult<{ correct: boolean; explanation: string | null }>> {
  if (!UUID.test(taskId)) return { ok: false, error: "Invalid task id" };
  if (![question, answer].every((x) => Number.isInteger(x) && x >= 0 && x < 40)) return { ok: false, error: "Invalid answer" };
  try {
    return { ok: true, data: await checkQuizAnswer(taskId, question, answer) };
  } catch (e) {
    return { ok: false, error: message(e) };
  }
}

/** Listen: make the natural-voice MP3 (first time only; can take a minute). */
export async function prepareAudioAction(taskId: string): Promise<ActionResult<{ ready: boolean; bytes: number }>> {
  if (!UUID.test(taskId)) return { ok: false, error: "Invalid task id" };
  try {
    return { ok: true, data: await prepareAudio(taskId) };
  } catch (e) {
    return { ok: false, error: message(e) };
  }
}
