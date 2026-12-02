import { describe, expect, it } from "vitest"

import { bulkDeleteKeepOptions, deleteKeepOptions } from "./deleteChoices"

const values = (options: { value: string | null }[]) => options.map((option) => option.value)

describe("deleteKeepOptions", () => {
  it.each([
    ["VIDEO", 3, ["TRANSCRIPT", "STREAM", null]],
    ["AUDIO", 3, ["TRANSCRIPT", "STREAM", null]],
    ["VIDEO", 0, ["STREAM", null]],
    ["TRANSCRIPT", 3, ["STREAM", null]],
    ["STREAM", 0, []],
  ])("offers a %s item with %i passages %o, least destructive first", (type, blocks, expected) => {
    expect(values(deleteKeepOptions({ media_type: type, transcript_block_count: blocks }))).toEqual(
      expected
    )
  })
})

describe("bulkDeleteKeepOptions", () => {
  it("keeps transcripts across a selection with any downloaded media", () => {
    expect(values(bulkDeleteKeepOptions([{ media_type: "STREAM" }, { media_type: "AUDIO" }]))).toEqual(
      ["TRANSCRIPT", "STREAM", null]
    )
  })

  it("can only keep transcript-only items for streaming", () => {
    expect(values(bulkDeleteKeepOptions([{ media_type: "TRANSCRIPT" }]))).toEqual(["STREAM", null])
  })

  it("has nothing to keep of stream-only items", () => {
    expect(bulkDeleteKeepOptions([{ media_type: "STREAM" }])).toEqual([])
  })
})
