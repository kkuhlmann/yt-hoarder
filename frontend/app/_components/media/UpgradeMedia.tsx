"use client"

import { useState } from "react"
import { ArrowUpCircleIcon, BookOpenIcon } from "@heroicons/react/20/solid"
import { Popover, PopoverContent, PopoverTrigger } from "@/components/ui/popover"
import { useMediaUpgrade } from "@/app/_hooks/useMediaUpgrade"
import { useCloseActionMenu } from "@/app/_components/data/ActionMenu"
import {
  AUDIO_QUALITY_OPTIONS,
  MediaModeSelector,
  QUALITY_OPTIONS,
} from "@/app/_components/downloadOptions"
import { UPGRADE_LABELS, type UpgradeTarget, upgradeTargets } from "@/app/lib/mediaUpgrade"

type Item = { url: string; media_type: string }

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
          className="px-3 py-1.5 rounded-md text-sm font-mono bg-bg-surface border border-border text-text-secondary cursor-pointer"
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

/**
 * A row action: downloads a stream-only or transcript-only item.
 *
 * Reads its own state, like OfflineDownloadButton, so no list surface has to wire a
 * handler through buildMediaActions for it.
 */
export function UpgradeMediaButton({ row }: { row: Item }) {
  const [open, setOpen] = useState(false)
  const closeActionMenu = useCloseActionMenu()
  const { upgrade, pending } = useMediaUpgrade()
  if (upgradeTargets(row.media_type).length === 0) return null

  return (
    <Popover open={open} onOpenChange={setOpen}>
      <PopoverTrigger asChild>
        <button
          onClick={(e) => e.stopPropagation()}
          disabled={pending !== null}
          // Inside the touch ⋯ menu, which must stay open under this popover (ActionMenu).
          data-action-menu-keep-open=""
          className="p-1 rounded hover:bg-matrix/20 transition-colors inline-flex disabled:opacity-30"
          title="Download this item"
        >
          <ArrowUpCircleIcon className="text-text-muted hover:text-matrix" />
        </button>
      </PopoverTrigger>
      <PopoverContent
        align="end"
        className="w-auto p-3"
        data-action-menu-keep-open=""
        onClick={(e) => e.stopPropagation()}
      >
        <UpgradeForm
          item={row}
          disabled={pending !== null}
          onSubmit={(target, quality) => {
            setOpen(false)
            closeActionMenu()
            void upgrade(row.url, row.media_type, target, quality)
          }}
        />
      </PopoverContent>
    </Popover>
  )
}

/** The same form inline, for the item's own page. */
export function UpgradeMediaControls({ item }: { item: Item }) {
  const { upgrade, pending } = useMediaUpgrade()
  if (upgradeTargets(item.media_type).length === 0) return null

  return (
    <div className="flex flex-col gap-2">
      <span className="text-xs font-mono text-text-muted">
        {item.media_type === "STREAM" ? "Nothing is downloaded." : "Only the transcript is kept."}
      </span>
      <UpgradeForm
        item={item}
        disabled={pending !== null}
        onSubmit={(target, quality) => void upgrade(item.url, item.media_type, target, quality)}
      />
    </div>
  )
}

/**
 * A stream-only row's Generate transcript action. It has no file to transcribe, so this
 * indexes the URL as a transcript-only item, which the stream-only row then hides behind.
 */
export function StreamTranscriptButton({ row }: { row: Item }) {
  const { upgrade, pending } = useMediaUpgrade()

  return (
    <button
      onClick={(e) => {
        e.stopPropagation()
        void upgrade(row.url, row.media_type, "TRANSCRIPT")
      }}
      disabled={pending !== null}
      className="p-1 rounded hover:bg-bg-surface transition-colors inline-flex disabled:opacity-30"
      title="Generate transcript"
    >
      <BookOpenIcon className="text-text-secondary hover:text-matrix" />
    </button>
  )
}
