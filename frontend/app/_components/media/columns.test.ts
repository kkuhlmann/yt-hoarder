import { isValidElement } from "react"
import { renderToStaticMarkup } from "react-dom/server"
import { describe, expect, it } from "vitest"

import type { Download } from "@/app/types/DownloadsOptions"
import { MEDIA_COLUMN_OPTIONS, buildDownloadColumns, sortMeta } from "./columns"

describe("sortMeta", () => {
  it("shows the play count when sorted by plays", () => {
    expect(sortMeta({ play_count: 3 } as Download, "play_count")).toBe("played 3×")
    expect(sortMeta({ play_count: 0 } as Download, "play_count")).toBe("never played")
    expect(sortMeta({} as Download, "play_count")).toBe("never played")
  })
})

describe("MEDIA_COLUMN_OPTIONS", () => {
  it("offers every optional column, and never the title or the actions", () => {
    const keys = MEDIA_COLUMN_OPTIONS.map((o) => o.key)
    expect(keys).toEqual([
      "channel",
      "media_type",
      "duration",
      "rating",
      "release_timestamp",
      "downloaded_at",
      "last_accessed",
      "play_count",
    ])
    for (const option of MEDIA_COLUMN_OPTIONS) expect(option.label).not.toBe("")
  })
})

describe("the Channel column", () => {
  const channel = buildDownloadColumns({ status: "COMPLETE", actions: [] }).find(
    (c) => c.key === "channel"
  )!
  const markup = (node: unknown) => (isValidElement(node) ? renderToStaticMarkup(node) : node)

  it.each(["render", "renderMobile"] as const)(
    "says in %s that a row without a channel needs details",
    (how) => {
      const html = markup(channel[how]!({ channel: "", needs_details: true } as Download))

      expect(html).toContain("needs details")
      expect(html).toContain('title="Uploaded without a channel"')
    }
  )

  it.each([
    { channel: "", needs_details: false },
    { channel: "" },
    { channel: "Lectures", needs_details: true },
  ])("leaves the words out for %o", (row) => {
    for (const how of ["render", "renderMobile"] as const) {
      expect(String(markup(channel[how]!(row as Download)))).not.toContain("needs details")
    }
  })
})
