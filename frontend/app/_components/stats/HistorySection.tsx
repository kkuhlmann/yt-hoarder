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
import { CalendarHeatmap, heatmapRange } from "./CalendarHeatmap"
import { formatListenTime } from "./format"
import { fromUtc, PlaySessionRow } from "./PlaySessionRow"
import { StatsPanel } from "./StatsPanel"
import { historyParams } from "./usePlayHistoryStats"

const SEARCH_MIN_LENGTH = 3
const SEARCH_PAGE_SIZE = 50
// One window's width, so paging keeps each column on the same weekday.
const DESKTOP_STEP_DAYS = 364
const MOBILE_STEP_DAYS = 91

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

/** "Nov 2025 – Nov 2026": the months a heatmap window spans. */
function rangeLabel(startKey: string, endKey: string): string {
  const month = (key: string) =>
    parseDateKey(key).toLocaleDateString(undefined, { month: "short", year: "numeric" })
  return `${month(startKey)} – ${month(endKey)}`
}

function plural(count: number, word: string): string {
  return `${count.toLocaleString()} ${word}${count === 1 ? "" : "s"}`
}

export function HistorySection({
  filter,
  isMobile,
  onPlay,
  onCleared,
}: {
  filter: StatsFilter
  isMobile: boolean
  onPlay: (mediaId: number) => void
  onCleared: () => void
}) {
  const today = localDateKey(new Date())
  const [selectedDate, setSelectedDate] = useState(today)
  const [windowEnd, setWindowEnd] = useState(today)
  const [pickerOpen, setPickerOpen] = useState(false)
  const [query, setQuery] = useState("")
  const debouncedQuery = useDebouncedValue(query.trim(), 300)
  const searching = debouncedQuery.length >= SEARCH_MIN_LENGTH
  // While searching, a picked day lists only that day's matches instead of every hit.
  const [searchDayPicked, setSearchDayPicked] = useState(false)
  const dayQuery = searching && searchDayPicked ? debouncedQuery : null
  const [day, setDay] = useState<{ query: string | null; data: HistoryDay } | null>(null)
  const [calendar, setCalendar] = useState<{ key: string; data: PlayCalendar } | null>(null)
  const [results, setResults] = useState<HistorySearchResult | null>(null)
  const [searchPage, setSearchPage] = useState(1)
  const [confirmClear, setConfirmClear] = useState(false)

  const range = heatmapRange(windowEnd, isMobile)
  const span = isMobile ? MOBILE_STEP_DAYS : DESKTOP_STEP_DAYS
  const calendarQuery = searching ? debouncedQuery : null
  const calendarKey = [JSON.stringify(filter), range.startKey, range.endKey, calendarQuery].join("|")

  const loadCalendar = useCallback(
    async (signal: AbortSignal) => {
      try {
        const response = await axios.get<PlayCalendar>(apiUrl(historyApi.calendar), {
          params: {
            ...historyParams(filter),
            start: range.startKey,
            end: range.endKey,
            ...(calendarQuery ? { q: calendarQuery } : {}),
          },
          signal,
        })
        setCalendar({ key: calendarKey, data: response.data })
      } catch {
        // Keep the last heatmap up, dimmed as stale, rather than blanking the panel.
      }
    },
    [filter, range.startKey, range.endKey, calendarQuery, calendarKey]
  )
  const { refetch: refetchCalendar } = useFetchEffect(loadCalendar, [loadCalendar])

  const loadDay = useCallback(
    async (signal: AbortSignal) => {
      try {
        const response = await axios.get<HistoryDay>(apiUrl(historyApi.day), {
          params: {
            ...historyParams(filter),
            date: selectedDate,
            ...(dayQuery ? { q: dayQuery } : {}),
          },
          signal,
        })
        setDay({ query: dayQuery, data: response.data })
      } catch (error) {
        if (!axios.isCancel(error)) setDay(null)
      }
    },
    [filter, selectedDate, dayQuery]
  )
  const { isLoading: dayLoading, refetch: refetchDay } = useFetchEffect(loadDay, [loadDay], {
    enabled: !searching || searchDayPicked,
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

  const heatmap = calendar?.data ?? null
  const heatmapStale = calendar !== null && calendar.key !== calendarKey
  const counts = useMemo(
    () => new Map((heatmap?.data ?? []).map((d) => [d.date, d.count])),
    [heatmap]
  )
  const searchGroups = useMemo(() => groupByDay(results?.sessions ?? []), [results])
  // A day fetched for another query (all plays vs. matches) isn't shown under this one's heading.
  const shownDay = day && day.query === dayQuery ? day.data : null

  const firstDate = heatmap?.first_date ?? null
  const canPageBack = firstDate !== null && firstDate < range.startKey
  const canPageForward = windowEnd < today
  const pageWindow = (days: number) => {
    const next = shiftDay(windowEnd, days)
    setWindowEnd(next > today ? today : next)
  }

  const pickDay = (dateKey: string) => {
    setSelectedDate(dateKey)
    if (dateKey < range.startKey || dateKey > windowEnd) {
      const end = shiftDay(dateKey, Math.floor(span / 2))
      setWindowEnd(end > today ? today : end)
    }
    if (searching) {
      setSearchDayPicked(true)
    } else {
      setQuery("")
      setSearchPage(1)
    }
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
      refetchCalendar()
    } catch {
      toast.error("Couldn't clear play history")
    }
  }

  const loading = dayQuery !== null || !searching ? dayLoading : searchLoading
  const heatmapSummary = !heatmap
    ? ""
    : searching
      ? `${plural(heatmap.total_days_active, "day")} with plays matching "${debouncedQuery}" in this range · click a day to see them`
      : `${plural(heatmap.total_days_active, "day")} with plays · click a day to see what you played`

  return (
    <StatsPanel id="history" title="History">
      {heatmap && (
        <>
          <div className="flex items-center gap-1 mb-2">
            <Button
              variant="ghost"
              size="icon"
              className="h-7 w-7"
              onClick={() => pageWindow(-span)}
              disabled={!canPageBack}
              aria-label="Earlier"
            >
              <ChevronLeftIcon className="h-4 w-4" />
            </Button>
            <span className="text-xs font-mono text-text-muted min-w-[10rem] text-center">
              {rangeLabel(range.startKey, range.endKey)}
            </span>
            <Button
              variant="ghost"
              size="icon"
              className="h-7 w-7"
              onClick={() => pageWindow(span)}
              disabled={!canPageForward}
              aria-label="Later"
            >
              <ChevronRightIcon className="h-4 w-4" />
            </Button>
          </div>
          <div className={`transition-opacity ${heatmapStale ? "opacity-60" : ""}`}>
            <CalendarHeatmap
              counts={counts}
              maxCount={heatmap.max_count}
              isMobile={isMobile}
              endDateKey={windowEnd}
              selectedDate={searching && !searchDayPicked ? null : selectedDate}
              onDayClick={pickDay}
              tipText={(count, date) =>
                `${plural(count, searching ? "matching play" : "play")} on ${date}`
              }
              summary={heatmapSummary}
            />
          </div>
        </>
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
              setSearchDayPicked(false)
            }}
            placeholder="Search everything you've played (title or channel)"
            className="pl-8 h-9 font-mono text-sm"
          />
        </div>
      </div>

      <div className="mt-3">
        {dayQuery !== null ? (
          <>
            <p className="text-xs font-mono text-text-muted mb-1">
              {shownDay && shownDay.sessions.length > 0
                ? `${plural(shownDay.sessions.length, "play")} matching "${dayQuery}" on ${longDate(selectedDate)}`
                : !loading && `No plays matching "${dayQuery}" on ${longDate(selectedDate)}.`}
              {shownDay &&
                shownDay.listened_seconds > 0 &&
                ` · ${formatListenTime(shownDay.listened_seconds)} listened`}
              {" · "}
              <button
                type="button"
                className="text-matrix hover:underline"
                onClick={() => setSearchDayPicked(false)}
              >
                Back to all {results ? `${results.total.toLocaleString()} ` : ""}results
              </button>
            </p>
            {shownDay && shownDay.sessions.length > 0 && (
              <ul className="divide-y divide-border">
                {shownDay.sessions.map((play) => (
                  <PlaySessionRow key={play.session_uuid} play={play} onPlay={onPlay} />
                ))}
              </ul>
            )}
          </>
        ) : searching ? (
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
        ) : shownDay && shownDay.sessions.length > 0 ? (
          <>
            <p className="text-xs font-mono text-text-muted mb-1">
              {plural(shownDay.sessions.length, "play")}
              {shownDay.listened_seconds > 0 &&
                ` · ${formatListenTime(shownDay.listened_seconds)} listened`}
            </p>
            <ul className="divide-y divide-border">
              {shownDay.sessions.map((play) => (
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
