// @vitest-environment jsdom
import { afterEach, describe, expect, it } from "vitest"
import { cleanup, render, screen } from "@testing-library/react"

import { TaskErrorDetails } from "./TaskErrorDetails"

afterEach(cleanup)

describe("TaskErrorDetails", () => {
  it("links a web address", () => {
    render(<TaskErrorDetails url="https://example.com/a" message={null} />)

    expect(screen.getAllByRole("link")).toHaveLength(2)
  })

  it("shows an upload's address without a link", () => {
    render(<TaskErrorDetails url="upload:3:9f2c" message={null} />)

    expect(screen.getByText("upload:3:9f2c")).toBeTruthy()
    expect(screen.queryByRole("link")).toBeNull()
  })
})
