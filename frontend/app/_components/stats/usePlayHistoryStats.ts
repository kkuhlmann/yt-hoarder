"use client"

import { useCallback, useState } from "react"
import axios from "axios"

import { useFetchEffect } from "@/app/_hooks/useFetchEffect"
import { apiUrl } from "@/app/lib/api"
import { historyApi } from "@/app/lib/historyApi"
import { localTimeZone } from "@/app/lib/timezone"
import type {
  HistorySummary,
  ListeningOverTime,
  ListeningRhythm,
  OnThisDay,
  PlayCalendar,
  TopListening,
} from "@/app/types/HistoryOptions"
import type { Granularity, StatsFilter } from "@/app/types/StatsOptions"

export type PlayHistoryStats = {
  summary: HistorySummary | null
  overTime: ListeningOverTime | null
  calendar: PlayCalendar | null
  rhythm: ListeningRhythm | null
  top: TopListening | null
  onThisDay: OnThisDay | null
}

const EMPTY: PlayHistoryStats = {
  summary: null,
  overTime: null,
  calendar: null,
  rhythm: null,
  top: null,
  onThisDay: null,
}

/** The query every history request carries: the caller's zone and the Stats bar's filter. */
export function historyParams(filter: StatsFilter): Record<string, string | number> {
  const params: Record<string, string | number> = { tz: localTimeZone() }
  if (filter?.type === "channel") params.channel = filter.channel
  else if (filter?.type === "playlist") params.playlist_id = filter.playlist_id
  return params
}

/**
 * The listening sections' data. Fetched apart from `useStats`: its Promise.all blanks
 * the whole page if one request fails, and none of this takes the admin view, since
 * history is always the caller's own.
 */
export function usePlayHistoryStats(filter: StatsFilter, granularity: Granularity) {
  const [stats, setStats] = useState<PlayHistoryStats>(EMPTY)
  const [failed, setFailed] = useState(false)

  const load = useCallback(
    async (signal: AbortSignal) => {
      const params = historyParams(filter)
      const get = <T,>(path: string, extra: Record<string, string> = {}) =>
        axios.get<T>(apiUrl(path), { params: { ...params, ...extra }, signal }).then((r) => r.data)
      try {
        const [summary, overTime, calendar, rhythm, top, onThisDay] = await Promise.all([
          get<HistorySummary>(historyApi.summary),
          get<ListeningOverTime>(historyApi.overTime, { granularity }),
          get<PlayCalendar>(historyApi.calendar),
          get<ListeningRhythm>(historyApi.rhythm),
          get<TopListening>(historyApi.top),
          get<OnThisDay>(historyApi.onThisDay),
        ])
        setStats({ summary, overTime, calendar, rhythm, top, onThisDay })
        setFailed(false)
      } catch (error) {
        if (axios.isCancel(error)) return
        setFailed(true)
      }
    },
    [filter, granularity]
  )

  const { isLoading, refetch } = useFetchEffect(load, [load], { initialLoading: true })
  return { ...stats, isLoading, failed, refetch }
}
