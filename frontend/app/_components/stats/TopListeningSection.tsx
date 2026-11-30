"use client"

import type { TopItem, TopListening } from "@/app/types/HistoryOptions"
import { formatListenTime } from "./format"
import { NoListeningTime } from "./NoListeningTime"
import { RankedBarList, type RankedBarItem } from "./RankedBarList"
import { StatsPanel } from "./StatsPanel"
import type { ChartColors } from "./useChartTheme"

const DESCRIPTION = "From your play history: each play is counted once, with the time you actually spent listening."

const plays = (n: number) => `${n.toLocaleString()} play${n === 1 ? "" : "s"}`

function List({ title, items, color, format }: {
  title: string
  items: RankedBarItem[]
  color: string
  format: (v: number) => string
}) {
  if (items.length === 0) return null
  return (
    <div className="min-w-0">
      <p className="text-sm text-text-secondary font-mono mb-3">{title}</p>
      <RankedBarList items={items} color={color} formatValue={format} />
    </div>
  )
}

export function TopListeningSection({
  top,
  colors,
  onPlay,
}: {
  top: TopListening | null
  colors: ChartColors
  onPlay: (mediaId: number) => void
}) {
  if (!top) return null
  // Kept on the page when empty, as the section nav links here.
  if (top.items.length === 0 && top.rewatched.length === 0) {
    return (
      <StatsPanel id="top-listening" title="Most Played" description={DESCRIPTION}>
        <NoListeningTime />
      </StatsPanel>
    )
  }

  const item = (entry: TopItem, value: number, sub: string): RankedBarItem => ({
    label: entry.title ?? "Untitled",
    value,
    sub,
    onClick:
      entry.available && entry.media_details_id !== null
        ? () => onPlay(entry.media_details_id as number)
        : undefined,
  })

  return (
    <StatsPanel id="top-listening" title="Most Played" description={DESCRIPTION}>
      <div className="grid grid-cols-1 lg:grid-cols-2 gap-6">
        <List
          title="Most listened to, by time"
          color={colors.matrix}
          format={formatListenTime}
          items={top.items.map((e) =>
            item(e, e.seconds, [e.channel, plays(e.plays)].filter(Boolean).join(" · "))
          )}
        />
        <List
          title="Most replayed, by plays (2+)"
          color={colors.purple}
          format={(v) => `${v}×`}
          items={top.rewatched.map((e) =>
            item(e, e.plays, [e.channel, formatListenTime(e.seconds)].filter(Boolean).join(" · "))
          )}
        />
        <List
          title="Channels, by time"
          color={colors.blue}
          format={formatListenTime}
          items={top.channels.map((c) => ({ label: c.channel, value: c.seconds, sub: plays(c.plays) }))}
        />
        <List
          title="Tags, by time"
          color={colors.orange}
          format={formatListenTime}
          items={top.tags.map((t) => ({ label: t.name, value: t.seconds, sub: plays(t.plays) }))}
        />
      </div>
    </StatsPanel>
  )
}
