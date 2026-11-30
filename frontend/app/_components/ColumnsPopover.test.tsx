// @vitest-environment jsdom
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest"
import { cleanup, fireEvent, render, screen } from "@testing-library/react"

import { ColumnsPopover } from "./ColumnsPopover"

const STORAGE_KEY = "mediaColumns"

// Node's own experimental localStorage global shadows jsdom's and is unusable without
// --localstorage-file, so each test gets a plain in-memory one.
beforeEach(() => {
  const items = new Map<string, string>()
  vi.stubGlobal("localStorage", {
    getItem: (key: string) => items.get(key) ?? null,
    setItem: (key: string, value: string) => items.set(key, value),
  })
  // A window between md and lg: Duration is on screen, Rating is not.
  const wide = new Set(["(min-width: 40rem)", "(min-width: 48rem)"])
  vi.stubGlobal("matchMedia", (query: string) => ({ matches: wide.has(query) }))
})
afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
})

const stored = () => JSON.parse(localStorage.getItem(STORAGE_KEY) ?? "{}")
const box = (name: string) => screen.getByRole("checkbox", { name })

function openPopover() {
  render(<ColumnsPopover />)
  fireEvent.click(screen.getByTitle("Choose which table columns to show"))
}

describe("ColumnsPopover", () => {
  it("ticks what the current width shows", () => {
    openPopover()

    expect(box("Channel").getAttribute("aria-checked")).toBe("true")
    expect(box("Duration").getAttribute("aria-checked")).toBe("true")
    expect(box("Rating").getAttribute("aria-checked")).toBe("false")
  })

  it("stores a change, and drops it again once it matches the width", () => {
    openPopover()

    fireEvent.click(box("Rating"))
    expect(stored()).toEqual({ rating: true })
    expect(box("Rating").getAttribute("aria-checked")).toBe("true")

    fireEvent.click(box("Rating"))
    expect(stored()).toEqual({})
    expect(box("Rating").getAttribute("aria-checked")).toBe("false")
  })

  it("offers Reset only while something is changed, and clears it all", () => {
    openPopover()
    expect(screen.queryByText("Reset")).toBeNull()

    fireEvent.click(box("Channel"))
    fireEvent.click(box("Rating"))
    expect(stored()).toEqual({ channel: false, rating: true })

    fireEvent.click(screen.getByText("Reset"))
    expect(stored()).toEqual({})
    expect(box("Channel").getAttribute("aria-checked")).toBe("true")
  })
})
