// @vitest-environment jsdom
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest"
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react"
import { localDateKey, parseDateKey } from "@/app/lib/timezone"

const get = vi.fn()

vi.mock("axios", () => {
  const axios = {
    get: (...args: unknown[]) => get(...args),
    delete: vi.fn(),
    defaults: { withCredentials: false },
    interceptors: { response: { use: () => {} } },
    isCancel: () => false,
  }
  return { default: axios, isCancel: axios.isCancel }
})
vi.mock("react-hot-toast", () => ({ default: { success: vi.fn(), error: vi.fn() } }))
vi.mock("@/app/lib/playHistory", () => ({ playHistory: { reset: vi.fn(), clearPending: vi.fn() } }))
vi.mock("@/app/_hooks/useDebouncedValue", () => ({ useDebouncedValue: <T,>(value: T) => value }))
// The real panel animates in through framer-motion's IntersectionObserver, which jsdom lacks.
vi.mock("./StatsPanel", () => ({
  StatsPanel: ({ children }: { children: React.ReactNode }) => <section>{children}</section>,
}))

const { HistorySection } = await import("./HistorySection")

const TODAY = localDateKey(new Date())

function shift(key: string, days: number): string {
  const date = parseDateKey(key)
  date.setDate(date.getDate() + days)
  return localDateKey(date)
}

function play(title: string) {
  return {
    session_uuid: `uuid-${title}`,
    media_details_id: 1,
    title,
    channel: "Some channel",
    media_type: "VIDEO",
    duration: 300,
    started_at: `${TODAY}T12:00:00`,
    ended_at: `${TODAY}T12:05:00`,
    listened_seconds: 300,
    media_seconds: 300,
    start_position: 0,
    end_position: 300,
    max_position: 300,
    completed: true,
    source: "library",
    playlist_id: null,
    device: null,
    offline: false,
    imported: false,
    available: true,
  }
}

let firstDate: string | null = TODAY

function respond(url: string, config: { params: Record<string, string> }) {
  const { params } = config
  if (url.endsWith("/history/calendar")) {
    return Promise.resolve({
      data: {
        data: [{ date: TODAY, count: params.q ? 1 : 3, seconds: 300 }],
        max_count: params.q ? 1 : 3,
        total_days_active: 1,
        start_date: params.start,
        end_date: params.end,
        first_date: firstDate,
      },
    })
  }
  if (url.endsWith("/history/day")) {
    const sessions = params.q ? [play("Matching day play")] : [play("Any day play")]
    return Promise.resolve({ data: { date: params.date, sessions, listened_seconds: 300 } })
  }
  if (url.endsWith("/history/search")) {
    return Promise.resolve({
      data: { total: 2, page: 1, page_count: 1, sessions: [play("Search hit")] },
    })
  }
  return Promise.reject(new Error(`unexpected GET ${url}`))
}

function callsTo(path: string): Record<string, string>[] {
  return get.mock.calls
    .filter(([url]) => String(url).endsWith(path))
    .map(([, config]) => (config as { params: Record<string, string> }).params)
}

function show() {
  return render(
    <HistorySection filter={null} isMobile={false} onPlay={vi.fn()} onCleared={vi.fn()} />
  )
}

beforeEach(() => {
  firstDate = TODAY
  get.mockImplementation(respond)
})

// RTL's automatic cleanup never registers with globals off — see .claude/rules/frontend.md.
afterEach(() => {
  cleanup()
  vi.clearAllMocks()
})

describe("HistorySection heatmap", () => {
  it("loads the year up to today, and cannot page past the oldest play or today", async () => {
    show()
    await screen.findByText(/with plays · click a day/)

    expect(callsTo("/history/calendar")[0]).toMatchObject({ end: TODAY })
    expect(callsTo("/history/calendar")[0].q).toBeUndefined()
    expect(screen.getByRole("button", { name: "Later" })).toHaveProperty("disabled", true)
    expect(screen.getByRole("button", { name: "Earlier" })).toHaveProperty("disabled", true)
  })

  it("pages back one window at a time", async () => {
    firstDate = "2020-01-01"
    show()
    const earlier = await screen.findByRole("button", { name: "Earlier" })
    await waitFor(() => expect(earlier).toHaveProperty("disabled", false))

    fireEvent.click(earlier)

    await waitFor(() =>
      expect(callsTo("/history/calendar").at(-1)).toMatchObject({ end: shift(TODAY, -364) })
    )
    const { start, end } = callsTo("/history/calendar").at(-1)!
    expect(parseDateKey(start).getDay()).toBe(0)
    expect(start < end).toBe(true)
    expect(screen.getByRole("button", { name: "Later" })).toHaveProperty("disabled", false)
  })

  it("narrows to search matches, and a picked day lists only its matches", async () => {
    const { container } = show()
    await screen.findByText(/with plays · click a day/)

    fireEvent.change(screen.getByPlaceholderText(/Search everything/), {
      target: { value: "rick" },
    })

    await screen.findByText(/with plays matching "rick" in this range/)
    expect(callsTo("/history/calendar").at(-1)).toMatchObject({ q: "rick" })
    await screen.findByText("Search hit")

    fireEvent.click(container.querySelector(`[data-date="${TODAY}"]`)!)

    await screen.findByText("Matching day play")
    expect(callsTo("/history/day").at(-1)).toMatchObject({ q: "rick", date: TODAY })
    expect(screen.getByPlaceholderText(/Search everything/)).toHaveProperty("value", "rick")

    fireEvent.click(screen.getByRole("button", { name: /Back to all 2 results/ }))
    await screen.findByText("Search hit")
    expect(screen.queryByText("Matching day play")).toBeNull()
  })

  it("goes back to every play once the search is cleared", async () => {
    show()
    const input = await screen.findByPlaceholderText(/Search everything/)
    fireEvent.change(input, { target: { value: "rick" } })
    await screen.findByText(/matching "rick"/)

    fireEvent.change(input, { target: { value: "" } })

    await screen.findByText(/with plays · click a day/)
    expect(callsTo("/history/calendar").at(-1)?.q).toBeUndefined()
    await screen.findByText("Any day play")
  })
})
