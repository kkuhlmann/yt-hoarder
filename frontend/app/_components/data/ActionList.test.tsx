// @vitest-environment jsdom
import { afterEach, describe, expect, it, vi } from "vitest"
import { cleanup, render } from "@testing-library/react"

import { ActionList, actionColumns } from "./ActionList"
import type { ActionDescriptor } from "./ActionList"
import { DataTable } from "./DataTable"

afterEach(cleanup)

type Row = { id: number; hasFile: boolean }

const Icon = () => <svg />

const ACTIONS: ActionDescriptor<Row>[] = [
  { key: "tags", title: "Edit tags", icon: Icon, onClick: vi.fn() },
  {
    key: "clip",
    title: "Create clip",
    icon: Icon,
    onClick: vi.fn(),
    unavailable: (row) => !row.hasFile,
    unavailableTitle: "No file to clip",
  },
  { key: "delete", title: "Delete", icon: Icon, onClick: vi.fn() },
]

const ROWS: Row[] = [
  { id: 1, hasFile: true },
  { id: 2, hasFile: false },
]

describe("actionColumns", () => {
  it("gives every action a cell in every row, under its own header", () => {
    const { container } = render(
      <DataTable
        columns={actionColumns(ACTIONS)}
        rows={ROWS}
        loading={false}
        emptyMessage="empty"
        getRowKey={(row) => row.id}
      />,
    )
    const table = container.querySelector("table")!

    expect(table.querySelectorAll("thead th")).toHaveLength(ACTIONS.length)
    for (const tr of table.querySelectorAll("tbody tr")) {
      expect(tr.querySelectorAll("td")).toHaveLength(ACTIONS.length)
    }
  })

  it("grays out an action the row can't use, saying why", () => {
    const { container } = render(
      <DataTable
        columns={actionColumns(ACTIONS)}
        rows={[ROWS[1]]}
        loading={false}
        emptyMessage="empty"
        getRowKey={(row) => row.id}
      />,
    )
    const clipCell = container.querySelectorAll("tbody td")[1]
    const button = clipCell.querySelector("button")!

    expect(button.disabled).toBe(true)
    expect(button.title).toBe("No file to clip")
  })
})

describe("ActionList", () => {
  it("leaves out an action the row can't use", () => {
    const { container } = render(<ActionList actions={ACTIONS} row={ROWS[1]} />)

    expect([...container.querySelectorAll("button")].map((b) => b.title)).toEqual([
      "Edit tags",
      "Delete",
    ])
  })
})
