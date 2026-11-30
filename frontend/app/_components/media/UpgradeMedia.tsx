"use client"

import { useState } from "react"
import { ArrowUpCircleIcon } from "@heroicons/react/20/solid"
import { Popover, PopoverContent, PopoverTrigger } from "@/components/ui/popover"
import { useMediaUpgrade } from "@/app/_hooks/useMediaUpgrade"
import { UPGRADE_LABELS, upgradeTargets } from "@/app/lib/mediaUpgrade"

type Item = { url: string; media_type: string }

/**
 * A row action: downloads or indexes a stream-only or transcript-only item.
 *
 * Reads its own state, like OfflineDownloadButton, so no list surface has to wire a
 * handler through buildMediaActions for it.
 */
export function UpgradeMediaButton({ row }: { row: Item }) {
  const [open, setOpen] = useState(false)
  const { upgrade, pending } = useMediaUpgrade()
  const targets = upgradeTargets(row.media_type)
  if (targets.length === 0) return null

  return (
    <Popover open={open} onOpenChange={setOpen}>
      <PopoverTrigger asChild>
        <button
          onClick={(e) => e.stopPropagation()}
          disabled={pending !== null}
          className="p-1 rounded hover:bg-matrix/20 transition-colors inline-flex disabled:opacity-30"
          title="Download or index this item"
        >
          <ArrowUpCircleIcon className="text-text-muted hover:text-matrix" />
        </button>
      </PopoverTrigger>
      <PopoverContent align="end" className="w-44 p-1" onClick={(e) => e.stopPropagation()}>
        {targets.map((target) => (
          <button
            key={target}
            onClick={() => {
              setOpen(false)
              void upgrade(row.url, row.media_type, target)
            }}
            className="w-full px-2 py-1.5 rounded text-xs font-mono text-left text-text-secondary hover:bg-bg-surface transition-colors"
          >
            {UPGRADE_LABELS[target]}
          </button>
        ))}
      </PopoverContent>
    </Popover>
  )
}

/** The same choices as buttons, for the item's own page. */
export function UpgradeMediaControls({ item }: { item: Item }) {
  const { upgrade, pending } = useMediaUpgrade()
  const targets = upgradeTargets(item.media_type)
  if (targets.length === 0) return null

  return (
    <div className="flex flex-wrap items-center gap-2">
      <span className="text-xs font-mono text-text-muted">
        {item.media_type === "STREAM" ? "Nothing is downloaded." : "Only the transcript is kept."}
      </span>
      {targets.map((target) => (
        <button
          key={target}
          onClick={() => void upgrade(item.url, item.media_type, target)}
          disabled={pending !== null}
          className="inline-flex items-center gap-1.5 px-2.5 py-1 rounded-md text-xs font-mono border border-border text-text-secondary hover:text-matrix hover:border-matrix/40 transition-colors disabled:opacity-40"
        >
          <ArrowUpCircleIcon className="h-3.5 w-3.5" />
          {UPGRADE_LABELS[target]}
        </button>
      ))}
    </div>
  )
}
