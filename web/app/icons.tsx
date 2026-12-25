import type { ReactNode } from "react";

const shapes = {
  brand: <><rect x="3" y="3" width="16" height="16" rx="4"/><path d="m10 8 6 4-6 4V8Z"/><path d="M7 19v2h12a2 2 0 0 0 2-2V7h-2"/></>,
  workspace: <><rect x="3" y="4" width="18" height="16" rx="3"/><path d="M3 9h18M9 9v11"/></>,
  history: <><path d="M3 12a9 9 0 1 1 2.7 6.4M3 12V6m0 6h6m3-5v5l3 2"/></>,
  shield: <><path d="M12 22s7-3 7-9V6l-7-3-7 3v7c0 6 7 9 7 9Z"/><path d="m9 12 2 2 4-4"/></>,
  video: <><rect x="3" y="5" width="18" height="14" rx="3"/><path d="m10 9 5 3-5 3V9Z"/></>,
  image: <><rect x="3" y="4" width="18" height="16" rx="3"/><circle cx="9" cy="9" r="1.5"/><path d="m3 16 4-4 4 4 3-3 7 6"/></>,
  upload: <><path d="M12 16V4m-4 4 4-4 4 4M4 16v3a1 1 0 0 0 1 1h14a1 1 0 0 0 1-1v-3"/></>,
  sparkle: <><path d="M12 3c0 5-3.5 9-8 9 4.5 0 8 4 8 9 0-5 3.5-9 8-9-4.5 0-8-4-8-9Z"/><path d="M20 3v4m-2-2h4"/></>,
  credit: <><path d="m12 3 8 5v8l-8 5-8-5V8l8-5Z"/><path d="m4 8 8 5 8-5m-8 5v8"/></>,
  info: <><circle cx="12" cy="12" r="9"/><path d="M12 11v5m0-8v.01"/></>,
  check: <path d="m5 12 4 4 10-10"/>, close: <path d="m6 6 12 12M6 18 18 6"/>,
  download: <><path d="M12 4v11m-4-4 4 4 4-4M4 16v3a1 1 0 0 0 1 1h14a1 1 0 0 0 1-1v-3"/></>,
  copy: <><rect x="8" y="8" width="12" height="12" rx="2"/><path d="M16 8V6a2 2 0 0 0-2-2H6a2 2 0 0 0-2 2v8a2 2 0 0 0 2 2h2"/></>,
  panel: <><rect x="3" y="4" width="18" height="16" rx="3"/><path d="M9 4v16m5-11-3 3 3 3"/></>,
  sliders: <><path d="M4 7h10m4 0h2M4 17h2m4 0h10"/><circle cx="16" cy="7" r="2"/><circle cx="8" cy="17" r="2"/></>,
  chevron: <path d="m9 7 5 5-5 5"/>, play: <path d="m8 5 11 7-11 7V5Z"/>,
  compare: <><path d="M8 7h12m-3-3 3 3-3 3M16 17H4m3 3-3-3 3-3"/></>,
  warning: <><path d="M12 3 2.5 20h19L12 3Z"/><path d="M12 9v4m0 3v.01"/></>,
  trash: <><path d="M4 7h16"/><path d="M10 11v6m4-6v6"/><path d="M6 7l1 12a2 2 0 0 0 2 2h6a2 2 0 0 0 2-2l1-12"/><path d="M9 7V4h6v3"/></>,
  redo: <><path d="M20 12a8 8 0 1 1-2.34-5.66"/><path d="M20 4v5h-5"/></>,
  arrow: <path d="M5 12h14m-5-5 5 5-5 5"/>,
} satisfies Record<string, ReactNode>;

export function Icon({ name, size = 20 }: { name: keyof typeof shapes; size?: number }) {
  return <svg width={size} height={size} viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.7" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">{shapes[name]}</svg>;
}
