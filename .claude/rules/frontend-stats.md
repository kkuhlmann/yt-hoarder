---
paths:
  - "frontend/app/_components/stats/**/*"
  - "frontend/app/_components/StatsCard.tsx"
  - "frontend/app/lib/historyApi.ts"
---

# Stats

- **Stats' listening sections load through `stats/usePlayHistoryStats.ts`, outside `useStats`' `Promise.all`**, and never send `adminParam`: history is the caller's own, and a failure there must not blank the library stats. The History heatmap is the exception: `stats/HistorySection.tsx` fetches its own calendar, since its window (the ‹ › paging) and the search box both change it. The window comes from `heatmapRange`, so the request and the drawn grid can't disagree. `stats/CalendarHeatmap.tsx` keys days with `localDateKey`, never `toISOString`, which names the UTC day and so shifts cells by one for part of every day anywhere off UTC. Plays started from Stats go through the deep-link path (`page.tsx`'s `playFromStats`), which already picks audio, video or embed.
