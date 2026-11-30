// @vitest-environment jsdom
import { afterEach, describe, expect, it } from "vitest"
import { cleanup, render } from "@testing-library/react"

import { DataTable } from "./DataTable"
import type { Column, ColumnVisibility } from "./DataTable"

afterEach(cleanup)

type Row = { id: number }

const COLUMNS: Column<Row>[] = [
  { key: "title", label: "Title", render: () => "t" },
  { key: "rating", label: "Rating", breakpoint: "lg", render: () => "r" },
  { key: "duration", label: "Duration", breakpoint: "md", render: () => "d" },
]

function renderTable(rows: Row[], columnVisibility?: ColumnVisibility) {
  const { container } = render(
    <DataTable
      columns={COLUMNS}
      rows={rows}
      loading={false}
      emptyMessage="empty"
      getRowKey={(row) => row.id}
      columnVisibility={columnVisibility}
    />,
  )
  return container.querySelector("table")!
}

const header = (table: HTMLTableElement, label: string) =>
  [...table.querySelectorAll("th")].find((th) => th.textContent === label)

describe("DataTable columnVisibility", () => {
  it("leaves each column on its breakpoint by default", () => {
    const table = renderTable([{ id: 1 }])

    expect(header(table, "Rating")!.className).toContain("hidden lg:table-cell")
    expect(header(table, "Duration")!.className).toContain("hidden md:table-cell")
  })

  it("shows a true column at every width and drops a false one", () => {
    const table = renderTable([{ id: 1 }], { rating: true, duration: false })

    expect(header(table, "Rating")!.className).not.toContain("hidden")
    expect(header(table, "Duration")).toBeUndefined()

    const cells = [...table.querySelectorAll("tbody td")]
    expect(cells.map((td) => td.textContent)).toEqual(["t", "r"])
    expect(cells[1].className).not.toContain("hidden")
  })

  it("spans the empty message across the columns still shown", () => {
    const table = renderTable([], { duration: false })

    expect(table.querySelector("tbody td")!.getAttribute("colspan")).toBe("2")
  })
})
