"use client";

import { useState, useTransition } from "react";
import { Loader2 } from "lucide-react";
import { setPathAction } from "@/app/actions";
import { Button } from "@/components/ui/button";
import type { Track } from "@/lib/tracks";

/** Take or drop one path. Dropping keeps all progress: lessons stop being made and its review cards wait. */
export function PathToggle({ track, active }: { track: Track; active: boolean }) {
  const [on, setOn] = useState(active);
  const [error, setError] = useState<string | null>(null);
  const [pending, start] = useTransition();

  function toggle() {
    setError(null);
    start(async () => {
      const r = await setPathAction(track, !on);
      if (!r.ok) return setError(r.error);
      setOn(r.data.find((p) => p.track === track)?.active ?? !on);
    });
  }

  return (
    <div className="flex flex-col items-end gap-1.5">
      <Button size="sm" variant={on ? "outline" : "default"} onClick={toggle} disabled={pending} aria-pressed={on}>
        {pending && <Loader2 className="size-4 animate-spin" />}
        {on ? "Taking this path · pause" : "Take this path"}
      </Button>
      {error && <p className="text-xs text-red-300" role="alert">{error}</p>}
    </div>
  );
}
