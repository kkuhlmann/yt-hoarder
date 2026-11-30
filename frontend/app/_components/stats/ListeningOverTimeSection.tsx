"use client"

import {
  Bar,
  BarChart,
  CartesianGrid,
  Legend,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts"

import type { ListeningOverTime } from "@/app/types/HistoryOptions"
import type { Granularity } from "@/app/types/StatsOptions"
import { formatPeriodLabel, toHours } from "./format"
import { StatsPanel } from "./StatsPanel"
import type { ChartColors, ChartTooltipStyle } from "./useChartTheme"

const WINDOW_LABEL: Record<Granularity, string> = {
  day: "last 90 days",
  week: "last 52 weeks",
  month: "by month",
}

export function ListeningOverTimeSection({
  overTime,
  granularity,
  colors,
  tooltipStyle,
  isMobile,
}: {
  overTime: ListeningOverTime | null
  granularity: Granularity
  colors: ChartColors
  tooltipStyle: ChartTooltipStyle
  isMobile: boolean
}) {
  if (!overTime || !overTime.periods.some((p) => p.plays > 0)) return null

  const data = overTime.periods.map((p) => ({
    period: p.period,
    audio: toHours(p.audio_seconds),
    video: toHours(p.video_seconds),
    plays: p.plays,
  }))

  return (
    <StatsPanel id="listening-time" title="Listening Over Time">
      <p className="text-sm text-text-secondary font-mono mb-2">
        Hours played, {WINDOW_LABEL[granularity]}
      </p>
      <ResponsiveContainer width="100%" height={isMobile ? 220 : 300}>
        <BarChart data={data}>
          <CartesianGrid strokeDasharray="3 3" stroke={colors.elevated} />
          <XAxis
            dataKey="period"
            tickFormatter={(v) => formatPeriodLabel(v, granularity)}
            tick={{ fill: colors.textMuted, fontSize: 11 }}
            interval="preserveStartEnd"
            angle={granularity === "day" ? -45 : 0}
            textAnchor={granularity === "day" ? "end" : "middle"}
            height={granularity === "day" ? 60 : 30}
          />
          <YAxis tick={{ fill: colors.textMuted, fontSize: 11 }} unit="h" />
          <Tooltip
            labelFormatter={(v) => formatPeriodLabel(v, granularity)}
            formatter={(value) => `${value} h`}
            {...tooltipStyle}
          />
          <Legend wrapperStyle={{ fontSize: "12px", fontFamily: "monospace" }} />
          <Bar
            dataKey="audio"
            stackId="a"
            fill={colors.matrix}
            fillOpacity={0.35}
            stroke={colors.matrix}
            strokeOpacity={0.8}
            name="Audio"
          />
          <Bar
            dataKey="video"
            stackId="a"
            fill={colors.blue}
            fillOpacity={0.35}
            stroke={colors.blue}
            strokeOpacity={0.8}
            name="Video"
            radius={[4, 4, 0, 0]}
          />
        </BarChart>
      </ResponsiveContainer>
    </StatsPanel>
  )
}
