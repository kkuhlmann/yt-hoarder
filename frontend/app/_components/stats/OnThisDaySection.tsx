"use client"

import type { OnThisDay } from "@/app/types/HistoryOptions"
import { parseDateKey } from "@/app/lib/timezone"
import { PlaySessionRow } from "./PlaySessionRow"
import { StatsPanel } from "./StatsPanel"

/** What was played on today's date in earlier years. Hidden when there is nothing. */
export function OnThisDaySection({
  onThisDay,
  onPlay,
}: {
  onThisDay: OnThisDay | null
  onPlay: (mediaId: number) => void
}) {
  const years = onThisDay?.years.filter((y) => y.sessions.length > 0) ?? []
  if (years.length === 0) return null

  return (
    <StatsPanel id="on-this-day" title="On This Day">
      <div className="space-y-4">
        {years.map((year) => (
          <div key={year.years_ago}>
            <p className="text-xs font-mono text-matrix">
              {year.years_ago === 1 ? "A year ago" : `${year.years_ago} years ago`} ·{" "}
              {parseDateKey(year.date).toLocaleDateString(undefined, {
                day: "numeric",
                month: "long",
                year: "numeric",
              })}
            </p>
            <ul className="divide-y divide-border">
              {year.sessions.map((play) => (
                <PlaySessionRow key={play.session_uuid} play={play} onPlay={onPlay} />
              ))}
            </ul>
          </div>
        ))}
      </div>
    </StatsPanel>
  )
}
