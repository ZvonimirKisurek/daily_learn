/**
 * A learning PATH (called a track in the code and the API): an independent subject with its own levels, skills, sources,
 * daily lesson and skill graph. The learner chooses which paths they take on /paths (the API's learner_paths table).
 * "management" is a retired track: its data stays in the database but the app no longer shows it.
 */
export type Track = "ai" | "pm";
export const TRACKS: Track[] = ["ai", "pm"];
export const TRACK_LABEL: Record<Track, string> = { ai: "AI & Machine Learning", pm: "Project Management" };
export const TRACK_SHORT: Record<Track, string> = { ai: "AI & ML", pm: "Project Mgmt" };
/** The accent of each path: AI uses the theme's primary colour, Project Management amber. */
export const TRACK_ACCENT: Record<Track, string> = { ai: "var(--primary)", pm: "#fbbf24" };

/** Untrusted URL input -> a valid track (anything else is the default AI track). */
export const parseTrack = (v: string | string[] | undefined | null): Track => ((Array.isArray(v) ? v[0] : v) === "pm" ? "pm" : "ai");

/** Keep the track in the URL (the single source of truth): "/path" -> "/path?track=pm". AI is the bare URL. */
export function withTrack(href: string, track: Track | string | undefined | null): string {
  if (track !== "pm") return href;
  return `${href}${href.includes("?") ? "&" : "?"}track=pm`;
}
