"use client"

import type { DownloadActivityHeatmap } from "@/app/types/StatsOptions"
import { CalendarHeatmap } from "./CalendarHeatmap"
import { StatsPanel } from "./StatsPanel"

export function ActivityHeatmapSection({
  heatmap,
  isMobile,
}: {
  heatmap: DownloadActivityHeatmap | null
  isMobile: boolean
}) {
  if (!heatmap || heatmap.data.length === 0) return null

  const counts = new Map(heatmap.data.map((d) => [d.date, d.count]))
  const total = heatmap.data.reduce((sum, d) => sum + d.count, 0)

  return (
    <StatsPanel id="activity" title="Download Activity">
      <CalendarHeatmap
        counts={counts}
        maxCount={heatmap.max_count}
        isMobile={isMobile}
        tipText={(count, date) => `${count} download${count !== 1 ? "s" : ""} on ${date}`}
        summary={`${heatmap.total_days_active} days active · ${total.toLocaleString()} total downloads`}
      />
    </StatsPanel>
  )
}
