/** One play session, as the /history endpoints return it. Timestamps are naive UTC. */
export interface PlaySessionRecord {
  session_uuid: string
  media_details_id: number | null
  title: string | null
  channel: string | null
  media_type: "AUDIO" | "VIDEO" | "TRANSCRIPT" | "STREAM"
  duration: number | null
  started_at: string
  ended_at: string
  listened_seconds: number
  media_seconds: number
  start_position: number | null
  end_position: number | null
  max_position: number | null
  completed: boolean
  source: string
  playlist_id: number | null
  device: "mobile" | "desktop" | null
  offline: boolean
  /** Seeded from the old last-watched record: a date, but no listening time. */
  imported: boolean
  /** The caller can still play it (it exists, is finished, and is theirs or shared). */
  available: boolean
}

export interface HistoryPeriodTotals {
  seconds: number
  plays: number
}

export interface HistorySummary {
  recording: boolean
  tracking_since: string | null
  totals: Record<"week" | "month" | "year" | "all", HistoryPeriodTotals>
  current_streak: number
  longest_streak: number
  days_active: number
  avg_session_seconds: number | null
  longest_session: PlaySessionRecord | null
  completion_rate: number | null
  library_total: number
  library_played: number
}

export interface ListeningPeriod {
  period: string
  audio_seconds: number
  video_seconds: number
  plays: number
}

export interface ListeningOverTime {
  granularity: "day" | "week" | "month"
  periods: ListeningPeriod[]
}

export interface PlayCalendarDay {
  date: string
  count: number
  seconds: number
}

export interface PlayCalendar {
  data: PlayCalendarDay[]
  max_count: number
  total_days_active: number
  start_date: string
  end_date: string
  /** Earliest day with a counted play at any time; null when there is none. */
  first_date: string | null
}

export interface RhythmCell {
  /** 0 = Monday. */
  weekday: number
  hour: number
  seconds: number
  plays: number
}

export interface ListeningRhythm {
  cells: RhythmCell[]
  max_seconds: number
}

export interface TopItem {
  media_details_id: number | null
  title: string | null
  channel: string | null
  seconds: number
  plays: number
  available: boolean
}

export interface TopListening {
  items: TopItem[]
  rewatched: TopItem[]
  channels: { channel: string; seconds: number; plays: number }[]
  tags: { tag_id: number; name: string; seconds: number; plays: number }[]
}

export interface OnThisDay {
  years: { years_ago: number; date: string; sessions: PlaySessionRecord[] }[]
}

export interface HistoryDay {
  date: string
  sessions: PlaySessionRecord[]
  listened_seconds: number
}

export interface HistorySearchResult {
  total: number
  page: number
  page_count: number
  sessions: PlaySessionRecord[]
}
