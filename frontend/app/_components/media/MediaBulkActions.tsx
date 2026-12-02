"use client"

import { useState } from "react"
import axios from "axios"
import toast from "react-hot-toast"
import { TrashIcon as TrashOutlineIcon } from "@heroicons/react/24/outline"

import { ConfirmDialog, DeleteKeepChoice } from "@/app/_components/ConfirmDialog"
import { TagsDialog } from "@/app/_components/TagsDialog"
import { AddToPlaylistDialog } from "@/app/_components/AddToPlaylistDialog"
import { ShareDialog } from "@/app/_components/ShareDialog"
import { MediaBulkActionsBar } from "@/app/_components/MediaBulkActionsBar"
import { useBulkSelection } from "@/app/_hooks/useBulkSelection"
import { apiUrl } from "@/app/lib/api"
import { type DeleteKeep, bulkDeleteKeepOptions } from "@/app/lib/deleteChoices"
import { mediaApi } from "@/app/lib/mediaApi"
import { TRANSCRIPTS_SCOPE, isNoFileType, transcriptOrigin } from "@/app/lib/mediaScope"
import { useAuth } from "@/app/context/AuthContext"
import type { Download, TagInfo } from "@/app/types/DownloadsOptions"

export type BulkActionType = "delete" | "tag" | "share" | "playlist" | null

const mediaId = (row: Download) => row.media_details_id

type BulkDeleteCounts = Partial<
  Record<
    | "deleted"
    | "downgraded"
    | "kept"
    | "transferred"
    | "access_removed"
    | "forbidden"
    | "not_found",
    number
  >
>

/**
 * Multi-select state for media rows, plus the `selection` bundle `MediaListView`
 * takes as one prop.
 */
export function useMediaBulkSelection<T extends Download>(rows: T[]) {
  const bulk = useBulkSelection(rows, mediaId)

  return {
    ...bulk,
    selection: {
      selectedIds: bulk.selectedIds,
      onSelectionChange: bulk.setSelectedIds,
      allSelected: bulk.allSelected,
      onSelectAll: bulk.selectAll,
      idOf: mediaId,
    },
  }
}

type MediaBulkActionsProps<T extends Download> = {
  selectedItems: T[]
  /** The list's scope, as `MediaListView` takes it — drives the available actions. */
  status?: string
  allTags?: TagInfo[]
  onClearSelection: () => void
  onRefresh: () => void
  /** Extra buttons after the shared ones, e.g. "Remove from playlist". */
  extraActions?: {
    key: string
    label: string
    loadingLabel: string
    onClick: () => void
    isLoading?: boolean
  }[]
}

/**
 * The bulk bar and every dialog it can open. Renders nothing visible when the
 * selection is empty, so callers mount it unconditionally — returning null there
 * would unmount the bar's AnimatePresence and lose its collapse animation.
 */
export function MediaBulkActions<T extends Download>({
  selectedItems,
  status,
  allTags = [],
  onClearSelection,
  onRefresh,
  extraActions,
}: MediaBulkActionsProps<T>) {
  const { user } = useAuth()
  const [loadingAction, setLoadingAction] = useState<BulkActionType>(null)
  const [showDelete, setShowDelete] = useState(false)
  const [keep, setKeep] = useState<DeleteKeep>(null)
  const [showTag, setShowTag] = useState(false)
  const [showShare, setShowShare] = useState(false)
  const [showPlaylist, setShowPlaylist] = useState(false)

  const ids = selectedItems.map(mediaId)
  // Only the Transcripts view lists deleted rows. A soft delete removed every share and
  // tag, so a deleted row takes neither, and deleting it does what its own button does:
  // drops the transcript it kept.
  const deletedItems = selectedItems.filter((item) => transcriptOrigin(item) === "deleted")
  const liveItems = selectedItems.filter((item) => transcriptOrigin(item) !== "deleted")
  const liveIds = liveItems.map(mediaId)
  // Only the owner's (or an admin's) items change; the server lets anyone else's go.
  const keepOptions = bulkDeleteKeepOptions(
    liveItems.filter((item) => item.owner_id === user?.id || user?.is_admin),
  )
  // Playlists play files.
  const playlistable =
    status !== TRANSCRIPTS_SCOPE && !selectedItems.some((item) => isNoFileType(item.media_type))

  const handleDelete = async () => {
    setLoadingAction("delete")
    try {
      const [media, transcripts] = await Promise.all([
        liveIds.length > 0
          ? axios
              .delete<BulkDeleteCounts>(apiUrl(mediaApi.bulkDelete), {
                data: {
                  media_details_ids: liveIds,
                  ...(keep && keepOptions.length > 0 ? { keep } : {}),
                },
              })
              .then((res) => res.data)
          : Promise.resolve<BulkDeleteCounts>({}),
        Promise.allSettled(
          deletedItems.map((item) =>
            axios.delete(apiUrl(mediaApi.transcripts(item.media_details_id))),
          ),
        ),
      ])
      const {
        deleted = 0,
        downgraded = 0,
        kept = 0,
        transferred = 0,
        access_removed: accessRemoved = 0,
        forbidden = 0,
        not_found: notFound = 0,
      } = media
      const transcriptsRemoved = transcripts.filter((r) => r.status === "fulfilled").length
      const removed = deleted + transferred + accessRemoved + transcriptsRemoved
      const skipped = forbidden + notFound + transcripts.length - transcriptsRemoved
      const parts = [
        removed > 0 && `deleted ${removed}`,
        downgraded > 0 &&
          (keep === "STREAM"
            ? `kept ${downgraded} for streaming`
            : `kept ${downgraded} as transcripts or for streaming`),
        kept > 0 && `left ${kept} unchanged`,
        skipped > 0 && `skipped ${skipped}`,
      ].filter(Boolean)
      const summary = parts.join(", ") || "nothing changed"
      toast.success(`${summary.charAt(0).toUpperCase()}${summary.slice(1)}`)
      onClearSelection()
      setShowDelete(false)
      onRefresh()
    } catch {
      toast.error("Failed to delete items")
    } finally {
      setLoadingAction(null)
    }
  }

  const handleTag = async (tagNames: string[]) => {
    setLoadingAction("tag")
    try {
      const res = await axios.put(apiUrl(mediaApi.bulkTags), {
        media_details_ids: liveIds,
        tag_names: tagNames,
      })
      toast.success(`Tagged ${res.data.tagged_count} items`)
      onClearSelection()
      setShowTag(false)
      onRefresh()
    } catch {
      toast.error("Failed to tag items")
    } finally {
      setLoadingAction(null)
    }
  }

  return (
    <>
      <MediaBulkActionsBar
        selectedItems={selectedItems}
        editableItems={liveItems}
        currentUserId={user?.id ?? null}
        onDelete={() => {
          // A previous delete's choice must not silently carry over into the next one:
          // the destructive choice is re-made every time, from the least destructive.
          setKeep(keepOptions[0]?.value ?? null)
          setShowDelete(true)
        }}
        onTag={() => setShowTag(true)}
        onShare={() => setShowShare(true)}
        // As in their row actions, items with no file stay out of playlists.
        onPlaylist={playlistable ? () => setShowPlaylist(true) : undefined}
        onClearSelection={onClearSelection}
        loadingAction={loadingAction}
        extraActions={extraActions}
      />

      <ConfirmDialog
        open={showDelete}
        onOpenChange={setShowDelete}
        icon={<TrashOutlineIcon className="h-5 w-5 text-status-error" />}
        title={`Delete ${selectedItems.length} ${selectedItems.length === 1 ? "Item" : "Items"}`}
        description={`Are you sure you want to delete ${selectedItems.length} selected ${
          selectedItems.length === 1 ? "item" : "items"
        }?${
          deletedItems.length > 0
            ? ` For the ${deletedItems.length} already deleted, only the kept ${
                deletedItems.length === 1 ? "transcript is" : "transcripts are"
              } removed.`
            : ""
        } This action cannot be undone.`}
        descriptionClassName="text-status-error/80"
        confirmLabel={`Delete ${selectedItems.length} ${selectedItems.length === 1 ? "Item" : "Items"}`}
        loadingLabel="Deleting..."
        isLoading={loadingAction === "delete"}
        onConfirm={handleDelete}
      >
        {keepOptions.length > 0 && (
          <DeleteKeepChoice
            name="bulk-delete-keep"
            options={keepOptions}
            value={keep}
            onChange={setKeep}
          />
        )}
      </ConfirmDialog>

      {showTag && (
        <TagsDialog
          open={showTag}
          onOpenChange={(open) => {
            if (!open && loadingAction === "tag") return
            setShowTag(open)
          }}
          mediaTitle=""
          tags={[]}
          allTags={allTags}
          onSave={handleTag}
          bulkMode
          bulkCount={liveItems.length}
        />
      )}

      {showPlaylist && (
        <AddToPlaylistDialog
          open={showPlaylist}
          onOpenChange={(open) => {
            setShowPlaylist(open)
            if (!open) {
              onClearSelection()
              onRefresh()
            }
          }}
          mediaDetailsIds={ids}
          mediaTitle=""
        />
      )}

      {showShare && (
        <ShareDialog
          open={showShare}
          onOpenChange={(open) => {
            setShowShare(open)
            if (!open) onClearSelection()
          }}
          entityIds={liveItems
            .filter((i) => i.owner_id === user?.id)
            .map((i) => i.media_details_id)}
          entityType="media-details"
          entityTitle=""
          bulkMode
        />
      )}
    </>
  )
}
