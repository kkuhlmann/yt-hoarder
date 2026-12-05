"use client"

const RADIUS = 9
const CIRCUMFERENCE = 2 * Math.PI * RADIUS

/**
 * A job's progress as an arc. An inline <svg> with no size class, so the action strip
 * sizes it to match the sibling icons (16px table / 14px grid).
 */
export function ProgressRing({ percent }: { percent: number }) {
  const pct = Math.min(100, Math.max(0, Math.floor(percent)))
  return (
    <svg viewBox="0 0 24 24" fill="none" aria-hidden="true" className="text-status-info">
      <circle cx="12" cy="12" r={RADIUS} strokeWidth="3" className="stroke-current opacity-20" />
      <circle
        cx="12"
        cy="12"
        r={RADIUS}
        strokeWidth="3"
        strokeLinecap="round"
        strokeDasharray={CIRCUMFERENCE}
        strokeDashoffset={CIRCUMFERENCE * (1 - pct / 100)}
        transform="rotate(-90 12 12)"
        className="stroke-current transition-[stroke-dashoffset] duration-300"
      />
    </svg>
  )
}
