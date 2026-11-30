"use client"

import { useCallback, useMemo } from "react"

import type { ColumnVisibility } from "@/app/_components/data/DataTable"
import { useStoredValue, writeStored } from "./useStoredValue"

/**
 * One key for every media table (library, transcripts, playlist detail, tag
 * mix): they show the same columns, so which ones to show is one question.
 */
const STORAGE_KEY = "mediaColumns"

export function parseColumnVisibility(raw: string | null): ColumnVisibility {
  if (!raw) return {}
  let parsed: unknown
  try {
    parsed = JSON.parse(raw)
  } catch {
    return {}
  }
  if (typeof parsed !== "object" || parsed === null || Array.isArray(parsed)) return {}
  return Object.fromEntries(
    Object.entries(parsed).filter(([, value]) => typeof value === "boolean"),
  )
}

/**
 * The media tables' column overrides, persisted in localStorage. Read as the
 * raw string, since useStoredValue compares snapshots with Object.is and a
 * freshly parsed object would never compare equal.
 */
export function useColumnVisibility(): readonly [
  ColumnVisibility,
  (next: ColumnVisibility) => void,
] {
  const raw = useStoredValue(() => localStorage.getItem(STORAGE_KEY) ?? "", "")
  const visibility = useMemo(() => parseColumnVisibility(raw), [raw])

  const setVisibility = useCallback(
    (next: ColumnVisibility) => writeStored(STORAGE_KEY, JSON.stringify(next)),
    [],
  )

  return [visibility, setVisibility] as const
}
