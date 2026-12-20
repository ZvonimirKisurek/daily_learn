"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { useRouter } from "next/navigation";
import { Download, Headphones, Loader2, Mic, MicOff, Pause, Play, RotateCcw, Square, Volume2 } from "lucide-react";
import { checkQuizAnswerAction, prepareAudioAction, submitQuizAction } from "@/app/actions";
import { Button } from "@/components/ui/button";
import type { AudioScript, PublicQuestion } from "@/lib/types";
import { cn } from "@/lib/utils";
import { canListen, canSpeak, listen, parseHeard, speak, unlockSpeech, type Run } from "@/lib/voice";

const LETTERS = ["A", "B", "C", "D", "E"];
const SPEEDS = [0.8, 1, 1.15, 1.3, 1.5, 1.75, 2];

type Phase = "idle" | "preparing" | "playing" | "paused" | "ask-quiz" | "quiz" | "done";

/**
 * Hands-free lesson: Listen to the chapter (a natural-voice MP3 made on the server, or the browser's own voice), then,
 * without touching the screen, the quiz: each question and its A/B/C/D options are read out, you SAY your answer, and you
 * hear right or wrong straight away (a wrong answer can be tried again or skipped, like on the page). When every question
 * has an answer it is handed in exactly like the page's quiz, so passing unlocks the exercise and earns the same XP.
 */
export function ListenPanel({ taskId, title, script, quiz, quizDone, autoStart = false }:
  { taskId: string; title: string; script: AudioScript; quiz: PublicQuestion[] | null; quizDone: boolean; autoStart?: boolean }) {
  const router = useRouter();
  const audio = useRef<HTMLAudioElement | null>(null);
  const run = useRef<Run | null>(null);
  const stopListening = useRef<(() => void) | null>(null);
  const alive = useRef(0);  // bumps on Stop: every async step checks it is still the current session
  const paraIndex = useRef(0);
  const [phase, setPhase] = useState<Phase>("idle");
  const [rate, setRate] = useState(1);
  const [serverReady, setServerReady] = useState(script.ready);
  const [useServer, setUseServer] = useState(script.server_audio);
  const [status, setStatus] = useState<string>("");
  const [listening, setListening] = useState(false);
  const [progress, setProgress] = useState(0);
  const [q, setQ] = useState(0);
  const [verdict, setVerdict] = useState<{ q: number; i: number; ok: boolean } | null>(null);
  const [answers, setAnswers] = useState<(number | null)[]>(() => (quiz ?? []).map(() => null));
  const answersRef = useRef(answers);
  answersRef.current = answers;
  const rateRef = useRef(rate);
  rateRef.current = rate;
  const paragraphs = useRef(script.text.split("\n\n"));
  const storeKey = `listen-pos:${taskId}`;
  const micOk = canListen();
  const hasQuiz = !!quiz?.length && !quizDone;

  const stopAll = useCallback(() => {
    alive.current++;
    run.current?.cancel();
    stopListening.current?.();
    audio.current?.pause();
    setListening(false);
  }, []);
  useEffect(() => stopAll, [stopAll]);

  // ---------------------------------------------------------------------------------------------- speaking + listening
  const say = useCallback(async (text: string, session: number) => {
    if (session !== alive.current || !canSpeak()) return session === alive.current;
    run.current = speak(text, Math.min(rateRef.current, 1.3));
    const ok = await run.current.done;
    return ok && session === alive.current;
  }, []);

  const hear = useCallback(async (session: number, options: string[] = []) => {
    if (session !== alive.current) return null;
    const l = listen();
    stopListening.current = l.cancel;
    setListening(true);
    const got = await l.heard;
    setListening(false);
    if (got === null || session !== alive.current) return null;
    return parseHeard(got, options);
  }, []);

  // ---------------------------------------------------------------------------------------------- the quiz by voice
  const finishQuiz = useCallback(async (session: number) => {
    const final = answersRef.current;
    if (final.some((a) => a === null)) return;
    setStatus("Handing in your answers…");
    const res = await submitQuizAction(taskId, final as number[]);
    if (session !== alive.current) return;
    if (!res.ok) { setStatus(res.error); await say(`I could not hand in the quiz. ${res.error}`, session); setPhase("done"); return; }
    const r = res.data;
    if (r.passed) {
      setStatus(`Passed ${r.correct}/${r.total}. The hands-on exercise is unlocked.`);
      await say(`You passed, ${r.correct} out of ${r.total}. Well done. The hands-on exercise is now unlocked.`, session);
      setPhase("done");
      router.refresh();
      return;
    }
    setStatus(`${r.correct}/${r.total}: you need ${r.pass_mark}.`);
    await say(`You got ${r.correct} out of ${r.total}. You need ${r.pass_mark} to pass. Listen to the chapter again and then retry. Say yes to listen again.`, session);
    const h = await hear(session);
    if (h?.kind === "yes") { setAnswers((quiz ?? []).map(() => null)); paraIndex.current = 0; if (audio.current) audio.current.currentTime = 0; startChapter(); }
    else setPhase("done");
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [taskId, quiz, say, hear, router]);

  const askQuestion = useCallback(async (i: number, session: number): Promise<void> => {
    if (!quiz) return;
    setPhase("quiz");
    setQ(i);
    const question = quiz[i];
    const read = `Question ${i + 1} of ${quiz.length}. ${question.question} ` +
      question.options.map((o, k) => `${LETTERS[k]}: ${o.replace(/[.\s]+$/, "")}.`).join(" ") + (micOk ? " Your answer?" : "");
    let tries = 0, wrongOnce = false;
    let speakIt = true;
    while (session === alive.current) {
      if (speakIt && !(await say(read, session))) return;
      speakIt = false;
      if (!micOk) { setStatus("Tap your answer below."); return; }
      setStatus("Listening… say A, B, C or D (or: repeat, skip, stop)");
      const h = await hear(session, question.options);
      if (!h) return;
      if (h.kind === "denied") { setStatus("Microphone blocked: allow it in the browser, or tap your answer."); await say("I can't hear you. The microphone is blocked. Tap your answer instead.", session); return; }
      if (h.kind === "stop") { setStatus("Stopped. Tap an answer or press Resume quiz."); await say("Okay, stopping here.", session); return; }
      if (h.kind === "repeat") { speakIt = true; continue; }
      if (h.kind === "skip") {
        if (!wrongOnce) { await say("Give it a guess first. Say A, B, C or D.", session); continue; }
        await say("Okay, moving on. That one counts as wrong.", session);
        return next(i, session);
      }
      if (h.kind !== "choice") {
        if (++tries >= 3) { speakIt = true; tries = 0; continue; }
        await say("Sorry, I didn't catch that. Say A, B, C or D. Or say repeat.", session);
        continue;
      }
      if (await check(i, h.index, session)) return next(i, session);
      wrongOnce = true;
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [quiz, micOk, say, hear]);

  /** Record an answer, say right or wrong. True = move on to the next question. */
  const check = useCallback(async (i: number, index: number, session: number) => {
    setAnswers((a) => a.map((x, k) => (k === i ? index : x)));
    answersRef.current = answersRef.current.map((x, k) => (k === i ? index : x));
    setStatus(`You said ${LETTERS[index]}. Checking…`);
    const res = await checkQuizAnswerAction(taskId, i, index);
    if (session !== alive.current) return false;
    if (!res.ok) { await say(`I could not check that answer. ${res.error}`, session); return true; }
    setVerdict({ q: i, i: index, ok: res.data.correct });
    if (res.data.correct) { setStatus(`${LETTERS[index]} is right.`); await say(`${LETTERS[index]}. Correct! ${res.data.explanation ?? ""}`, session); return true; }
    setStatus(`${LETTERS[index]} is not right. Try again or say skip.`);
    await say(`${LETTERS[index]} is not right. Try another answer, or say skip.`, session);
    return false;
  }, [taskId, say]);

  const next = useCallback(async (i: number, session: number): Promise<void> => {
    if (!quiz) return;
    if (i + 1 < quiz.length) return askQuestion(i + 1, session);
    return finishQuiz(session);
  }, [quiz, askQuestion, finishQuiz]);

  /** Tapped answer (no microphone, or the learner prefers it). */
  async function tap(index: number) {
    stopAll();
    const session = alive.current;
    if (await check(q, index, session)) next(q, session);
    else if (micOk) askQuestion(q, session);
  }

  const startQuiz = useCallback((from = 0) => {
    stopAll();
    const session = alive.current;
    const first = Math.max(0, answersRef.current.findIndex((a, i) => i >= from && a === null));
    askQuestion(answersRef.current.every((a) => a !== null) ? from : first, session);
  }, [stopAll, askQuestion]);

  const offerQuiz = useCallback(async () => {
    const session = alive.current;
    if (!hasQuiz) { setPhase("done"); return; }
    setPhase("ask-quiz");
    if (!micOk) { await say("Ready for the quiz? Press Start quiz.", session); setStatus("Press Start quiz when you are ready."); return; }
    for (let i = 0; i < 2 && session === alive.current; i++) {
      if (!(await say(i ? "Say yes to start the quiz, or no." : `Do you want to take the quiz now? ${quiz!.length} questions. Say yes or no.`, session))) return;
      setStatus("Listening… say yes or no");
      const h = await hear(session);
      if (!h) return;
      if (h.kind === "yes" || h.kind === "choice") return askQuestion(0, session);
      if (h.kind === "no" || h.kind === "stop") { await say("Okay. The quiz waits for you on the page.", session); setStatus("Quiz later: press Start quiz or scroll down."); return; }
      if (h.kind === "denied") break;
    }
    setStatus("Press Start quiz when you are ready.");
  }, [hasQuiz, micOk, quiz, say, hear, askQuestion]);

  // ---------------------------------------------------------------------------------------------- the chapter
  const readWithBrowser = useCallback(async (session: number) => {
    setPhase("playing");
    const ps = paragraphs.current;
    while (paraIndex.current < ps.length) {
      setProgress(paraIndex.current / ps.length);
      run.current = speak(ps[paraIndex.current], rateRef.current);
      if (!(await run.current.done) || session !== alive.current) return;
      paraIndex.current++;
    }
    setProgress(1);
    paraIndex.current = 0;
    offerQuiz();
  }, [offerQuiz]);

  async function startChapter() {
    unlockSpeech();  // inside the tap: lets the quiz speak later on iPhone
    stopAll();
    const session = alive.current;
    if (useServer && !serverReady) {
      setPhase("preparing");
      setStatus("Preparing the natural voice (first time only, up to a minute)…");
      const res = await prepareAudioAction(taskId);
      if (session !== alive.current) return;
      if (!res.ok) { setUseServer(false); setStatus("The natural voice is not available right now, so your device's voice reads it."); return readWithBrowser(session); }
      setServerReady(true);
    }
    if (useServer && audio.current) {
      setStatus("");
      const el = audio.current;
      if (!el.src) {
        el.src = `/audio/${taskId}`;
        const saved = Number(localStorage.getItem(storeKey) ?? 0);
        if (saved > 5) el.currentTime = saved - 3;
      }
      el.playbackRate = rate;
      try { await el.play(); setPhase("playing"); } catch { setStatus("Press play again to start the audio."); setPhase("paused"); }
      return;
    }
    setStatus("");
    readWithBrowser(session);
  }

  function pause() {
    if (useServer && audio.current) { audio.current.pause(); setPhase("paused"); return; }
    stopAll();
    setPhase("paused");
  }

  function stop() {
    stopAll();
    setPhase("idle");
    setStatus("");
  }

  useEffect(() => { if (audio.current) audio.current.playbackRate = rate; }, [rate]);

  // lock-screen / headphone controls and title
  useEffect(() => {
    if (!("mediaSession" in navigator)) return;
    navigator.mediaSession.metadata = new MediaMetadata({ title, artist: "Daily lesson", album: "MLE Sprint" });
  }, [title]);

  useEffect(() => {
    if (autoStart) document.getElementById("listen")?.scrollIntoView({ behavior: "smooth", block: "center" });
  }, [autoStart]);

  const active = phase !== "idle";
  const inQuiz = phase === "quiz" || phase === "ask-quiz";
  return (
    <div id="listen" className="glass mt-6 scroll-mt-24 rounded-2xl p-5">
      <div className="flex flex-wrap items-center gap-3">
        <span className="grid size-10 place-items-center rounded-xl bg-info/15 text-info"><Headphones className="size-5" /></span>
        <div className="min-w-0 flex-1">
          <p className="font-semibold leading-tight">Listen instead of reading</p>
          <p className="text-xs text-muted-foreground">
            {useServer ? "Natural voice" : "Your device's voice"} · about {Math.max(1, Math.round(script.chars / 850))} min
            {hasQuiz && (micOk ? " · then the quiz by voice: just say A, B, C or D" : " · then the quiz read aloud (tap to answer; voice answers need Chrome or Safari)")}
          </p>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          {phase === "playing" ? (
            <Button onClick={pause}><Pause /> Pause</Button>
          ) : phase === "preparing" ? (
            <Button disabled><Loader2 className="animate-spin" /> Preparing</Button>
          ) : (
            <Button onClick={startChapter}><Play /> {phase === "paused" ? "Resume" : phase === "idle" ? "Listen" : "Listen again"}</Button>
          )}
          {hasQuiz && (phase === "idle" || phase === "paused" || inQuiz || phase === "done") && (
            <Button variant="outline" onClick={() => { unlockSpeech(); startQuiz(q); }}>{micOk ? <Mic /> : <Volume2 />} {phase === "quiz" ? "Resume quiz" : "Start quiz"}</Button>
          )}
          {active && <Button variant="ghost" size="sm" onClick={stop} aria-label="Stop"><Square /></Button>}
        </div>
      </div>

      {/* always mounted (hidden until used) so the first tap on Listen can start it: phones only play audio from a tap */}
      <div className={cn("mt-4 space-y-3", !active && "hidden")}>
          {(
            <div className={cn("flex flex-wrap items-center gap-3", inQuiz && "hidden")}>
              {useServer ? (
                <audio ref={audio} controls preload="none" className="h-10 min-w-0 flex-1"
                  onPlay={() => setPhase("playing")} onPause={() => setPhase((p) => (p === "playing" ? "paused" : p))}
                  onTimeUpdate={(e) => { const t = e.currentTarget.currentTime; if (Math.round(t) % 5 === 0) localStorage.setItem(storeKey, String(t)); }}
                  onEnded={() => { localStorage.removeItem(storeKey); offerQuiz(); }} />
              ) : (
                <div className="h-2 min-w-0 flex-1 overflow-hidden rounded-full bg-white/10"><div className="h-full bg-info transition-[width]" style={{ width: `${progress * 100}%` }} /></div>
              )}
              <label className="flex items-center gap-1.5 text-xs text-muted-foreground">
                Speed
                <select value={rate} onChange={(e) => setRate(Number(e.target.value))} className="rounded-md border border-white/15 bg-transparent px-1.5 py-1 text-foreground">
                  {SPEEDS.map((s) => <option key={s} value={s} className="bg-background">{s}×</option>)}
                </select>
              </label>
              {!useServer && (
                <Button variant="ghost" size="sm" onClick={() => { paraIndex.current = 0; startChapter(); }}><RotateCcw /> From the start</Button>
              )}
              {useServer && serverReady && (
                <a href={`/audio/${taskId}?download`} className="inline-flex items-center gap-1 text-xs text-muted-foreground hover:text-foreground"><Download className="size-3.5" /> MP3</a>
              )}
            </div>
          )}

          {phase === "quiz" && quiz && (
            <div className="rounded-xl border border-white/10 p-4">
              <p className="mb-1 text-xs text-muted-foreground">Question {q + 1} of {quiz.length}</p>
              <p className="mb-3 font-medium">{quiz[q].question}</p>
              <div className="grid gap-2">
                {quiz[q].options.map((o, i) => (
                  <button key={o} type="button" onClick={() => tap(i)}
                    className={cn("flex items-start gap-3 rounded-xl border px-3.5 py-2.5 text-left text-sm transition-colors",
                      verdict?.q === q && verdict.i === i ? (verdict.ok ? "border-primary/60 bg-primary/10" : "border-destructive/60 bg-destructive/10")
                        : answers[q] === i ? "border-info/60 bg-info/10" : "border-white/10 hover:border-white/25 hover:bg-white/[0.04]")}>
                    <span className="grid size-5 shrink-0 place-items-center rounded-md border border-white/20 font-mono text-[11px]">{LETTERS[i]}</span>
                    <span>{o}</span>
                  </button>
                ))}
              </div>
            </div>
          )}

          {status && (
            <p className="flex items-center gap-2 text-sm text-muted-foreground" role="status" aria-live="polite">
              {listening ? <Mic className="size-4 animate-pulse text-primary" /> : inQuiz && !micOk ? <MicOff className="size-4" /> : null}
              {status}
            </p>
          )}
          {inQuiz && <p className="text-xs text-muted-foreground">Keep the screen on during the quiz: the phone stops listening when it locks. The chapter audio itself keeps playing with the screen locked.</p>}
      </div>
    </div>
  );
}
