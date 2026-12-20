/**
 * Browser voice helpers for hands-free lessons: speak (speechSynthesis) and listen (SpeechRecognition), plus the parser
 * that turns what you said ("B", "bee", "option C", "the second one", "repeat", "yes") into a choice or a command.
 *
 * Support: speaking works in every modern browser. Listening works in Chrome/Edge (desktop + Android) and Safari
 * (Mac + iPhone, uses Siri dictation); NOT in Firefox. Where listening is missing, the quiz still reads aloud and you tap.
 */

// The Web Speech recognition API is not in TypeScript's DOM types yet; this is the part we use.
interface Recognition {
  lang: string; interimResults: boolean; maxAlternatives: number; continuous: boolean;
  onresult: ((e: { results: ArrayLike<ArrayLike<{ transcript: string }>> }) => void) | null;
  onerror: ((e: { error: string }) => void) | null;
  onend: (() => void) | null;
  start(): void; stop(): void; abort(): void;
}
type RecognitionCtor = new () => Recognition;

function recognitionCtor(): RecognitionCtor | null {
  if (typeof window === "undefined") return null;
  const w = window as unknown as { SpeechRecognition?: RecognitionCtor; webkitSpeechRecognition?: RecognitionCtor };
  return w.SpeechRecognition ?? w.webkitSpeechRecognition ?? null;
}

export const canListen = () => recognitionCtor() !== null;
export const canSpeak = () => typeof window !== "undefined" && "speechSynthesis" in window;

let chosenVoice: SpeechSynthesisVoice | null | undefined;
/** The nicest English voice the device has (the "enhanced"/"natural" ones sound far less robotic). */
function voice(): SpeechSynthesisVoice | null {
  if (chosenVoice !== undefined && chosenVoice !== null) return chosenVoice;
  const all = window.speechSynthesis.getVoices().filter((v) => v.lang.toLowerCase().startsWith("en"));
  const score = (v: SpeechSynthesisVoice) =>
    (/natural|neural|premium|enhanced/i.test(v.name) ? 8 : 0) + (/google us english|samantha|ava|aria|jenny|daniel/i.test(v.name) ? 4 : 0) +
    (v.lang === "en-US" || v.lang === "en-GB" ? 2 : 0) + (v.localService ? 1 : 0);
  chosenVoice = all.sort((a, b) => score(b) - score(a))[0] ?? null;
  return chosenVoice;
}

/** Chrome cuts utterances off after ~15 s, so long text is spoken sentence by sentence. */
export function sentences(text: string): string[] {
  return text.split(/(?<=[.!?])\s+(?=[A-Z0-9"'(])/).map((s) => s.trim()).filter(Boolean);
}

/** A cancellable speech run: `cancel()` stops it and makes the promise resolve with false. */
export interface Run { done: Promise<boolean>; cancel(): void }

export function speak(text: string, rate = 1): Run {
  const synth = window.speechSynthesis;
  let cancelled = false;
  const parts = sentences(text);
  const done = new Promise<boolean>((resolve) => {
    let i = 0;
    const next = () => {
      if (cancelled) return resolve(false);
      if (i >= parts.length) return resolve(true);
      const u = new SpeechSynthesisUtterance(parts[i++]);
      const v = voice();
      if (v) u.voice = v;
      u.lang = v?.lang ?? "en-US";
      u.rate = rate;
      u.onend = next;
      u.onerror = (e) => (e.error === "interrupted" || e.error === "canceled" ? resolve(false) : next());
      synth.speak(u);
    };
    next();
  });
  return { done, cancel: () => { cancelled = true; synth.cancel(); } };
}

/** iPhone/Safari only lets a page speak after a tap: call this inside the tap handler once. */
export function unlockSpeech() {
  if (!canSpeak()) return;
  const u = new SpeechSynthesisUtterance(" ");
  u.volume = 0;
  window.speechSynthesis.speak(u);
}

/** Listen once. Resolves with every alternative transcript heard ([] on silence/timeout), or null when cancelled. */
export function listen(timeoutMs = 9000): { heard: Promise<string[] | null>; cancel(): void } {
  const Ctor = recognitionCtor();
  if (!Ctor) return { heard: Promise.resolve([]), cancel: () => {} };
  const rec = new Ctor();
  rec.lang = "en-US";
  rec.interimResults = false;
  rec.maxAlternatives = 4;
  rec.continuous = false;
  let cancelled = false;
  let out: string[] = [];
  const heard = new Promise<string[] | null>((resolve) => {
    const timer = setTimeout(() => rec.stop(), timeoutMs);
    rec.onresult = (e) => {
      const r = e.results[0];
      out = Array.from({ length: r.length }, (_, i) => r[i].transcript);
    };
    rec.onerror = (e) => { if (e.error === "not-allowed" || e.error === "service-not-allowed") out = ["__denied__"]; };
    rec.onend = () => { clearTimeout(timer); resolve(cancelled ? null : out); };
    try { rec.start(); } catch { clearTimeout(timer); resolve([]); }
  });
  return { heard, cancel: () => { cancelled = true; rec.abort(); } };
}

export type Heard =
  | { kind: "choice"; index: number }
  | { kind: "repeat" | "skip" | "stop" | "yes" | "no" | "denied" | "nothing" };

const LETTER: Record<string, number> = {
  a: 0, ay: 0, eh: 0, hey: 0, "a.": 0,
  b: 1, be: 1, bee: 1, bea: 1, "b.": 1,
  c: 2, see: 2, sea: 2, si: 2, cee: 2, "c.": 2,
  d: 3, dee: 3, de: 3, "d.": 3,
  e: 4, ee: 4,
};
const ORDINAL: Record<string, number> = {
  first: 0, one: 0, "1": 0, second: 1, two: 1, to: 1, too: 1, "2": 1, third: 2, three: 2, "3": 2, fourth: 3, four: 3, for: 3, "4": 3, fifth: 4, five: 4, "5": 4,
};
const STOP_WORDS = new Set(["the", "a", "an", "of", "to", "and", "is", "it", "in", "on", "for", "that", "this", "with", "be", "are", "as", "by", "or", "its"]);

const words = (s: string) => s.toLowerCase().replace(/[^a-z0-9.\s]/g, " ").split(/\s+/).filter(Boolean);

/** What did the learner say? Letters first, then "the second one", then the option's own words, then commands. */
export function parseHeard(alternatives: string[], options: string[] = []): Heard {
  if (alternatives[0] === "__denied__") return { kind: "denied" };
  const n = options.length || 4;
  for (const alt of alternatives) {
    const w = words(alt);
    if (!w.length) continue;
    // "option b", "answer c", "letter d", "I think it's b"
    for (let i = 0; i < w.length - 1; i++)
      if (["option", "answer", "letter", "choice", "s", "its", "is", "say", "pick", "choose"].includes(w[i]) && w[i + 1] in LETTER && LETTER[w[i + 1]] < n) return { kind: "choice", index: LETTER[w[i + 1]] };
    if (w.length <= 3) {                                     // a short reply: "B", "bee", "B please", "it's C"
      const hit = [...w].reverse().find((x) => x in LETTER && LETTER[x] < n && (x.length > 1 || w.length <= 2));
      if (hit) return { kind: "choice", index: LETTER[hit] };
    }
    if (w.length <= 4) {
      const ord = w.find((x) => x in ORDINAL && ORDINAL[x] < n && (x.length > 3 || w.includes("one") || w.length === 1 || /^\d$/.test(x)));
      if (ord) return { kind: "choice", index: ORDINAL[ord] };
    }
  }
  const text = alternatives[0]?.toLowerCase() ?? "";
  if (/\b(repeat|again|say that|pardon|what was)\b/.test(text)) return { kind: "repeat" };
  if (/\b(skip|next|pass|don't know|dont know|no idea)\b/.test(text)) return { kind: "skip" };
  if (/\b(stop|quit|cancel|exit|enough|end)\b/.test(text)) return { kind: "stop" };
  if (/\b(yes|yeah|yep|yup|sure|okay|ok|let's|go ahead|start|ready|of course)\b/.test(text)) return { kind: "yes" };
  if (/\b(no|nope|not now|later|nah)\b/.test(text)) return { kind: "no" };
  // the learner read the option out instead of its letter
  const said = new Set(words(text).filter((x) => !STOP_WORDS.has(x)));
  if (said.size && options.length) {
    const scores = options.map((o) => {
      const ow = words(o).filter((x) => !STOP_WORDS.has(x));
      return ow.length ? ow.filter((x) => said.has(x)).length / ow.length : 0;
    });
    const best = Math.max(...scores);
    if (best >= 0.5 && scores.filter((s) => s === best).length === 1) return { kind: "choice", index: scores.indexOf(best) };
  }
  return { kind: "nothing" };
}
