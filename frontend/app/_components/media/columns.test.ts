import { describe, expect, it } from "vitest"

import type { Download } from "@/app/types/DownloadsOptions"
import { MEDIA_COLUMN_OPTIONS, sortMeta } from "./columns"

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
