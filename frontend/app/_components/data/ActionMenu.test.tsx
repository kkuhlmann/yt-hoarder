// @vitest-environment jsdom
import { afterEach, describe, expect, it } from "vitest"
import { cleanup, fireEvent, render, screen } from "@testing-library/react"

import { ActionMenu } from "./ActionMenu"

afterEach(cleanup)

function openMenu() {
  render(
    <ActionMenu
      actions={
        <>
          <button>Plain</button>
          <button data-action-menu-keep-open="">
            <span>Nested</span>
          </button>
        </>
      }
    />,
  )
  fireEvent.click(screen.getByLabelText("Actions"))
}

describe("ActionMenu", () => {
  it("closes when an action is tapped", () => {
    openMenu()

    fireEvent.click(screen.getByText("Plain"))
    expect(screen.queryByText("Plain")).toBeNull()
  })

  it("stays open for an action that opens a popover of its own", () => {
    openMenu()

    fireEvent.click(screen.getByText("Nested"))
    expect(screen.getByText("Plain")).toBeTruthy()
  })
})
