"use client"

import { useState } from "react"
import { ChevronDownIcon, ViewColumnsIcon } from "@heroicons/react/20/solid"

import { Checkbox } from "@/components/ui/checkbox"
import { Popover, PopoverContent, PopoverTrigger } from "@/components/ui/popover"
import { BREAKPOINT_QUERY } from "@/app/_components/data/DataTable"
import type { Breakpoint } from "@/app/_components/data/DataTable"
import { MEDIA_COLUMN_OPTIONS } from "@/app/_components/media/columns"
import type { MediaColumnOption } from "@/app/_components/media/columns"
import { useColumnVisibility } from "@/app/_hooks/useColumnVisibility"

const BREAKPOINTS = Object.keys(BREAKPOINT_QUERY) as Breakpoint[]

function shownAtCurrentWidth(): Record<Breakpoint, boolean> {
  return Object.fromEntries(
    BREAKPOINTS.map((bp) => {
      const query = BREAKPOINT_QUERY[bp]
      return [bp, query === null || window.matchMedia(query).matches]
    }),
  ) as Record<Breakpoint, boolean>
}

/**
 * Column picker for the media tables.
 *
 * A box shows whether the column is on screen right now, so an untouched
 * column follows its breakpoint. Setting a box back to that state removes the
 * override rather than storing it, so a column unticked and re-ticked on a
 * wide screen still drops out on a narrow one, as it did before.
 *
 * Hidden below `sm`, where the table is a list of cards that ignores it.
 */
export function ColumnsPopover() {
  const [open, setOpen] = useState(false)
  const [autoShown, setAutoShown] = useState<Record<Breakpoint, boolean> | null>(null)
  const [visibility, setVisibility] = useColumnVisibility()
  const customised = Object.keys(visibility).length > 0

  const handleOpenChange = (next: boolean) => {
    if (next) setAutoShown(shownAtCurrentWidth())
    setOpen(next)
  }

  const isChecked = (option: MediaColumnOption) =>
    visibility[option.key] ?? autoShown?.[option.breakpoint] ?? true

  const toggle = (option: MediaColumnOption, checked: boolean) => {
    const next: Record<string, boolean> = { ...visibility }
    if (checked === (autoShown?.[option.breakpoint] ?? true)) delete next[option.key]
    else next[option.key] = checked
    setVisibility(next)
  }

  return (
    <Popover open={open} onOpenChange={handleOpenChange}>
      <PopoverTrigger asChild>
        <button
          className="hidden sm:inline-flex items-center gap-1.5 px-2.5 py-1 rounded-md text-xs font-mono transition-colors bg-bg-surface text-text-muted hover:text-text-secondary border border-border"
          title="Choose which table columns to show"
        >
          <ViewColumnsIcon className="h-3.5 w-3.5" />
          <span>Columns</span>
          <ChevronDownIcon
            className={`h-3 w-3 transition-transform ${open ? "rotate-180" : ""}`}
          />
        </button>
      </PopoverTrigger>
      <PopoverContent align="start" className="w-48 p-1">
        {MEDIA_COLUMN_OPTIONS.map((option) => (
          <label
            key={option.key}
            className="flex items-center gap-2 px-2 py-1.5 rounded text-xs font-mono text-text-secondary hover:bg-bg-surface cursor-pointer"
          >
            <Checkbox
              checked={isChecked(option)}
              onCheckedChange={(checked) => toggle(option, checked === true)}
            />
            {option.label}
          </label>
        ))}
        {customised && (
          <div className="mt-1 border-t border-border pt-1">
            <button
              onClick={() => setVisibility({})}
              className="w-full px-2 py-1.5 rounded text-xs font-mono text-text-secondary hover:bg-bg-surface hover:text-status-error transition-colors"
            >
              Reset
            </button>
          </div>
        )}
      </PopoverContent>
    </Popover>
  )
}
