"use client"

import { type ReactElement, useState } from "react"
import {
  ArrowUpCircleIcon,
  ClockIcon,
  NoSymbolIcon,
  XMarkIcon,
} from "@heroicons/react/20/solid"
import { Button } from "@/components/ui/button"
import { Popover, PopoverContent, PopoverTrigger } from "@/components/ui/popover"
import type { MediaActions } from "@/app/_hooks/useMediaActions"
import { type UpgradeStarted, useMediaUpgrade } from "@/app/_hooks/useMediaUpgrade"
import { useCloseActionMenu } from "@/app/_components/data/ActionMenu"
import {
  AUDIO_QUALITY_OPTIONS,
  MediaModeSelector,
  QUALITY_OPTIONS,
  QUALITY_SELECT_CLASS,
} from "@/app/_components/downloadOptions"
import { UPGRADE_LABELS, type UpgradeTarget, upgradeTargets } from "@/app/lib/mediaUpgrade"
import { isWebUrl } from "@/app/lib/webUrl"
import type { UpgradeTask } from "@/app/types/DownloadsOptions"
import { ProgressRing } from "./ProgressRing"

type Item = { url: string; media_type: string; upgrade_task?: UpgradeTask | null }

const RUNNING = new Set(["RESOLVING", "QUEUED", "IN_PROGRESS", "POSTPROCESSING", "RETRY"])
const ENDED = new Set(["FAILED", "CANCELLED"])

/** The download changing the item, when there is one to show: running, failed or cancelled. */
export function shownUpgradeTask(item: Item): UpgradeTask | null {
  const task = item.upgrade_task
  return task && (RUNNING.has(task.status) || ENDED.has(task.status)) ? task : null
}

const QUALITIES: Partial<Record<UpgradeTarget, { value: string; label: string }[]>> = {
  VIDEO: QUALITY_OPTIONS,
  AUDIO: AUDIO_QUALITY_OPTIONS,
}

/** What to keep of the item and at what quality, sent together by the submit button. */
function UpgradeForm({
  item,
  disabled,
  onSubmit,
}: {
  item: Item
  disabled: boolean
  onSubmit: (target: UpgradeTarget, quality: string) => void
}) {
  const targets = upgradeTargets(item.media_type)
  const [target, setTarget] = useState<UpgradeTarget>(targets[0])
  const [quality, setQuality] = useState("BEST")
  const qualities = QUALITIES[target]

  return (
    <div className="flex flex-col items-start gap-2">
      <MediaModeSelector
        value={target}
        modes={targets}
        onChange={(mode) => {
          setTarget(mode as UpgradeTarget)
          setQuality("BEST")
        }}
      />
      {qualities && (
        <select
          value={quality}
          onChange={(e) => setQuality(e.target.value)}
          aria-label={target === "VIDEO" ? "Video quality" : "Audio quality"}
          className={QUALITY_SELECT_CLASS}
        >
          {qualities.map((q) => (
            <option key={q.value} value={q.value}>
              {q.label}
            </option>
          ))}
        </select>
      )}
      <button
        type="button"
        disabled={disabled}
        onClick={() => onSubmit(target, quality)}
        className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-md text-sm font-mono border border-matrix/40 text-matrix hover:bg-matrix/10 transition-colors disabled:opacity-40"
      >
        <ArrowUpCircleIcon className="h-4 w-4" />
        {UPGRADE_LABELS[target]}
      </button>
    </div>
  )
}

type OnStarted = (target: UpgradeTarget, started: UpgradeStarted) => void

/**
 * The form in a popover, opened by `trigger` (told whether a request is in flight).
 *
 * Submits through its own hook, like OfflineDownloadButton, so no surface has to wire a
 * handler through buildMediaActions for it. `onStarted` hears what the server accepted,
 * for the surface to show the change before its next poll.
 */
function UpgradePopover({
  item,
  onStarted,
  note,
  trigger,
}: {
  item: Item
  onStarted?: OnStarted
  note?: string
  trigger: (disabled: boolean) => ReactElement
}) {
  const [open, setOpen] = useState(false)
  const closeActionMenu = useCloseActionMenu()
  const { upgrade, pending } = useMediaUpgrade()

  return (
    <Popover open={open} onOpenChange={setOpen}>
      <PopoverTrigger asChild>{trigger(pending !== null)}</PopoverTrigger>
      <PopoverContent
        align="end"
        className="w-auto p-3"
        data-action-menu-keep-open=""
        onClick={(e) => e.stopPropagation()}
      >
        {note && <p className="mb-2 text-xs font-mono text-text-muted">{note}</p>}
        <UpgradeForm
          item={item}
          disabled={pending !== null}
          onSubmit={(target, quality) => {
            setOpen(false)
            closeActionMenu()
            void upgrade(item.url, item.media_type, target, quality).then((started) => {
              if (started) onStarted?.(target, started)
            })
          }}
        />
      </PopoverContent>
    </Popover>
  )
}

/** A row action: downloads a stream-only or transcript-only item. */
export function UpgradeMediaButton({ row, onStarted }: { row: Item; onStarted?: OnStarted }) {
  if (!isWebUrl(row.url) || upgradeTargets(row.media_type).length === 0) return null

  return (
    <UpgradePopover
      item={row}
      onStarted={onStarted}
      trigger={(disabled) => (
        <button
          onClick={(e) => e.stopPropagation()}
          disabled={disabled}
          // Inside the touch ⋯ menu, which must stay open under this popover (ActionMenu).
          data-action-menu-keep-open=""
          className="p-1 rounded hover:bg-matrix/20 transition-colors inline-flex disabled:opacity-30"
          title="Download this item"
        >
          <ArrowUpCircleIcon className="text-text-muted hover:text-matrix" />
        </button>
      )}
    />
  )
}

/**
 * The ⬆ cell: the download changing the item while there is one, else the upgrade menu.
 *
 * Like TranscriptStatus, the progress doubles as the cancel (and a failure as the retry)
 * for the owner or an admin; anyone else sees the state alone.
 */
export function UpgradeStatus({
  row,
  canManage,
  actions,
}: {
  row: Item & { media_details_id: number }
  canManage: boolean
  actions: Pick<MediaActions, "cancelTask" | "retryTask" | "markUpgradeQueued">
}) {
  const task = shownUpgradeTask(row)
  if (!task) {
    return (
      <UpgradeMediaButton
        row={row}
        onStarted={(target, started) => {
          if (started.inPlaceMediaId === row.media_details_id) {
            actions.markUpgradeQueued(row.media_details_id, target, started.taskId)
          }
        }}
      />
    )
  }
  const what = task.media_type === "VIDEO" ? "video" : "audio"

  if (ENDED.has(task.status)) {
    const icon =
      task.status === "FAILED" ? (
        <XMarkIcon className="text-status-error" />
      ) : (
        <NoSymbolIcon className="text-text-muted" />
      )
    const failed = `Download of the ${what} ${task.status === "FAILED" ? "failed" : "was cancelled"}`
    if (!canManage || task.record_id === null) {
      return (
        <span className="p-1 inline-flex" title={failed}>
          {icon}
        </span>
      )
    }
    const recordId = task.record_id
    return (
      <button
        onClick={(e) => {
          e.stopPropagation()
          void actions.retryTask(recordId)
        }}
        className="p-1 rounded hover:bg-bg-surface transition-colors inline-flex"
        title={`${failed}: retry`}
      >
        {icon}
      </button>
    )
  }

  const pct = Math.floor(task.progress ?? 0)
  const working = task.status === "IN_PROGRESS" || task.status === "POSTPROCESSING"
  const state = working ? <ProgressRing percent={pct} /> : <ClockIcon className="text-status-queued" />
  const label = working ? `Downloading the ${what}… ${pct}%` : `The ${what} download is queued`
  if (!canManage || !task.task_id) {
    return (
      <span className="p-1 inline-flex items-center" title={label}>
        {state}
      </span>
    )
  }
  return (
    <button
      onClick={(e) => {
        e.stopPropagation()
        void actions.cancelTask(task.task_id)
      }}
      className="group/upgrade relative p-1 rounded hover:bg-status-warning/20 transition-colors inline-flex items-center"
      title={`${label}: cancel`}
    >
      {/* In flow and invisible, not hidden, so the X overlays it without the width moving. */}
      <span className="inline-flex group-hover/upgrade:invisible">{state}</span>
      <span className="absolute inset-0 hidden items-center justify-center group-hover/upgrade:flex">
        <XMarkIcon className="text-status-warning" />
      </span>
    </button>
  )
}

/**
 * The same menu behind a Download button, for the header of the item's own page; the
 * download's progress in its place while it runs.
 */
export function UpgradeMediaPageButton({ item, onStarted }: { item: Item; onStarted?: OnStarted }) {
  if (!isWebUrl(item.url) || upgradeTargets(item.media_type).length === 0) return null
  const task = shownUpgradeTask(item)

  if (task && RUNNING.has(task.status)) {
    const video = task.media_type === "VIDEO"
    const pct = Math.floor(task.progress ?? 0)
    const working = task.status === "IN_PROGRESS" || task.status === "POSTPROCESSING"
    return (
      <Button variant="outline" size="sm" disabled className="gap-2">
        {working ? <ProgressRing percent={pct} /> : <ClockIcon className="animate-pulse" />}
        {working
          ? `Downloading the ${video ? "video" : "audio"}… ${pct}%`
          : `${video ? "Video" : "Audio"} download queued`}
      </Button>
    )
  }

  return (
    <UpgradePopover
      item={item}
      onStarted={onStarted}
      note={item.media_type === "STREAM" ? "Nothing is downloaded." : "Only the transcript is kept."}
      trigger={(disabled) => (
        <Button
          variant="outline"
          size="sm"
          disabled={disabled}
          className="gap-2"
          title="Download this item; it becomes the item when it finishes"
        >
          <ArrowUpCircleIcon />
          Download
        </Button>
      )}
    />
  )
}
