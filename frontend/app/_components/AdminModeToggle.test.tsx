// @vitest-environment jsdom
import { afterEach, describe, expect, it, vi } from "vitest"
import { cleanup, render, screen } from "@testing-library/react"
import { AdminModeToggle } from "./AdminModeToggle"

afterEach(cleanup)

describe("AdminModeToggle", () => {
  // The warning colour can't reach 4.5:1 on its own 20% tint in most light themes, so the
  // label stays at text-primary and the border carries the warning.
  it("labels the active state in the primary text colour", () => {
    render(<AdminModeToggle active onToggle={vi.fn()} />)
    const button = screen.getByRole("button", { name: /admin/i })
    expect(button.className).toContain("text-text-primary")
    expect(button.className).not.toContain("text-status-warning")
    expect(button.className).toContain("border-status-warning")
  })

  it("toggles on click", () => {
    const onToggle = vi.fn()
    render(<AdminModeToggle active={false} onToggle={onToggle} />)
    screen.getByRole("button").click()
    expect(onToggle).toHaveBeenCalledOnce()
  })
})
