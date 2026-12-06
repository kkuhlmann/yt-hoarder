import { describe, expect, it } from "vitest"
import { GEO_DEFAULT_COLORS, parseStoredGeoColors } from "./geoColors"

describe("parseStoredGeoColors", () => {
  it("falls back to the defaults when nothing is stored", () => {
    expect(parseStoredGeoColors(null)).toEqual(GEO_DEFAULT_COLORS)
    expect(parseStoredGeoColors("not json")).toEqual(GEO_DEFAULT_COLORS)
  })

  it("keeps colours the user picked", () => {
    const stored = JSON.stringify({ primary: "#123456", secondary: "#abcdef", accent: "#00ff00" })
    expect(parseStoredGeoColors(stored)).toEqual({ primary: "#123456", secondary: "#abcdef", accent: "#00ff00" })
  })

  // The picker saves all three colours whenever one changes, so most stored primaries are the
  // retired default rather than a choice; that pink fails AA on the theme's pale surfaces.
  it("replaces the retired default primary with the current one", () => {
    const stored = JSON.stringify({ primary: "#FF1493", secondary: "#abcdef", accent: "#00bfff" })
    expect(parseStoredGeoColors(stored)).toEqual({ ...GEO_DEFAULT_COLORS, secondary: "#abcdef" })
  })
})
