import { describe, expect, it } from "vitest"
import { parseDateKey } from "@/app/lib/timezone"
import { heatmapRange } from "./CalendarHeatmap"

function daysBetween(startKey: string, endKey: string): number {
  return Math.round((parseDateKey(endKey).getTime() - parseDateKey(startKey).getTime()) / 86_400_000)
}

describe("heatmapRange", () => {
  it.each(["2026-11-30", "2026-03-29", "2025-01-01", "2024-02-29"])(
    "starts on a Sunday and spans about a year on desktop, ending %s",
    (endKey) => {
      const { startKey, endKey: end } = heatmapRange(endKey, false)
      expect(end).toBe(endKey)
      expect(parseDateKey(startKey).getDay()).toBe(0)
      expect(daysBetween(startKey, endKey)).toBeGreaterThanOrEqual(363)
      expect(daysBetween(startKey, endKey)).toBeLessThanOrEqual(369)
    }
  )

  it("spans about 13 weeks on mobile", () => {
    const { startKey } = heatmapRange("2026-11-30", true)
    expect(parseDateKey(startKey).getDay()).toBe(0)
    expect(daysBetween(startKey, "2026-11-30")).toBeGreaterThanOrEqual(90)
    expect(daysBetween(startKey, "2026-11-30")).toBeLessThanOrEqual(96)
  })
})
