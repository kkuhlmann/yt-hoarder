"use client"

import { useCallback, useMemo, useState } from "react"
import axios from "axios"
import toast from "react-hot-toast"
import { DayPicker } from "@daypicker/react"
import {
  CalendarIcon,
  ChevronLeftIcon,
  ChevronRightIcon,
  MagnifyingGlassIcon,
  TrashIcon,
} from "@heroicons/react/24/outline"

import { Button } from "@/components/ui/button"
import { Input } from "@/components/ui/input"
import { Popover, PopoverContent, PopoverTrigger } from "@/components/ui/popover"
import { ConfirmDialog } from "@/app/_components/ConfirmDialog"
import { matrixDayPickerClassNames } from "@/app/_components/dayPickerTheme"
import { useDebouncedValue } from "@/app/_hooks/useDebouncedValue"
import { useFetchEffect } from "@/app/_hooks/useFetchEffect"
import { apiUrl } from "@/app/lib/api"
import { historyApi } from "@/app/lib/historyApi"
import { playHistory } from "@/app/lib/playHistory"
import { localDateKey, parseDateKey } from "@/app/lib/timezone"
import type {
  HistoryDay,
  HistorySearchResult,
  PlayCalendar,
  PlaySessionRecord,
} from "@/app/types/HistoryOptions"
import type { StatsFilter } from "@/app/types/StatsOptions"
import { CalendarHeatmap } from "./CalendarHeatmap"
import { formatListenTime } from "./format"
import { fromUtc, PlaySessionRow } from "./PlaySessionRow"
import { StatsPanel } from "./StatsPanel"
import { historyParams } from "./usePlayHistoryStats"

const SEARCH_MIN_LENGTH = 3
const SEARCH_PAGE_SIZE = 50

function shiftDay(dateKey: string, days: number): string {
  const date = parseDateKey(dateKey)
  date.setDate(date.getDate() + days)
  return localDateKey(date)
}

function longDate(dateKey: string): string {
  return parseDateKey(dateKey).toLocaleDateString(undefined, {
    weekday: "long",
    day: "numeric",
    month: "long",
    year: "numeric",
  })
}

/** Search hits grouped under the local day they started on, newest day first. */
function groupByDay(sessions: PlaySessionRecord[]): [string, PlaySessionRecord[]][] {
  const groups = new Map<string, PlaySessionRecord[]>()
  for (const play of sessions) {
    const key = localDateKey(fromUtc(play.started_at))
    const group = groups.get(key)
    if (group) group.push(play)
    else groups.set(key, [play])
  }
  return [...groups.entries()]
}

export function HistorySection({
  calendar,
  filter,
  isMobile,
  onPlay,
  onCleared,
}: {
  calendar: PlayCalendar | null
  filter: StatsFilter
  isMobile: boolean
  onPlay: (mediaId: number) => void
  onCleared: () => void
}) {
  const today = localDateKey(new Date())
  const [selectedDate, setSelectedDate] = useState(today)
  const [pickerOpen, setPickerOpen] = useState(false)
  const [query, setQuery] = useState("")
  const debouncedQuery = useDebouncedValue(query.trim(), 300)
  const searching = debouncedQuery.length >= SEARCH_MIN_LENGTH
  const [day, setDay] = useState<HistoryDay | null>(null)
  const [results, setResults] = useState<HistorySearchResult | null>(null)
  const [searchPage, setSearchPage] = useState(1)
  const [confirmClear, setConfirmClear] = useState(false)

  const loadDay = useCallback(
    async (signal: AbortSignal) => {
      try {
        const response = await axios.get<HistoryDay>(apiUrl(historyApi.day), {
          params: { ...historyParams(filter), date: selectedDate },
          signal,
        })
        setDay(response.data)
      } catch (error) {
        if (!axios.isCancel(error)) setDay(null)
      }
    },
    [filter, selectedDate]
  )
  const { isLoading: dayLoading, refetch: refetchDay } = useFetchEffect(loadDay, [loadDay], {
    enabled: !searching,
  })

  const loadSearch = useCallback(
    async (signal: AbortSignal) => {
      try {
        const response = await axios.get<HistorySearchResult>(apiUrl(historyApi.search), {
          params: {
            ...historyParams(filter),
            q: debouncedQuery,
            page: searchPage,
            page_size: SEARCH_PAGE_SIZE,
          },
          signal,
        })
        const page = response.data
        setResults((previous) =>
          searchPage === 1 || !previous
            ? page
            : { ...page, sessions: [...previous.sessions, ...page.sessions] }
        )
      } catch (error) {
        if (!axios.isCancel(error)) setResults(null)
      }
    },
    [filter, debouncedQuery, searchPage]
  )
  const { isLoading: searchLoading } = useFetchEffect(loadSearch, [loadSearch], {
    enabled: searching,
  })

  const counts = useMemo(
    () => new Map((calendar?.data ?? []).map((d) => [d.date, d.count])),
    [calendar]
  )
  const searchGroups = useMemo(() => groupByDay(results?.sessions ?? []), [results])

  const pickDay = (dateKey: string) => {
    setSelectedDate(dateKey)
    setQuery("")
    setSearchPage(1)
  }

  const clearHistory = async () => {
    try {
      await axios.delete(apiUrl(historyApi.clear))
      playHistory.reset()
      await playHistory.clearPending()
      toast.success("Play history cleared")
      setConfirmClear(false)
      onCleared()
      refetchDay()
    } catch {
      toast.error("Couldn't clear play history")
    }
  }

  const loading = searching ? searchLoading : dayLoading

  return (
    <StatsPanel id="history" title="History">
      {calendar && (
        <CalendarHeatmap
          counts={counts}
          maxCount={calendar.max_count}
          isMobile={isMobile}
          selectedDate={searching ? null : selectedDate}
          onDayClick={pickDay}
          tipText={(count, date) => `${count} play${count !== 1 ? "s" : ""} on ${date}`}
          summary={`${calendar.total_days_active} day${
            calendar.total_days_active === 1 ? "" : "s"
          } with plays · click a day to see what you played`}
        />
      )}

      <div className="mt-4 flex flex-col sm:flex-row sm:items-center gap-2">
        <div className="flex items-center gap-1">
          <Button
            variant="outline"
            size="icon"
            className="h-9 w-9"
            onClick={() => pickDay(shiftDay(selectedDate, -1))}
            aria-label="Previous day"
          >
            <ChevronLeftIcon className="h-4 w-4" />
          </Button>
          <Popover open={pickerOpen} onOpenChange={setPickerOpen}>
            <PopoverTrigger asChild>
              <Button variant="outline" className="h-9 font-mono justify-start">
                <CalendarIcon className="mr-2 h-4 w-4" />
                {longDate(selectedDate)}
              </Button>
            </PopoverTrigger>
            <PopoverContent className="w-auto p-0" align="start">
              <DayPicker
                mode="single"
                selected={parseDateKey(selectedDate)}
                defaultMonth={parseDateKey(selectedDate)}
                onSelect={(date) => {
                  if (!date) return
                  pickDay(localDateKey(date))
                  setPickerOpen(false)
                }}
                disabled={{ after: new Date() }}
                captionLayout="dropdown"
                classNames={matrixDayPickerClassNames()}
              />
            </PopoverContent>
          </Popover>
          <Button
            variant="outline"
            size="icon"
            className="h-9 w-9"
            onClick={() => pickDay(shiftDay(selectedDate, 1))}
            disabled={selectedDate >= today}
            aria-label="Next day"
          >
            <ChevronRightIcon className="h-4 w-4" />
          </Button>
        </div>
        <div className="relative flex-1">
          <MagnifyingGlassIcon className="absolute left-2.5 top-1/2 -translate-y-1/2 h-4 w-4 text-text-muted" />
          <Input
            value={query}
            onChange={(e) => {
              setQuery(e.target.value)
              setSearchPage(1)
            }}
            placeholder="Search everything you've played (title or channel)"
            className="pl-8 h-9 font-mono text-sm"
          />
        </div>
      </div>

      <div className="mt-3">
        {searching ? (
          <>
            <p className="text-xs font-mono text-text-muted mb-2">
              {results ? `${results.total.toLocaleString()} plays match "${debouncedQuery}"` : " "}
            </p>
            {searchGroups.map(([dateKey, plays]) => (
              <div key={dateKey} className="mb-3">
                <button
                  type="button"
                  className="text-xs font-mono text-matrix hover:underline"
                  onClick={() => pickDay(dateKey)}
                >
                  {longDate(dateKey)}
                </button>
                <ul className="divide-y divide-border">
                  {plays.map((play) => (
                    <PlaySessionRow key={play.session_uuid} play={play} onPlay={onPlay} />
                  ))}
                </ul>
              </div>
            ))}
            {results && results.sessions.length < results.total && (
              <Button
                variant="outline"
                size="sm"
                className="font-mono"
                onClick={() => setSearchPage((page) => page + 1)}
              >
                Show more
              </Button>
            )}
          </>
        ) : day && day.sessions.length > 0 ? (
          <>
            <p className="text-xs font-mono text-text-muted mb-1">
              {day.sessions.length} play{day.sessions.length !== 1 ? "s" : ""}
              {day.listened_seconds > 0 && ` · ${formatListenTime(day.listened_seconds)} listened`}
            </p>
            <ul className="divide-y divide-border">
              {day.sessions.map((play) => (
                <PlaySessionRow key={play.session_uuid} play={play} onPlay={onPlay} />
              ))}
            </ul>
          </>
        ) : (
          !loading && (
            <p className="text-sm font-mono text-text-muted py-4">
              Nothing played on {longDate(selectedDate)}.
            </p>
          )
        )}
      </div>

      <div className="mt-4 pt-3 border-t border-border flex justify-end">
        <Button
          variant="ghost"
          size="sm"
          className="font-mono text-text-muted hover:text-status-error"
          onClick={() => setConfirmClear(true)}
        >
          <TrashIcon className="h-4 w-4 mr-1.5" />
          Clear play history
        </Button>
      </div>
      <ConfirmDialog
        open={confirmClear}
        onOpenChange={setConfirmClear}
        title="Clear play history?"
        description="This deletes every play recorded for your account, and the listening stats built on them. Resume positions are kept. It can't be undone."
        confirmLabel="Clear history"
        loadingLabel="Clearing…"
        onConfirm={clearHistory}
      />
    </StatsPanel>
  )
}
