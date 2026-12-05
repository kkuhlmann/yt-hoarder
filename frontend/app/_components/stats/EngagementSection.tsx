"use client"

import type { EngagementStats } from "@/app/types/StatsOptions"
import type { TopListening } from "@/app/types/HistoryOptions"
import type { ChartColors } from "./useChartTheme"
import { formatListenTime } from "./format"
import { NoListeningTime } from "./NoListeningTime"
import { StatsPanel } from "./StatsPanel"
import { RankedBarList } from "./RankedBarList"

const plays = (n: number) => `${n.toLocaleString()} play${n === 1 ? "" : "s"}`

interface EngagementSectionProps {
  engagement: EngagementStats | null
  channelTime: TopListening["channels"] | null
  colors: ChartColors
}

export function EngagementSection({ engagement, channelTime, colors }: EngagementSectionProps) {
  const items = engagement?.most_replayed ?? []
  const channels = engagement?.top_channels ?? []
  if (items.length === 0 && channels.length === 0 && !channelTime?.length) return null

  return (
    <StatsPanel
      id="engagement"
      title="Most Played"
      description="From your play history. Plays include those from before history was kept; time counts only plays recorded since."
    >
      <div className="grid grid-cols-1 lg:grid-cols-2 gap-6">
        {items.length > 0 && (
          <div className="min-w-0 lg:col-span-2">
            <p className="text-sm text-text-secondary font-mono mb-2">Items, by plays</p>
            <RankedBarList
              items={items.slice(0, 10).map((m) => ({ label: m.title, value: m.plays }))}
              color={colors.matrix}
              formatValue={plays}
            />
          </div>
        )}

        {channels.length > 0 && (
          <div className="min-w-0">
            <p className="text-sm text-text-secondary font-mono mb-2">Channels, by plays</p>
            <RankedBarList
              items={channels.map((c) => ({ label: c.channel, value: c.total_plays }))}
              color={colors.blue}
              formatValue={plays}
            />
          </div>
        )}

        {channelTime && (
          <div className="min-w-0">
            <p className="text-sm text-text-secondary font-mono mb-2">Channels, by time</p>
            {channelTime.length > 0 ? (
              <RankedBarList
                items={channelTime.map((c) => ({ label: c.channel, value: c.seconds }))}
                color={colors.purple}
                formatValue={formatListenTime}
              />
            ) : (
              <NoListeningTime />
            )}
          </div>
        )}
      </div>
    </StatsPanel>
  )
}
