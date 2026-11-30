/** Play-history API paths, in one place (see mediaApi for why). */
export const historyApi = {
  session: (sessionUuid: string) => `/history/sessions/${sessionUuid}`,
  day: "/history/day",
  search: "/history/search",
  summary: "/history/summary",
  overTime: "/history/over-time",
  calendar: "/history/calendar",
  rhythm: "/history/rhythm",
  top: "/history/top",
  onThisDay: "/history/on-this-day",
  clear: "/history",
  preference: "/auth/me/play-history",
} as const
