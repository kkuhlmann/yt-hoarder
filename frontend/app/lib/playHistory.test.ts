import { AxiosError } from "axios"
import { afterEach, describe, expect, it, vi } from "vitest"

import type { PendingPlaySession } from "./offlineDb"
import {
  accumulate,
  COMMIT_AFTER_SECONDS,
  isRetryable,
  newSessionUuid,
  PlayHistoryRecorder,
  RESUME_WINDOW_MS,
  type PlayDriver,
  type RecorderDeps,
  type Sample,
} from "./playHistory"

const USER = 7
const LIBRARY = { source: "library" as const }

const flush = () => new Promise((resolve) => setTimeout(resolve, 0))

function httpError(status?: number) {
  return new AxiosError(
    "failed",
    undefined,
    undefined,
    undefined,
    status === undefined ? undefined : ({ status } as never)
  )
}

function setup() {
  let now = 1_700_000_000_000
  let offline = false
  let uuids = 0
  const sent: { uuid: string; body: Record<string, unknown> }[] = []
  const pending = new Map<string, PendingPlaySession>()
  const send = vi.fn(async (uuid: string, body: Record<string, unknown>) => {
    sent.push({ uuid, body })
  })
  const deps: RecorderDeps = {
    now: () => now,
    send,
    sendOnUnload: vi.fn(),
    isOffline: () => offline,
    isDesktop: () => false,
    newUuid: () => `uuid-${++uuids}`,
    putPending: async (entry) => {
      const existing = pending.get(entry.sessionUuid)
      if (!existing || existing.seq <= entry.seq) pending.set(entry.sessionUuid, entry)
    },
    readPending: async (userId) => [...pending.values()].filter((e) => e.userId === userId),
    deletePendingIf: async (uuid, seq) => {
      if (pending.get(uuid)?.seq === seq) pending.delete(uuid)
    },
    clearPending: async () => pending.clear(),
  }
  const recorder = new PlayHistoryRecorder(deps)
  recorder.configure({ userId: USER, enabled: true })

  /** One tick a second for `seconds`, the way timeupdate drives it. */
  const play = (
    driver: PlayDriver,
    mediaId: number,
    seconds: number,
    { from = 0, rate = 1 } = {}
  ) => {
    for (let t = 0; t <= seconds; t++) {
      driver.tick({ mediaId, position: from + t * rate, playing: true, rate })
      if (t < seconds) now += 1000
    }
  }
  const pause = (driver: PlayDriver, mediaId: number, position = 0) =>
    driver.tick({ mediaId, position, playing: false, rate: 1 })

  return {
    recorder,
    deps,
    sent,
    pending,
    send,
    play,
    pause,
    advance: (ms: number) => (now += ms),
    setOffline: (value: boolean) => (offline = value),
    driver: () => recorder.driver(() => LIBRARY),
    uuidsSent: () => [...new Set(sent.map((s) => s.uuid))],
  }
}

afterEach(() => {
  vi.unstubAllGlobals()
})

describe("accumulate", () => {
  const at = (position: number, nowMs: number, extra: Partial<Sample> = {}): Sample => ({
    mediaId: 1,
    position,
    playing: true,
    rate: 1,
    nowMs,
    ...extra,
  })

  it("credits content time and wall time apart at 2x", () => {
    expect(accumulate(at(0, 0, { rate: 2 }), at(2, 1000, { rate: 2 }))).toEqual({
      listened: 1,
      media: 2,
    })
  })

  it("treats a jump forward as a seek, not as listening", () => {
    expect(accumulate(at(0, 0), at(60, 1000))).toEqual({ listened: 0, media: 0 })
  })

  it("credits a long gap when the position moved with the clock (a suspended page)", () => {
    expect(accumulate(at(0, 0), at(300, 300_000))).toEqual({ listened: 300, media: 300 })
  })

  it("credits nothing backwards, paused, or across items", () => {
    expect(accumulate(at(10, 0), at(5, 1000)).listened).toBe(0)
    expect(accumulate(at(0, 0, { playing: false }), at(1, 1000)).listened).toBe(0)
    expect(accumulate(at(0, 0), at(1, 1000, { mediaId: 2 })).listened).toBe(0)
    expect(accumulate(null, at(1, 1000)).listened).toBe(0)
  })
})

describe("PlayHistoryRecorder", () => {
  it("records nothing until the play passes the commit threshold", async () => {
    const t = setup()
    const driver = t.driver()
    t.play(driver, 1, COMMIT_AFTER_SECONDS - 1)
    await flush()
    expect(t.sent).toEqual([])

    t.play(driver, 1, 2, { from: COMMIT_AFTER_SECONDS - 1 })
    await flush()
    expect(t.sent).toHaveLength(1)
    expect(t.sent[0].body).toMatchObject({
      media_details_id: 1,
      source: "library",
      device: "mobile",
      offline: false,
      ended: false,
    })
    expect(t.sent[0].body.listened_seconds).toBeGreaterThanOrEqual(COMMIT_AFTER_SECONDS)
  })

  it("heartbeats the same session while it plays, and on pause", async () => {
    const t = setup()
    const driver = t.driver()
    t.play(driver, 1, 75)
    await flush()
    expect(t.sent.length).toBe(3) // at 10s, 40s and 70s
    expect(t.uuidsSent()).toEqual(["uuid-1"])

    t.pause(driver, 1, 75)
    await flush()
    expect(t.sent.length).toBe(4)
    expect(t.sent[3].body.listened_seconds).toBe(75)
  })

  it("starts a new session for another item, after the end, and after a long pause", async () => {
    const t = setup()
    const driver = t.driver()
    t.play(driver, 1, 15)
    t.play(driver, 2, 15) // a different item
    driver.ended()
    t.play(driver, 2, 15) // a replay
    t.pause(driver, 2, 15)
    t.advance(RESUME_WINDOW_MS + 1)
    t.play(driver, 2, 15, { from: 15 }) // back after a long break
    await flush()

    expect(t.uuidsSent()).toEqual(["uuid-1", "uuid-2", "uuid-3", "uuid-4"])
    const ended = t.sent.filter((s) => s.uuid === "uuid-2").at(-1)
    expect(ended?.body.ended).toBe(true)
  })

  it("resumes the open session when the player remounts", async () => {
    const t = setup()
    const first = t.driver()
    t.play(first, 1, 15)
    first.close()
    const second = t.driver()
    t.play(second, 1, 15, { from: 15 })
    second.close()
    await flush()

    expect(t.uuidsSent()).toEqual(["uuid-1"])
    expect(t.sent.at(-1)?.body.listened_seconds).toBe(30)
  })

  it("re-baselines after a seek rather than crediting the jump", async () => {
    const t = setup()
    const driver = t.driver()
    t.play(driver, 1, 12)
    driver.seeking()
    t.play(driver, 1, 12, { from: 500 })
    t.pause(driver, 1, 512)
    await flush()
    expect(t.sent.at(-1)?.body).toMatchObject({ listened_seconds: 24, max_position: 512 })
  })

  it("records the playlist only for a real playlist", async () => {
    const t = setup()
    const driver = t.recorder.driver(() => ({ source: "playlist", playlistId: 9 }))
    t.play(driver, 1, 12)
    await flush()
    expect(t.sent[0].body).toMatchObject({ source: "playlist", playlist_id: 9 })
  })

  it("records nothing while paused by the user", async () => {
    const t = setup()
    t.recorder.configure({ userId: USER, enabled: false })
    t.play(t.driver(), 1, 60)
    await flush()
    expect(t.sent).toEqual([])
  })

  it("queues offline plays and sends them once back online", async () => {
    const t = setup()
    t.setOffline(true)
    const driver = t.driver()
    t.play(driver, 1, 15)
    t.pause(driver, 1, 15)
    await flush()
    expect(t.sent).toEqual([])
    expect([...t.pending.values()].map((e) => e.body.offline)).toEqual([true])

    t.setOffline(false)
    await t.recorder.flushPending()
    expect(t.sent).toHaveLength(1)
    expect(t.sent[0].body.listened_seconds).toBe(15)
    expect(t.pending.size).toBe(0)
  })

  it("flushes only the signed-in user's queue", async () => {
    const t = setup()
    await t.deps.putPending({ sessionUuid: "x", userId: 99, seq: 1, body: {}, queuedAt: 1 })
    await t.recorder.flushPending()
    expect(t.sent).toEqual([])
    expect(t.pending.size).toBe(1)
  })

  it("keeps a queued play the server couldn't take yet, and drops one it refused", async () => {
    const t = setup()
    await t.deps.putPending({ sessionUuid: "a", userId: USER, seq: 1, body: {}, queuedAt: 1 })
    await t.deps.putPending({ sessionUuid: "b", userId: USER, seq: 1, body: {}, queuedAt: 2 })

    t.send.mockRejectedValueOnce(httpError(404))
    t.send.mockRejectedValueOnce(httpError(503))
    await t.recorder.flushPending()
    expect([...t.pending.keys()]).toEqual(["b"])

    t.send.mockRejectedValueOnce(httpError())
    await t.recorder.flushPending()
    expect([...t.pending.keys()]).toEqual(["b"])
  })

  it("queues a live heartbeat that failed for want of a connection", async () => {
    const t = setup()
    t.send.mockRejectedValue(httpError())
    const driver = t.driver()
    t.play(driver, 1, 12)
    await flush()
    expect(t.pending.size).toBe(1)
  })

  it("starts over after a reset, as after clearing history", async () => {
    const t = setup()
    const driver = t.driver()
    t.play(driver, 1, 12)
    t.recorder.reset()
    t.play(driver, 1, 12, { from: 12 })
    await flush()
    expect(t.uuidsSent()).toEqual(["uuid-1", "uuid-2"])
  })

  it("drops another user's open sessions on sign-in", async () => {
    const t = setup()
    const driver = t.driver()
    t.play(driver, 1, 12)
    t.recorder.configure({ userId: 8, enabled: true })
    t.play(driver, 1, 12, { from: 12 })
    await flush()
    expect(t.uuidsSent()).toEqual(["uuid-1", "uuid-2"])
  })

  it("pushes unsent time out when the page is hidden", async () => {
    const t = setup()
    const driver = t.driver()
    t.play(driver, 1, 20)
    await flush()
    t.recorder.flushOnHide()
    expect(t.deps.sendOnUnload).toHaveBeenCalledOnce()
    expect(t.pending.size).toBe(1)
  })
})

describe("isRetryable", () => {
  it("retries what the server may yet accept", () => {
    expect(isRetryable(httpError())).toBe(true)
    expect(isRetryable(httpError(401))).toBe(true)
    expect(isRetryable(httpError(503))).toBe(true)
    expect(isRetryable(httpError(404))).toBe(false)
    expect(isRetryable(httpError(422))).toBe(false)
    expect(isRetryable(new Error("not http"))).toBe(false)
  })
})

describe("newSessionUuid", () => {
  it("makes a v4 UUID even where randomUUID is missing (plain http)", () => {
    const real = globalThis.crypto
    vi.stubGlobal("crypto", { getRandomValues: real.getRandomValues.bind(real) })
    const uuid = newSessionUuid()
    expect(uuid).toMatch(/^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/)
    expect(newSessionUuid()).not.toBe(uuid)
  })
})
