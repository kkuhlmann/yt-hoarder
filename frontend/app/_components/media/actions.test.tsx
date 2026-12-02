// @vitest-environment jsdom
import "fake-indexeddb/auto"

import { describe, expect, it, vi } from "vitest"

import { buildMediaActions, type BuildMediaActionsArgs } from "./actions"
import type { MediaActions } from "@/app/_hooks/useMediaActions"
import type { MediaDialogs } from "./MediaActionDialogs"

// Never invoked: the tests read descriptor keys, not behaviour.
const args: BuildMediaActionsArgs = {
  status: "COMPLETE",
  user: { id: 1, is_admin: false },
  actions: {} as MediaActions,
  dialogs: { open: vi.fn() } as unknown as MediaDialogs,
  onClip: vi.fn(),
  offlineSupported: true,
}

const keys = (overrides: Partial<BuildMediaActionsArgs>) =>
  buildMediaActions({ ...args, ...overrides }).map((action) => action.key)

describe("buildMediaActions", () => {
  it("offers the full set online", () => {
    expect(keys({})).toEqual([
      "transcript",
      "upgrade",
      "tags",
      "playlist",
      "share",
      "offline",
      "clip",
      "delete",
    ])
  })

  it.each(["ALL", "STREAM"])("serves the %s view the library's set", (status) => {
    expect(keys({ status })).toEqual(keys({}))
  })

  const visibleFor = (row: object, overrides: Partial<BuildMediaActionsArgs> = {}) =>
    buildMediaActions({ ...args, status: "ALL", ...overrides })
      .filter((action) => !action.unavailable?.(row as never))
      .map((action) => action.key)

  it.each([
    ["STREAM", ["transcript", "upgrade", "tags", "share", "clip", "delete"]],
    ["TRANSCRIPT", ["transcript", "upgrade", "tags", "share", "clip", "delete"]],
    ["VIDEO", ["transcript", "tags", "playlist", "share", "offline", "clip", "delete"]],
  ])("shows the owner's %s row in the All view only what it can do", (mediaType, shown) => {
    const row = {
      media_details_id: 1,
      media_type: mediaType,
      status: "COMPLETE",
      owner_id: 1,
      youtube_id: "abc",
    }

    expect(visibleFor(row)).toEqual(shown)
  })

  it("clips an item with no file only from YouTube, which the server cuts it from", () => {
    const row = { media_details_id: 1, media_type: "STREAM", status: "COMPLETE", owner_id: 1 }

    expect(visibleFor({ ...row, youtube_id: null })).not.toContain("clip")
    expect(visibleFor({ ...row, youtube_id: "abc" })).toContain("clip")
  })

  it.each(["STREAM", "VIDEO"])(
    "grays out generating a %s row's transcript for anyone but its owner",
    (mediaType) => {
      const row = { media_details_id: 1, media_type: mediaType, status: "COMPLETE", owner_id: 2 }

      expect(visibleFor(row)).not.toContain("transcript")
      expect(visibleFor(row, { user: { id: 3, is_admin: true } })).toContain("transcript")
      // A job already running shows anyone its progress.
      expect(visibleFor({ ...row, transcript_task_status: "QUEUED" })).toContain("transcript")
    }
  )

  it("shows anyone a transcript-only item's transcript", () => {
    const row = { media_details_id: 1, media_type: "TRANSCRIPT", status: "COMPLETE", owner_id: 2 }

    expect(visibleFor(row)).toContain("transcript")
  })

  it("offers the Transcripts view only what applies to a file-less row", () => {
    expect(keys({ status: "TRANSCRIPTS", onViewTranscript: vi.fn() })).toEqual([
      "viewTranscript",
      "source",
      "tags",
      "share",
      "delete",
    ])
  })

  it("leaves View transcript out rather than render a dead button", () => {
    expect(keys({ status: "TRANSCRIPTS" })).not.toContain("viewTranscript")
  })

  it("deletes a deleted row's transcript rather than the row", () => {
    const open = vi.fn()
    const actions = buildMediaActions({
      ...args,
      status: "TRANSCRIPTS",
      dialogs: { open } as unknown as MediaDialogs,
    })
    const remove = actions.find((a) => a.key === "delete")!
    const row = { media_details_id: 1, status: "DELETED" } as never

    remove.onClick!(row)

    expect(open).toHaveBeenCalledWith("deleteTranscripts", row)
  })

  it("leaves the offline button out where offline can't work", () => {
    expect(keys({ offlineSupported: false })).not.toContain("offline")
  })

  it.each([
    ["the owner", { id: 1, is_admin: false }, false],
    ["an admin", { id: 2, is_admin: true }, false],
    ["anyone else", { id: 2, is_admin: false }, true],
  ])("lets %s share, or grays Share out", (_who, user, grayed) => {
    const row = { media_details_id: 1, owner_id: 1, status: "COMPLETE" } as never
    for (const status of ["COMPLETE", "TRANSCRIPTS"]) {
      const share = buildMediaActions({ ...args, status, user }).find((a) => a.key === "share")!
      expect(share.disabled!(row)).toBe(grayed)
    }
  })

  it("keeps only the offline button in offline mode, whatever the scope", () => {
    // Playback-only: every other action writes to the server. The DELETED and
    // SKIPPED sets matter too — a scope chosen before the switch must not leave
    // "Permanently delete" one click away on a downloaded row.
    expect(keys({ offlineMode: true })).toEqual(["offline"])
    expect(keys({ offlineMode: true, status: "DELETED" })).toEqual(["offline"])
    expect(keys({ offlineMode: true, status: "SKIPPED" })).toEqual(["offline"])
  })
})
