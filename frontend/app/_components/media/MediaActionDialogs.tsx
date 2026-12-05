"use client"

import { useCallback, useState } from "react"
import { TrashIcon as TrashOutlineIcon } from "@heroicons/react/24/outline"

import {
  ConfirmDialog,
  ConfirmDetailGrid,
  DeleteKeepChoice,
  getBasename,
} from "@/app/_components/ConfirmDialog"
import { AddToPlaylistDialog } from "@/app/_components/AddToPlaylistDialog"
import { ShareDialog } from "@/app/_components/ShareDialog"
import { TagsDialog } from "@/app/_components/TagsDialog"
import type { MediaActions } from "@/app/_hooks/useMediaActions"
import { useAuth } from "@/app/context/AuthContext"
import type { Download, TagInfo } from "@/app/types/DownloadsOptions"
import { type DeleteKeep, deleteKeepOptions } from "@/app/lib/deleteChoices"
import { NO_FILE_TYPE_LABELS, isNoFileType } from "@/app/lib/mediaScope"

export type MediaDialogKind =
  | "delete"
  | "deleteTranscripts"
  | "addToPlaylist"
  | "share"
  | "tags"

export type MediaDialogsState = {
  kind: MediaDialogKind | null
  focusItem: Download | null
  /** The delete dialog's choice of what to keep of the item. */
  keep: DeleteKeep
  setKeep: (keep: DeleteKeep) => void
  close: () => void
}

export type MediaDialogs = MediaDialogsState & {
  open: (kind: MediaDialogKind, row: Download) => void
}

/**
 * Which media dialog is open, and for which row.
 *
 * Replaces five independent booleans plus a shared `focusItem` — a shape that
 * existed in duplicate and could in principle represent two open dialogs at
 * once, though no code path ever did.
 */
export function useMediaDialogs(): MediaDialogs {
  const [kind, setKind] = useState<MediaDialogKind | null>(null)
  const [focusItem, setFocusItem] = useState<Download | null>(null)
  const [keep, setKeep] = useState<DeleteKeep>(null)

  const open = useCallback((nextKind: MediaDialogKind, row: Download) => {
    setFocusItem(row)
    // The delete dialog starts on its least destructive choice every time, rather than
    // remembering the last one.
    if (nextKind === "delete") setKeep(deleteKeepOptions(row)[0]?.value ?? null)
    setKind(nextKind)
  }, [])

  const close = useCallback(() => {
    setKind(null)
    setFocusItem(null)
  }, [])

  return {
    kind,
    focusItem,
    keep,
    setKeep,
    open,
    close,
  }
}

type MediaActionDialogsProps = {
  dialogs: MediaDialogsState
  actions: MediaActions
  allTags?: TagInfo[]
}

export function MediaActionDialogs({
  dialogs,
  actions,
  allTags = [],
}: MediaActionDialogsProps) {
  const { user } = useAuth()
  const { kind, focusItem, keep, setKeep, close } = dialogs
  if (!focusItem) return null
  const noFile = isNoFileType(focusItem.media_type)
  // Keeping part of an item changes it for everyone who has it, so only its owner (or an
  // admin) chooses; anyone else's delete only lets go of their own access.
  const keepOptions =
    focusItem.owner_id === user?.id || user?.is_admin ? deleteKeepOptions(focusItem) : []
  const deleting = keepOptions.length === 0 || keep === null

  return (
    <>
      {kind === "delete" && (
        <ConfirmDialog
          open
          onOpenChange={(open) => {
            if (!open) close()
          }}
          icon={<TrashOutlineIcon className="h-5 w-5 text-status-error" />}
          title="Confirm Delete"
          description={
            keepOptions.length > 0
              ? "Delete this item, or keep less of it? This action cannot be undone."
              : "Are you sure you want to delete this item? This action cannot be undone."
          }
          descriptionClassName="text-status-error/80"
          confirmLabel={deleting ? "Delete" : "Confirm"}
          onConfirm={() => {
            actions.deleteMedia(focusItem.media_details_id, keepOptions.length > 0 ? keep : null)
            close()
          }}
          onCancel={close}
        >
          <div className="py-4">
            <ConfirmDetailGrid
              rows={[
                {
                  label: "Title:",
                  value: focusItem.title,
                  valueClassName: "text-text-primary truncate",
                },
                { label: "Channel:", value: focusItem.channel },
                { label: "Type:", value: NO_FILE_TYPE_LABELS[focusItem.media_type] ?? focusItem.media_type },
                ...(noFile
                  ? []
                  : [
                      {
                        label: "File:",
                        value: getBasename(focusItem.file_path),
                        valueClassName: "text-text-primary truncate",
                      },
                    ]),
              ]}
            />
          </div>
          {keepOptions.length > 0 && (
            <DeleteKeepChoice
              name="delete-keep"
              options={keepOptions}
              value={keep}
              onChange={setKeep}
            />
          )}
        </ConfirmDialog>
      )}

      {kind === "deleteTranscripts" && (
        <ConfirmDialog
          open
          onOpenChange={(open) => {
            if (!open) close()
          }}
          icon={<TrashOutlineIcon className="h-5 w-5 text-status-error" />}
          title="Confirm Delete"
          description={
            focusItem.transcript_block_count
              ? `Are you sure you want to delete ${focusItem.transcript_block_count} transcript blocks for this item? This action cannot be undone.`
              : `Are you sure you want to delete the transcripts for this item? This action cannot be undone.`
          }
          descriptionClassName="text-status-error/80"
          confirmLabel="Delete"
          onConfirm={() => {
            actions.deleteTranscripts(focusItem.media_details_id)
            close()
          }}
          onCancel={close}
        />
      )}

      {kind === "addToPlaylist" && (
        <AddToPlaylistDialog
          open
          onOpenChange={(open) => {
            if (!open) close()
          }}
          mediaDetailsIds={[focusItem.media_details_id]}
          mediaTitle={focusItem.title}
        />
      )}

      {kind === "share" && (
        <ShareDialog
          open
          onOpenChange={(open) => {
            if (!open) close()
          }}
          entityIds={[focusItem.media_details_id]}
          entityType="media-details"
          entityTitle={focusItem.title}
        />
      )}

      {kind === "tags" && (
        <TagsDialog
          open
          onOpenChange={(open) => {
            if (!open) close()
          }}
          mediaTitle={focusItem.title}
          tags={focusItem.tags || []}
          allTags={allTags}
          onSave={(tagNames) =>
            actions.setTags(focusItem.media_details_id, tagNames)
          }
        />
      )}
    </>
  )
}
