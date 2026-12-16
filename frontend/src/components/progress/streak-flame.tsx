import { cn } from "@/lib/utils";

/** The streak flame: lit (and flickering) once today's minimum is done, grey until then. */
export function StreakFlame({ lit, className }: { lit: boolean; className?: string }) {
  return (
    <svg viewBox="0 0 48 56" aria-hidden className={cn("shrink-0 overflow-visible", lit && "flame-live", className)}>
      <defs>
        <linearGradient id="flame-outer" x1="0" y1="1" x2="0" y2="0">
          <stop offset="0" stopColor="#ff4f8b" />
          <stop offset="0.55" stopColor="#ff6a3d" />
          <stop offset="1" stopColor="#ffb347" />
        </linearGradient>
        <linearGradient id="flame-inner" x1="0" y1="1" x2="0" y2="0">
          <stop offset="0" stopColor="#ffd166" />
          <stop offset="1" stopColor="#fff3c4" />
        </linearGradient>
      </defs>
      <path d="M24 2 C27 14 42 20 42 36 C42 47 34 54 24 54 C14 54 6 47 6 36 C6 27 12 22 15 15 C17 22 20 24 22 24 C21 16 21 9 24 2 Z"
        fill={lit ? "url(#flame-outer)" : "rgb(255 255 255 / 0.12)"} />
      <path d="M24 26 C26 33 33 36 33 43 C33 49 29 52 24 52 C19 52 15 49 15 43 C15 38 19 35 21 31 C22 34 23 35 24 35 Z"
        fill={lit ? "url(#flame-inner)" : "rgb(255 255 255 / 0.1)"} />
    </svg>
  );
}
