"use client"

import React from "react"
import { cn } from "@/lib/utils"
import type { Column } from "./DataTable"

export type IconComponent = React.ComponentType<{
  className?: string
  title?: string
}>

export type ActionDescriptor<T> = {
  /** Stable id — also the React key and the table column key. */
  key: string
  title: string | ((row: T) => string)
  icon?: IconComponent
  /** Icon shown in the column header, when it differs from the row icon. */
  headerIcon?: IconComponent
  onClick?: (row: T) => void
  /**
   * The action doesn't apply to this row, e.g. a clip of an item with no file. A table
   * draws it grayed, so the column under its header icon keeps one cell per row; cards
   * and the ⋯ menu, which have no header, leave it out.
   */
  unavailable?: (row: T) => boolean
  /** Tooltip on the grayed table cell — say why the action doesn't apply. */
  unavailableTitle?: string | ((row: T) => string)
  disabled?: (row: T) => boolean
  /** Tooltip shown instead of `title` while disabled — say *why* it's disabled. */
  disabledTitle?: string | ((row: T) => string)
  /** Hover/background classes for the button itself. */
  buttonClassName?: string
  /** Colour classes for the icon. Deliberately never a size — see ActionList. */
  iconClassName?: string
  /**
   * Escape hatch for actions that aren't a plain icon button (TranscriptStatus,
   * which swaps icons on hover and carries inline progress text).
   */
  render?: (row: T) => React.ReactNode
}

const resolve = <T,>(value: string | ((row: T) => string), row: T) =>
  typeof value === "function" ? value(row) : value

/**
 * One action button. Always stops propagation: every surface that renders these
 * also makes the row or card itself clickable, and an action must never start
 * playback as a side effect.
 */
export function ActionIconButton<T>({
  action,
  row,
}: {
  action: ActionDescriptor<T>
  row: T
}) {
  const Icon = action.icon
  const disabled = action.disabled?.(row) ?? false
  const title =
    disabled && action.disabledTitle
      ? resolve(action.disabledTitle, row)
      : resolve(action.title, row)

  return (
    <button
      onClick={(e) => {
        e.stopPropagation()
        if (!disabled) action.onClick?.(row)
      }}
      disabled={disabled}
      title={title}
      className={cn(
        "p-1 rounded transition-colors disabled:opacity-30 disabled:cursor-default",
        action.buttonClassName,
      )}
    >
      {Icon ? <Icon className={action.iconClassName} /> : null}
    </button>
  )
}

function ActionControl<T>({ action, row }: { action: ActionDescriptor<T>; row: T }) {
  if (!action.render) return <ActionIconButton action={action} row={row} />
  // Custom renderers may include non-button elements; the wrapper keeps a stray
  // click on those from reaching the row underneath.
  return <span onClick={(e) => e.stopPropagation()}>{action.render(row)}</span>
}

/** The header icon, grayed and inert, standing in for an action this row can't use. */
function UnavailableAction<T>({ action, row }: { action: ActionDescriptor<T>; row: T }) {
  return (
    <ActionIconButton
      row={row}
      action={{
        key: action.key,
        title: action.title,
        icon: action.headerIcon ?? action.icon,
        disabled: () => true,
        disabledTitle: action.unavailableTitle,
        iconClassName: "text-text-muted",
      }}
    />
  )
}

/**
 * Renders a descriptor list as a bare fragment — the caller supplies the flex
 * container *and* the icon size. Leaves out actions `unavailable` for the row.
 *
 * Icon sizing is deliberately not set here. The same action list renders at
 * h-4 in a table cell, h-3.5 in a mobile row and grid strip, and h-5 in the
 * touch popover; containers set it with `[&_svg]:h-4 [&_svg]:w-4`. Sizing icons
 * individually is exactly how the table and grid copies of this code drifted
 * apart in the first place.
 */
export function ActionList<T>({
  actions,
  row,
}: {
  actions: ActionDescriptor<T>[]
  row: T
}) {
  return (
    <>
      {actions.map((action) =>
        action.unavailable?.(row) ? null : (
          <ActionControl key={action.key} action={action} row={row} />
        ),
      )}
    </>
  )
}

const actionCell = "[&_svg]:h-4 [&_svg]:w-4 whitespace-nowrap"

/**
 * A table's actions, one column each, headed by the action's icon.
 *
 * Separate columns rather than one strip under a strip of header icons: the table
 * then sizes every header and its cells together, so an icon stays under its header
 * whatever a row draws there — a grayed stand-in, a transcript count, or nothing.
 * Neighbouring cells pad 2px each, a 4px gap between icons; the outer edges keep the
 * table's own cell padding.
 */
export function actionColumns<T>(actions: ActionDescriptor<T>[]): Column<T>[] {
  return actions.map((action, index) => {
    const padding = cn(
      index > 0 && "pl-0.5 md:pl-0.5",
      index < actions.length - 1 && "pr-0.5 md:pr-0.5",
    )
    const Icon = action.headerIcon ?? action.icon
    return {
      key: `action:${action.key}`,
      label: Icon ? (
        <span className="p-1">
          <Icon title={typeof action.title === "function" ? action.key : action.title} />
        </span>
      ) : null,
      stopRowClick: true,
      mobile: "hidden",
      thClassName: cn(actionCell, padding),
      tdClassName: cn(actionCell, padding),
      // Flex: inline in a bare cell, a button sits on the text baseline and grows the
      // row by the descender.
      render: (row) => (
        <div className="flex items-center">
          {action.unavailable?.(row) ? (
            <UnavailableAction action={action} row={row} />
          ) : (
            <ActionControl action={action} row={row} />
          )}
        </div>
      ),
    }
  })
}
