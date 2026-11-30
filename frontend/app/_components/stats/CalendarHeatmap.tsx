"use client"

import { useState } from "react"
import type { MouseEvent as ReactMouseEvent, ReactNode } from "react"
import { localDateKey } from "@/app/lib/timezone"

// Theme-aware heatmap scale: blend the accent into the surface at increasing
// strength. CSS color-mix in inline styles re-resolves live on theme change.
export const HEATMAP_LEVELS = [
  "var(--bg-elevated)", // 0: nothing
  "color-mix(in srgb, var(--matrix-green) 22%, var(--bg-surface))", // 1: low
  "color-mix(in srgb, var(--matrix-green) 45%, var(--bg-surface))", // 2: medium-low
  "color-mix(in srgb, var(--matrix-green) 70%, var(--bg-surface))", // 3: medium-high
  "var(--matrix-green)", // 4: high
]

export function heatmapColor(count: number, maxCount: number): string {
  if (count === 0 || maxCount === 0) return HEATMAP_LEVELS[0]
  const ratio = count / maxCount
  if (ratio <= 0.25) return HEATMAP_LEVELS[1]
  if (ratio <= 0.5) return HEATMAP_LEVELS[2]
  if (ratio <= 0.75) return HEATMAP_LEVELS[3]
  return HEATMAP_LEVELS[4]
}

const DAY_LABELS = ["", "Mon", "", "Wed", "", "Fri", ""]
const MONTH_NAMES = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]

type Day = { date: Date; count: number; dateKey: string }

/**
 * A year of days as a GitHub-style grid, one column per week.
 *
 * Days are keyed by *local* date (`YYYY-MM-DD`), matching the server's per-zone buckets.
 * Keying by `toISOString` would shift every cell by a day for part of each day anywhere
 * off UTC.
 */
export function CalendarHeatmap({
  counts,
  maxCount,
  isMobile,
  tipText,
  onDayClick,
  selectedDate,
  summary,
}: {
  counts: Map<string, number>
  maxCount: number
  isMobile: boolean
  tipText: (count: number, dateKey: string) => string
  onDayClick?: (dateKey: string) => void
  selectedDate?: string | null
  summary: ReactNode
}) {
  // Desktop shows ~52 weeks; mobile shows ~13 weeks so the cells stay tappable
  // and fit-to-width instead of side-scrolling.
  const endDate = new Date()
  const startDate = new Date(endDate.getFullYear(), endDate.getMonth(), endDate.getDate())
  startDate.setDate(startDate.getDate() - (isMobile ? 90 : 363))
  startDate.setDate(startDate.getDate() - startDate.getDay()) // align to Sunday

  const weeks: Day[][] = []
  const current = new Date(startDate)
  while (current <= endDate) {
    const week: Day[] = []
    for (let d = 0; d < 7; d++) {
      const dateKey = localDateKey(current)
      week.push({ date: new Date(current), count: counts.get(dateKey) || 0, dateKey })
      current.setDate(current.getDate() + 1)
    }
    weeks.push(week)
  }

  const [tooltip, setTooltip] = useState<{ text: string; x: number; y: number } | null>(null)

  // Show the tooltip for a cell — used by both hover (desktop) and tap (mobile).
  const showTip = (e: ReactMouseEvent<HTMLDivElement>, day: Day) => {
    if (day.date > endDate) return
    const rect = e.currentTarget.getBoundingClientRect()
    const parentRect = e.currentTarget.closest(".relative")?.getBoundingClientRect()
    if (parentRect) {
      setTooltip({
        text: tipText(day.count, day.dateKey),
        x: rect.left - parentRect.left + rect.width / 2,
        y: rect.top - parentRect.top - 28,
      })
    }
  }

  const numWeeks = weeks.length

  return (
    <div>
      <div
        className={`${isMobile ? "" : "overflow-x-auto"} pb-2`}
        onClick={() => setTooltip(null)}
      >
        {/* Month labels — use CSS grid matching the weeks grid */}
        <div
          className="ml-[34px]"
          style={{
            display: "grid",
            gridTemplateColumns: `repeat(${numWeeks}, 1fr)`,
            gap: "2px",
            marginBottom: "2px",
          }}
        >
          {weeks.map((week, wi) => {
            const month = week[0].date.getMonth()
            const prevMonth = wi > 0 ? weeks[wi - 1][0].date.getMonth() : -1
            return (
              <div key={wi} className="text-xs text-text-muted font-mono overflow-hidden whitespace-nowrap">
                {month !== prevMonth ? MONTH_NAMES[month] : ""}
              </div>
            )
          })}
        </div>

        {/* Grid: day labels + cells */}
        <div className="flex gap-0">
          <div
            className="shrink-0 mr-1"
            style={{ display: "grid", gridTemplateRows: "repeat(7, 1fr)", gap: "2px", width: "28px" }}
          >
            {DAY_LABELS.map((label, i) => (
              <div
                key={i}
                className="text-xs text-text-muted font-mono text-right flex items-center justify-end"
              >
                {label}
              </div>
            ))}
          </div>

          <div
            className="relative flex-1"
            style={{ display: "grid", gridTemplateColumns: `repeat(${numWeeks}, 1fr)`, gap: "2px" }}
            onMouseLeave={() => setTooltip(null)}
          >
            {weeks.map((week, wi) => (
              <div key={wi} style={{ display: "grid", gridTemplateRows: "repeat(7, 1fr)", gap: "2px" }}>
                {week.map((day) => {
                  const future = day.date > endDate
                  const selected = selectedDate === day.dateKey
                  return (
                    <div
                      key={day.dateKey}
                      data-date={day.dateKey}
                      style={{
                        aspectRatio: "1",
                        width: "100%",
                        backgroundColor: future ? "transparent" : heatmapColor(day.count, maxCount),
                        borderRadius: "2px",
                        cursor: future ? "default" : "pointer",
                        outline: selected ? "2px solid var(--text-primary)" : undefined,
                        outlineOffset: selected ? "-1px" : undefined,
                      }}
                      onMouseEnter={(e) => showTip(e, day)}
                      onClick={(e) => {
                        e.stopPropagation()
                        showTip(e, day)
                        if (!future) onDayClick?.(day.dateKey)
                      }}
                    />
                  )
                })}
              </div>
            ))}
            {tooltip && (
              <div
                className="absolute pointer-events-none bg-bg-elevated border border-matrix-dim rounded px-2 py-1 text-xs font-mono text-text-primary whitespace-nowrap z-10"
                style={{ left: tooltip.x, top: tooltip.y, transform: "translateX(-50%)" }}
              >
                {tooltip.text}
              </div>
            )}
          </div>
        </div>
      </div>

      {/* Summary + legend — both left-aligned */}
      <div className="flex flex-wrap items-center gap-x-4 gap-y-2 mt-3 text-xs font-mono text-text-muted">
        <span>{summary}</span>
        <div className="flex items-center gap-1">
          <span>Less</span>
          {HEATMAP_LEVELS.map((color, i) => (
            <div
              key={i}
              style={{ width: "12px", height: "12px", backgroundColor: color, borderRadius: "2px" }}
            />
          ))}
          <span>More</span>
        </div>
      </div>
    </div>
  )
}
