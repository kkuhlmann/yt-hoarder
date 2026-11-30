import { describe, expect, it } from "vitest"

import { parseColumnVisibility } from "./useColumnVisibility"

describe("parseColumnVisibility", () => {
  it("reads nothing stored as no overrides", () => {
    expect(parseColumnVisibility(null)).toEqual({})
    expect(parseColumnVisibility("")).toEqual({})
  })

  it("ignores storage that isn't an object of booleans", () => {
    expect(parseColumnVisibility("{not json")).toEqual({})
    expect(parseColumnVisibility("[true]")).toEqual({})
    expect(parseColumnVisibility("null")).toEqual({})
    expect(parseColumnVisibility('{"rating": true, "channel": "no", "plays": 0}')).toEqual({
      rating: true,
    })
  })

  it("keeps both kinds of override", () => {
    expect(parseColumnVisibility('{"rating": true, "channel": false}')).toEqual({
      rating: true,
      channel: false,
    })
  })
})
