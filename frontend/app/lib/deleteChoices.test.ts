import { describe, expect, it } from "vitest"

import { bulkDeleteKeepOptions, deleteKeepOptions } from "./deleteChoices"

const values = (options: { value: string | null }[]) => options.map((option) => option.value)

const WEB = "https://www.youtube.com/watch?v=abc"
const UPLOAD = "upload:3:9f2c"

const web = (media_type: string) => ({ media_type, url: WEB })
const upload = (media_type: string) => ({ media_type, url: UPLOAD })

describe("deleteKeepOptions", () => {
  it.each([
    ["VIDEO", 3, ["TRANSCRIPT", "STREAM", null]],
    ["AUDIO", 3, ["TRANSCRIPT", "STREAM", null]],
    ["VIDEO", 0, ["STREAM", null]],
    ["TRANSCRIPT", 3, ["STREAM", null]],
    ["STREAM", 0, []],
  ])("offers a %s item with %i passages %o, least destructive first", (type, blocks, expected) => {
    expect(values(deleteKeepOptions({ ...web(type), transcript_block_count: blocks }))).toEqual(
      expected
    )
  })

  it.each(["VIDEO", "AUDIO"])("can keep only the transcript of an uploaded %s", (type) => {
    const options = deleteKeepOptions({ ...upload(type), transcript_block_count: 3 })

    expect(options.map(({ label, hint }) => [label, hint])).toEqual([
      ["Keep the transcript", "The file is deleted. The transcript stays searchable."],
      ["Delete", "It leaves your library."],
    ])
    expect(values(options)).toEqual(["TRANSCRIPT", null])
  })

  it.each([
    ["VIDEO", 0],
    ["AUDIO", 0],
    ["TRANSCRIPT", 3],
  ])("has no choice for an uploaded %s item with %i passages", (type, blocks) => {
    expect(deleteKeepOptions({ ...upload(type), transcript_block_count: blocks })).toEqual([])
  })
})

describe("bulkDeleteKeepOptions", () => {
  it("keeps transcripts across a selection with any downloaded media", () => {
    expect(values(bulkDeleteKeepOptions([web("STREAM"), web("AUDIO")]))).toEqual(
      ["TRANSCRIPT", "STREAM", null]
    )
  })

  it("can only keep transcript-only items for streaming", () => {
    expect(values(bulkDeleteKeepOptions([web("TRANSCRIPT")]))).toEqual(["STREAM", null])
  })

  it("has nothing to keep of stream-only items", () => {
    expect(bulkDeleteKeepOptions([web("STREAM")])).toEqual([])
  })

  it("keeps transcripts of uploads, but never for streaming", () => {
    const options = bulkDeleteKeepOptions([upload("TRANSCRIPT"), upload("VIDEO")])

    expect(values(options)).toEqual(["TRANSCRIPT", null])
    expect(options[0].label).toBe("Keep transcripts")
    expect(options[0].hint).toBe(
      "Files are deleted. Uploads without a transcript stay as they are."
    )
  })

  it("has nothing to keep of transcript-only uploads", () => {
    expect(bulkDeleteKeepOptions([upload("TRANSCRIPT"), upload("TRANSCRIPT")])).toEqual([])
  })

  it.each(["VIDEO", "TRANSCRIPT", "STREAM"])(
    "lets the other items decide when uploads are mixed with a %s one",
    (type) => {
      expect(bulkDeleteKeepOptions([upload("AUDIO"), web(type)])).toEqual(
        bulkDeleteKeepOptions([web(type)])
      )
    }
  )
})
