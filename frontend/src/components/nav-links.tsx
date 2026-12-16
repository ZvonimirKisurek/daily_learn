"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";
import { BrainCircuit, Calculator, CalendarCheck2, Code2, Gauge, Route, Sigma } from "lucide-react";
import { cn } from "@/lib/utils";

// `mobile: false` = top bar only. On phones, Math, PM drill and Retro are reached from the dashboard's mastery tiles, so the
// bottom bar stays at four thumb-sized tabs. The calendar lives on the Command Center (next to the streak).
const LINKS = [
  { href: "/", label: "Command Center", short: "Today", icon: Gauge, mobile: true },
  { href: "/path", label: "Learning Path", short: "Path", icon: Route, mobile: true },
  { href: "/review", label: "Review", short: "Review", icon: BrainCircuit, mobile: true },
  { href: "/katas", label: "Code katas", short: "Katas", icon: Code2, mobile: true },
  { href: "/math", label: "Math", short: "Math", icon: Sigma, mobile: false },
  { href: "/pm-drill", label: "PM drill", short: "PM drill", icon: Calculator, mobile: false },
  { href: "/retro", label: "Retro", short: "Retro", icon: CalendarCheck2, mobile: false },
];

function isActive(href: string, pathname: string): boolean {
  // A past day (/day/2026-10-28) is opened from the Command Center's calendar, so that tab stays lit there.
  if (href === "/") return pathname === "/" || pathname.startsWith("/day/");
  if (href === "/path") return pathname === "/path" || pathname.startsWith("/path/") || pathname.startsWith("/paths") || pathname.startsWith("/exam");
  return pathname.startsWith(href);
}

// Client Components only because they need usePathname() for the active state; everything else in the layout stays on the server.

/** Desktop and tablet: the links in the top bar. Hidden on phones, which get the bottom tab bar instead. */
export function NavLinks() {
  const pathname = usePathname();
  return (
    <nav className="-mx-1 hidden min-w-0 items-center gap-1 overflow-x-auto px-1 text-sm [scrollbar-width:none] md:flex">
      {LINKS.map((l) => {
        const active = isActive(l.href, pathname);
        return (
          <Link
            key={l.href}
            href={l.href}
            aria-current={active ? "page" : undefined}
            className={cn("shrink-0 whitespace-nowrap rounded-full px-3.5 py-1.5 font-semibold transition-colors",
              active ? "bg-white text-[#0b0a18] shadow-[0_2px_0_0_rgb(255_255_255/0.25)]" : "text-muted-foreground hover:bg-white/[0.06] hover:text-foreground")}
          >
            {/* tablets get the short names, so every section fits in the bar without scrolling */}
            <span className="lg:hidden">{l.short}</span><span className="hidden lg:inline">{l.label}</span>
          </Link>
        );
      })}
    </nav>
  );
}

/** Phones: a fixed bottom tab bar, like a native app, so every section is one thumb-tap away. */
export function MobileTabBar() {
  const pathname = usePathname();
  return (
    <nav
      aria-label="Sections"
      className="fixed inset-x-0 bottom-0 z-40 border-t border-white/[0.08] bg-[#0b0a18]/90 pb-[env(safe-area-inset-bottom)] backdrop-blur-xl md:hidden"
    >
      <ul className="mx-auto grid max-w-md grid-cols-4 px-2">
        {LINKS.filter((l) => l.mobile).map((l) => {
          const active = isActive(l.href, pathname);
          const Icon = l.icon;
          return (
            <li key={l.href}>
              <Link
                href={l.href}
                aria-current={active ? "page" : undefined}
                className={cn("flex h-16 flex-col items-center justify-center gap-1 text-[10.5px] font-bold transition-colors",
                  active ? "text-primary" : "text-muted-foreground hover:text-foreground")}
              >
                {/* active tab: a soft pill behind the icon, which pops in */}
                <span className={cn("grid h-8 w-14 place-items-center rounded-full transition-colors", active && "pop bg-primary/15")}>
                  <Icon className="size-[22px]" strokeWidth={active ? 2.4 : 2} aria-hidden />
                </span>
                {l.short}
              </Link>
            </li>
          );
        })}
      </ul>
    </nav>
  );
}
