"use client"

import type { HistorySummary, ListeningRhythm } from "@/app/types/HistoryOptions"
import { heatmapColor } from "./CalendarHeatmap"
import { formatListenTime } from "./format"
import { fromUtc } from "./PlaySessionRow"
import { NoListeningTime } from "./NoListeningTime"
import { StatsPanel } from "./StatsPanel"

const WEEKDAYS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]
const WEEKDAY_NAMES = ["Mondays", "Tuesdays", "Wednesdays", "Thursdays", "Fridays", "Saturdays", "Sundays"]
const HOURS = Array.from({ length: 24 }, (_, h) => h)

const hourLabel = (hour: number) => `${String(hour).padStart(2, "0")}:00`

/** When listening happens: local weekday by the hour a session started in. */
export function ListeningRhythmSection({
  rhythm,
  summary,
}: {
  rhythm: ListeningRhythm | null
  summary: HistorySummary | null
}) {
  if (!rhythm) return null
  // Kept on the page when empty: the section nav links here, and a link to nothing
  // looks broken.
  if (rhythm.cells.length === 0) {
    return (
      <StatsPanel id="rhythm" title="Listening Rhythm">
        <NoListeningTime />
      </StatsPanel>
    )
  }

  const grid = new Map(rhythm.cells.map((c) => [`${c.weekday}:${c.hour}`, c]))
  const peak = rhythm.cells.reduce((best, c) => (c.seconds > best.seconds ? c : best))
  const longest = summary?.longest_session

  return (
    <StatsPanel id="rhythm" title="Listening Rhythm">
      <p className="text-sm font-mono text-text-secondary mb-3">
        You listen most on {WEEKDAY_NAMES[peak.weekday]} around {hourLabel(peak.hour)}.
      </p>
      <div className="overflow-x-auto pb-1">
        <div
          className="min-w-[480px]"
          style={{ display: "grid", gridTemplateColumns: "2.5rem repeat(24, 1fr)", gap: "2px" }}
        >
          <div />
          {HOURS.map((hour) => (
            <div key={hour} className="text-[10px] font-mono text-text-muted text-center">
              {hour % 6 === 0 ? hour : ""}
            </div>
          ))}
          {WEEKDAYS.map((label, weekday) => [
            <div
              key={`label-${weekday}`}
              className="text-xs font-mono text-text-muted flex items-center"
            >
              {label}
            </div>,
            ...HOURS.map((hour) => {
              const cell = grid.get(`${weekday}:${hour}`)
              const seconds = cell?.seconds ?? 0
              return (
                <div
                  key={`${weekday}-${hour}`}
                  title={`${label} ${hourLabel(hour)}: ${formatListenTime(seconds)}${
                    cell ? ` over ${cell.plays} play${cell.plays === 1 ? "" : "s"}` : ""
                  }`}
                  style={{
                    aspectRatio: "1",
                    borderRadius: "2px",
                    backgroundColor: heatmapColor(seconds, rhythm.max_seconds),
                  }}
                />
              )
            }),
          ])}
        </div>
      </div>
      <div className="mt-3 flex flex-wrap gap-x-6 gap-y-1 text-xs font-mono text-text-muted">
        {summary?.avg_session_seconds != null && (
          <span>Average session: {formatListenTime(summary.avg_session_seconds)}</span>
        )}
        {longest && (
          <span>
            Longest: {formatListenTime(longest.listened_seconds)} of {longest.title ?? "Untitled"} on{" "}
            {fromUtc(longest.started_at).toLocaleDateString()}
          </span>
        )}
      </div>
    </StatsPanel>
  )
}
