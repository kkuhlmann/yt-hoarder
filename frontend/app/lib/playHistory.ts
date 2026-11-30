"use client"

/**
 * Play-history recorder: turns a media element's events into play sessions.
 *
 * A session is one sitting with one item. It is named on the client (a UUID) and its
 * running totals are re-sent whole on each heartbeat; the server only ever grows them,
 * so a late, repeated or reordered send is harmless. That is also what lets an offline
 * session wait in IndexedDB and replay later.
 *
 * Players feed it through a `PlayDriver`, one per media element. The recorder never
 * touches the element: on a locked iPhone anything that pauses or seeks it would stop
 * the audio.
 */

import axios from "axios"

import { apiUrl } from "./api"
import { isDesktop } from "./device"
import { historyApi } from "./historyApi"
import {
  clearPendingSessions,
  deletePendingSessionIf,
  putPendingSession,
  readPendingSessions,
  type PendingPlaySession,
} from "./offlineDb"
import { readOfflineMode } from "./offlineMode"

export type PlaySource =
  | "library"
  | "playlist"
  | "tag_mix"
  | "library_queue"
  | "embed"
  | "clip_source"

export type PlayContext = { source: PlaySource; playlistId?: number }

export type Sample = {
  mediaId: number
  position: number
  playing: boolean
  rate: number
  nowMs: number
}

/** Under this much listening a play isn't worth a history entry (a mis-click, a skip). */
export const COMMIT_AFTER_SECONDS = 10
export const HEARTBEAT_MS = 30_000
/** A pause longer than this ends the session; resuming starts a new one. */
export const RESUME_WINDOW_MS = 30 * 60_000

const NO_TIME = { listened: 0, media: 0 }

/**
 * Time credited between two samples: only when both were playing the same item and
 * the position advanced about as far as the clock and rate allow. Anything else is a
 * seek, a stall or a track change, and only re-baselines.
 *
 * The bound scales with the wall-clock gap, so listening done while iOS suspended the
 * page (position and clock both moved minutes) is still credited.
 */
export function accumulate(prev: Sample | null, next: Sample): { listened: number; media: number } {
  if (!prev || !prev.playing || !next.playing || prev.mediaId !== next.mediaId) return NO_TIME
  const rate = next.rate > 0 ? next.rate : 1
  const media = next.position - prev.position
  const wall = Math.max(0, (next.nowMs - prev.nowMs) / 1000)
  if (media <= 0 || media > wall * rate * 1.25 + 1.5) return NO_TIME
  return { listened: media / rate, media }
}

/** A v4 UUID. `crypto.randomUUID` exists only in secure contexts, and LAN installs are often plain http. */
export function newSessionUuid(): string {
  const cryptoApi = globalThis.crypto
  if (typeof cryptoApi?.randomUUID === "function") return cryptoApi.randomUUID()
  const bytes = new Uint8Array(16)
  cryptoApi.getRandomValues(bytes)
  bytes[6] = (bytes[6] & 0x0f) | 0x40
  bytes[8] = (bytes[8] & 0x3f) | 0x80
  const hex = Array.from(bytes, (b) => b.toString(16).padStart(2, "0")).join("")
  return `${hex.slice(0, 8)}-${hex.slice(8, 12)}-${hex.slice(12, 16)}-${hex.slice(16, 20)}-${hex.slice(20)}`
}

type Session = {
  uuid: string
  mediaId: number
  context: PlayContext
  startedAt: number
  lastActiveAt: number
  listened: number
  media: number
  startPosition: number
  endPosition: number
  maxPosition: number
  ended: boolean
  offline: boolean
  device: "mobile" | "desktop"
  seq: number
  sentSeq: number
  lastSentAt: number
  /** Dropped by a reset (history cleared, or another user signed in). */
  dead: boolean
}

export type PlayDriver = {
  tick(sample: Omit<Sample, "nowMs">): void
  /** The user is seeking: the next sample starts a fresh baseline. */
  seeking(): void
  /** Playback reached the end. A replay after this is a new session. */
  ended(): void
  /** The player is going away; the session stays resumable for a while. */
  close(): void
}

/** Whether a failed send is worth keeping for a later retry. */
export function isRetryable(error: unknown): boolean {
  if (!axios.isAxiosError(error)) return false
  const status = error.response?.status
  if (status === undefined) return true // never reached the server
  return status === 401 || status === 403 || status === 408 || status === 429 || status >= 500
}

export type RecorderDeps = {
  now: () => number
  send: (sessionUuid: string, body: Record<string, unknown>) => Promise<unknown>
  /** Fire-and-forget send that survives the page unloading. */
  sendOnUnload: (sessionUuid: string, body: Record<string, unknown>) => void
  isOffline: () => boolean
  isDesktop: () => boolean
  newUuid: () => string
  putPending: (entry: PendingPlaySession) => Promise<void>
  readPending: (userId: number) => Promise<PendingPlaySession[]>
  deletePendingIf: (sessionUuid: string, seq: number) => Promise<void>
  clearPending: (userId: number) => Promise<void>
}

export class PlayHistoryRecorder {
  private userId: number | null = null
  private enabled = false
  /** Open sessions by media id, so a remounted player resumes rather than splits. */
  private readonly sessions = new Map<number, Session>()
  private flushing: Promise<void> | null = null
  private mayHavePending = true

  constructor(private readonly deps: RecorderDeps) {}

  configure({ userId, enabled }: { userId: number | null; enabled: boolean }): void {
    if (userId !== this.userId) {
      this.dropSessions()
      this.mayHavePending = true
    }
    this.userId = userId
    this.enabled = enabled && userId !== null
  }

  /** Forget every open session: after a clear, the next play must start a new one. */
  reset(): void {
    this.dropSessions()
  }

  async clearPending(): Promise<void> {
    if (this.userId !== null) await this.deps.clearPending(this.userId)
  }

  /** Send queued sessions, oldest first. Safe to call repeatedly; runs one at a time. */
  flushPending(): Promise<void> {
    if (!this.flushing) {
      this.flushing = this.doFlush().finally(() => {
        this.flushing = null
      })
    }
    return this.flushing
  }

  /** Push every unsent snapshot out before the page may be frozen or unloaded. */
  flushOnHide(): void {
    for (const session of this.sessions.values()) {
      if (!this.isDirty(session)) continue
      const body = this.bodyOf(session)
      session.sentSeq = session.seq
      // Both: the beacon usually lands, and the queued copy covers it when it doesn't.
      // A copy that turns out to be a duplicate replays harmlessly.
      void this.queue(session.uuid, session.seq, body)
      if (!this.deps.isOffline()) this.deps.sendOnUnload(session.uuid, body)
    }
  }

  driver(getContext: () => PlayContext): PlayDriver {
    let current: Session | null = null
    let last: Sample | null = null

    const finish = (ended: boolean) => {
      if (current && !current.dead) {
        if (ended) {
          current.ended = true
          current.seq++
          this.sessions.delete(current.mediaId)
        }
        this.send(current)
      }
      current = null
      last = null
    }

    return {
      tick: (partial) => {
        if (!this.enabled) {
          current = null
          last = null
          return
        }
        const sample: Sample = { ...partial, nowMs: this.deps.now() }
        if (current?.dead) {
          current = null
          last = null
        }
        if (current && current.mediaId !== sample.mediaId) finish(false)

        if (!sample.playing) {
          if (current && last?.playing) this.send(current)
          last = sample
          return
        }

        if (current && sample.nowMs - current.lastActiveAt > RESUME_WINDOW_MS) finish(false)
        if (!current) current = this.open(sample, getContext())

        const credit = accumulate(last, sample)
        if (credit.listened > 0) {
          current.listened += credit.listened
          current.media += credit.media
          current.seq++
        }
        current.lastActiveAt = sample.nowMs
        current.endPosition = sample.position
        current.maxPosition = Math.max(current.maxPosition, sample.position)
        last = sample

        if (current.listened >= COMMIT_AFTER_SECONDS) {
          const firstSend = current.sentSeq === 0
          if (firstSend || sample.nowMs - current.lastSentAt >= HEARTBEAT_MS) this.send(current)
        }
      },
      seeking: () => {
        last = null
      },
      ended: () => finish(true),
      close: () => finish(false),
    }
  }

  private open(sample: Sample, context: PlayContext): Session {
    const existing = this.sessions.get(sample.mediaId)
    if (
      existing &&
      !existing.dead &&
      !existing.ended &&
      sample.nowMs - existing.lastActiveAt <= RESUME_WINDOW_MS
    ) {
      return existing
    }
    const session: Session = {
      uuid: this.deps.newUuid(),
      mediaId: sample.mediaId,
      context,
      startedAt: sample.nowMs,
      lastActiveAt: sample.nowMs,
      listened: 0,
      media: 0,
      startPosition: sample.position,
      endPosition: sample.position,
      maxPosition: sample.position,
      ended: false,
      offline: this.deps.isOffline(),
      device: this.deps.isDesktop() ? "desktop" : "mobile",
      seq: 1,
      sentSeq: 0,
      lastSentAt: 0,
      dead: false,
    }
    this.sessions.set(sample.mediaId, session)
    return session
  }

  private dropSessions(): void {
    for (const session of this.sessions.values()) session.dead = true
    this.sessions.clear()
  }

  private isDirty(session: Session): boolean {
    return (
      this.enabled &&
      !session.dead &&
      session.listened >= COMMIT_AFTER_SECONDS &&
      session.seq !== session.sentSeq
    )
  }

  private bodyOf(session: Session): Record<string, unknown> {
    const { context } = session
    return {
      media_details_id: session.mediaId,
      started_at: new Date(session.startedAt).toISOString(),
      ended_at: new Date(session.lastActiveAt).toISOString(),
      listened_seconds: Math.round(session.listened * 10) / 10,
      media_seconds: Math.round(session.media * 10) / 10,
      start_position: session.startPosition,
      end_position: session.endPosition,
      max_position: session.maxPosition,
      ended: session.ended,
      source: context.source,
      playlist_id:
        context.source === "playlist" && context.playlistId && context.playlistId > 0
          ? context.playlistId
          : null,
      device: session.device,
      offline: session.offline,
    }
  }

  private send(session: Session): void {
    if (!this.isDirty(session)) return
    const body = this.bodyOf(session)
    const seq = session.seq
    session.sentSeq = seq
    session.lastSentAt = this.deps.now()
    if (this.deps.isOffline()) {
      void this.queue(session.uuid, seq, body)
      return
    }
    this.deps.send(session.uuid, body).then(
      () => {
        if (this.mayHavePending) void this.flushPending()
      },
      (error) => {
        if (isRetryable(error)) void this.queue(session.uuid, seq, body)
      }
    )
  }

  private async queue(sessionUuid: string, seq: number, body: Record<string, unknown>) {
    if (this.userId === null) return
    this.mayHavePending = true
    try {
      await this.deps.putPending({
        sessionUuid,
        userId: this.userId,
        seq,
        body,
        queuedAt: this.deps.now(),
      })
    } catch {
      // No IndexedDB (private mode, quota): the play is lost, playback is not.
    }
  }

  private async doFlush(): Promise<void> {
    const userId = this.userId
    if (userId === null || this.deps.isOffline()) return
    let entries: PendingPlaySession[]
    try {
      entries = await this.deps.readPending(userId)
    } catch {
      return
    }
    entries.sort((a, b) => a.queuedAt - b.queuedAt)
    for (const entry of entries) {
      try {
        await this.deps.send(entry.sessionUuid, entry.body)
      } catch (error) {
        if (isRetryable(error)) return // still unreachable; keep the rest for next time
        // The server refused it for good (the media is gone, say). Drop it, or one
        // dead entry would hold up the queue forever.
      }
      await this.deps.deletePendingIf(entry.sessionUuid, entry.seq).catch(() => {})
    }
    this.mayHavePending = false
  }
}

function defaultDeps(): RecorderDeps {
  return {
    now: () => Date.now(),
    send: (sessionUuid, body) => axios.put(apiUrl(historyApi.session(sessionUuid)), body),
    sendOnUnload: (sessionUuid, body) => {
      void fetch(apiUrl(historyApi.session(sessionUuid)), {
        method: "PUT",
        keepalive: true,
        credentials: "include",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(body),
      }).catch(() => {})
    },
    isOffline: readOfflineMode,
    isDesktop,
    newUuid: newSessionUuid,
    putPending: putPendingSession,
    readPending: readPendingSessions,
    deletePendingIf: deletePendingSessionIf,
    clearPending: clearPendingSessions,
  }
}

export const playHistory = new PlayHistoryRecorder(defaultDeps())

let unloadHooksInstalled = false

/** Hook page-hide once, the first time anything records. */
export function installUnloadHooks(): void {
  if (unloadHooksInstalled || typeof window === "undefined") return
  unloadHooksInstalled = true
  const onHide = () => playHistory.flushOnHide()
  document.addEventListener("visibilitychange", () => {
    if (document.visibilityState === "hidden") onHide()
  })
  window.addEventListener("pagehide", onHide)
}
