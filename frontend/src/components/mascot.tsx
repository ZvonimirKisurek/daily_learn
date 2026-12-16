import { cn } from "@/lib/utils";

export type MascotMood = "happy" | "cheer" | "nudge" | "sleepy";

/**
 * Bitsy, the app's own mascot: a round mint creature with a light-bulb antenna (an idea, switched on).
 * Pure inline SVG, so it costs no image request and scales crisply. A Server Component: the motion is CSS only
 * (float, blink, antenna glow, wave), and globals.css switches it off for people who prefer reduced motion.
 *
 * Pass `decorative` where the words next to it already say everything (the logo, feedback panels).
 *
 * Moods: happy (default), cheer (goal met or milestone: arms up, eyes closed with joy), nudge (waves you in: something
 * small is waiting), sleepy (rest day or nothing due).
 */
export function Mascot({ mood = "happy", size = 96, className, still = false, decorative = false }: { mood?: MascotMood; size?: number; className?: string; still?: boolean; decorative?: boolean }) {
  const cheer = mood === "cheer";
  const sleepy = mood === "sleepy";
  return (
    <svg viewBox="0 0 120 120" width={size} height={size} {...(decorative ? { "aria-hidden": true } : { role: "img", "aria-label": `Bitsy, your study buddy (${mood === "cheer" ? "cheering" : mood === "sleepy" ? "resting" : mood === "nudge" ? "waving" : "smiling"})` })}
      className={cn("shrink-0 overflow-visible", !still && "mascot-float", className)}>
      <defs>
        <linearGradient id="bitsy-body" x1="0" y1="0" x2="0.4" y2="1">
          <stop offset="0" stopColor="#8ff7c3" />
          <stop offset="0.55" stopColor="#3ddc84" />
          <stop offset="1" stopColor="#17a88f" />
        </linearGradient>
        <radialGradient id="bitsy-belly" cx="0.5" cy="0.35" r="0.7">
          <stop offset="0" stopColor="#ffffff" stopOpacity="0.55" />
          <stop offset="1" stopColor="#ffffff" stopOpacity="0" />
        </radialGradient>
      </defs>

      {/* shadow */}
      <ellipse cx="60" cy="112" rx="26" ry="4" fill="#000" opacity="0.28" />

      {/* antenna with a glowing bulb */}
      <path d="M60 32 Q58 22 62 14" stroke="#17a88f" strokeWidth="3.5" strokeLinecap="round" fill="none" />
      <circle cx="62" cy="11" r="6" fill="#ffd166" className={sleepy ? undefined : "mascot-bulb"} opacity={sleepy ? 0.45 : 1} />
      <circle cx="60.5" cy="9.5" r="1.8" fill="#fff" opacity="0.8" />

      {/* arms: raised when cheering, the right one waves on a nudge */}
      {cheer ? (
        <>
          <path d="M24 66 Q12 50 16 38" stroke="#2cc07c" strokeWidth="9" strokeLinecap="round" fill="none" />
          <path d="M96 66 Q108 50 104 38" stroke="#2cc07c" strokeWidth="9" strokeLinecap="round" fill="none" />
        </>
      ) : (
        <>
          <ellipse cx="22" cy="76" rx="7" ry="11" fill="#2cc07c" transform="rotate(20 22 76)" />
          <g className={mood === "nudge" ? "mascot-wave" : undefined}>
            <ellipse cx="98" cy={mood === "nudge" ? 62 : 76} rx="7" ry="11" fill="#2cc07c" transform={mood === "nudge" ? "rotate(-35 98 62)" : "rotate(-20 98 76)"} />
          </g>
        </>
      )}

      {/* feet */}
      <ellipse cx="46" cy="106" rx="10" ry="6" fill="#13907a" />
      <ellipse cx="74" cy="106" rx="10" ry="6" fill="#13907a" />

      {/* body */}
      <path d="M60 30 C88 30 100 50 100 72 C100 94 84 106 60 106 C36 106 20 94 20 72 C20 50 32 30 60 30 Z" fill="url(#bitsy-body)" />
      <ellipse cx="60" cy="62" rx="30" ry="24" fill="url(#bitsy-belly)" />

      {/* cheeks */}
      <ellipse cx="36" cy="80" rx="7" ry="4.5" fill="#ff7aa8" opacity="0.55" />
      <ellipse cx="84" cy="80" rx="7" ry="4.5" fill="#ff7aa8" opacity="0.55" />

      {/* eyes */}
      {cheer ? (
        <g stroke="#1b1533" strokeWidth="4" strokeLinecap="round" fill="none">
          <path d="M38 66 Q46 56 54 66" />
          <path d="M66 66 Q74 56 82 66" />
        </g>
      ) : sleepy ? (
        <g stroke="#1b1533" strokeWidth="3.5" strokeLinecap="round" fill="none">
          <path d="M38 64 Q46 70 54 64" />
          <path d="M66 64 Q74 70 82 64" />
        </g>
      ) : (
        <g className="mascot-eyes">
          <ellipse cx="46" cy="62" rx="10" ry="11.5" fill="#fff" />
          <ellipse cx="74" cy="62" rx="10" ry="11.5" fill="#fff" />
          <circle cx={mood === "nudge" ? 49 : 47} cy="64" r="6" fill="#1b1533" />
          <circle cx={mood === "nudge" ? 77 : 75} cy="64" r="6" fill="#1b1533" />
          <circle cx={mood === "nudge" ? 51 : 49} cy="61.5" r="2.2" fill="#fff" />
          <circle cx={mood === "nudge" ? 79 : 77} cy="61.5" r="2.2" fill="#fff" />
        </g>
      )}

      {/* mouth */}
      {cheer ? (
        <path d="M49 80 Q60 96 71 80 Z" fill="#1b1533" stroke="#1b1533" strokeWidth="2" strokeLinejoin="round" />
      ) : sleepy ? (
        <ellipse cx="60" cy="84" rx="3.5" ry="3" fill="#1b1533" />
      ) : (
        <path d="M51 81 Q60 90 69 81" stroke="#1b1533" strokeWidth="3.5" strokeLinecap="round" fill="none" />
      )}
      {cheer && <path d="M54 85 Q60 90 66 85 Q60 93 54 85 Z" fill="#ff7aa8" />}

      {/* extras: sparkles when cheering, z's when sleepy */}
      {cheer && (
        <g fill="#ffd166">
          <path className="twinkle" style={{ ["--d" as string]: "0s" }} d="M10 22 l2.5 6 6 2.5 -6 2.5 -2.5 6 -2.5 -6 -6 -2.5 6 -2.5 z" />
          <path className="twinkle" style={{ ["--d" as string]: ".7s" }} d="M108 18 l2 5 5 2 -5 2 -2 5 -2 -5 -5 -2 5 -2 z" />
          <path className="twinkle" style={{ ["--d" as string]: "1.3s" }} d="M112 92 l1.5 4 4 1.5 -4 1.5 -1.5 4 -1.5 -4 -4 -1.5 4 -1.5 z" />
        </g>
      )}
      {sleepy && (
        <g fill="#c9c5ea" fontFamily="var(--font-display)" fontWeight="800">
          <text x="88" y="34" fontSize="14">z</text>
          <text x="100" y="22" fontSize="10" opacity="0.7">z</text>
        </g>
      )}
    </svg>
  );
}
