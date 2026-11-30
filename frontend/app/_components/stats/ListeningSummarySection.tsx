"use client"

import type { HistorySummary } from "@/app/types/HistoryOptions"
import { formatListenTime, formatShare } from "./format"
import { fromUtc } from "./PlaySessionRow"
import { StatsPanel } from "./StatsPanel"
import { StatSummaryCard } from "./StatSummaryCard"

const plural = (n: number, word: string) => `${n.toLocaleString()} ${word}${n === 1 ? "" : "s"}`

export function ListeningSummarySection({ summary }: { summary: HistorySummary | null }) {
  if (!summary) return null
  const { totals } = summary
  const nothingYet = totals.all.plays === 0

  return (
    <StatsPanel id="listening" title="Your Listening">
      {!summary.recording && (
        <p className="mb-3 text-xs font-mono text-status-warning">
          Play history is paused, so new plays aren&apos;t being recorded. Turn &ldquo;Keep play
          history stats&rdquo; back on in your account menu to resume.
        </p>
      )}
      {nothingYet ? (
        <p className="text-sm font-mono text-text-muted">
          Nothing played yet. Plays you start from here on show up in these sections.
        </p>
      ) : (
        <>
          <div className="grid grid-cols-2 lg:grid-cols-4 gap-3">
            <StatSummaryCard
              label="This week"
              value={formatListenTime(totals.week.seconds)}
              sub={plural(totals.week.plays, "play")}
            />
            <StatSummaryCard
              label="This month"
              value={formatListenTime(totals.month.seconds)}
              sub={plural(totals.month.plays, "play")}
            />
            <StatSummaryCard
              label="This year"
              value={formatListenTime(totals.year.seconds)}
              sub={plural(totals.year.plays, "play")}
            />
            <StatSummaryCard
              label="All time"
              value={formatListenTime(totals.all.seconds)}
              sub={plural(totals.all.plays, "play")}
            />
            <StatSummaryCard
              label="Current streak"
              value={plural(summary.current_streak, "day")}
              sub={`longest ${plural(summary.longest_streak, "day")}`}
            />
            <StatSummaryCard
              label="Days with plays"
              value={summary.days_active.toLocaleString()}
            />
            <StatSummaryCard
              label="Finished"
              value={
                summary.completion_rate === null
                  ? "-"
                  : `${Math.round(summary.completion_rate * 100)}%`
              }
              sub="of plays reached the end"
            />
            <StatSummaryCard
              label="Library played"
              value={formatShare(summary.library_played, summary.library_total) || "-"}
              sub={`${summary.library_played.toLocaleString()} of ${summary.library_total.toLocaleString()} items`}
            />
          </div>
          {summary.tracking_since && (
            <p className="mt-3 text-xs font-mono text-text-muted">
              Listening time is recorded from{" "}
              {fromUtc(summary.tracking_since).toLocaleDateString(undefined, {
                day: "numeric",
                month: "long",
                year: "numeric",
              })}
              . Earlier plays carry only the date you last watched them.
            </p>
          )}
        </>
      )}
    </StatsPanel>
  )
}
