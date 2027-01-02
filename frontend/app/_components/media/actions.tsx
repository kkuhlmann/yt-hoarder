"use client"

import {
  TrashIcon,
  CheckIcon,
  BookOpenIcon,
  XMarkIcon,
  ClockIcon,
  NoSymbolIcon,
  ScissorsIcon,
  PlayCircleIcon,
  UserPlusIcon,
  TagIcon,
  DocumentTextIcon,
  ArrowTopRightOnSquareIcon,
  ArrowUpCircleIcon,
} from "@heroicons/react/20/solid"
import { ArrowDownTrayIcon } from "@heroicons/react/24/outline"

import { OfflineDownloadButton } from "./OfflineDownloadButton"
import { ProgressRing } from "./ProgressRing"
import { UpgradeStatus } from "./UpgradeMedia"
import type { ActionDescriptor } from "@/app/_components/data/ActionList"
import type { MediaActions } from "@/app/_hooks/useMediaActions"
import type { MediaDialogs } from "./MediaActionDialogs"
import type { Download } from "@/app/types/DownloadsOptions"
import { TRANSCRIPTS_SCOPE, isNoFileType } from "@/app/lib/mediaScope"
import { upgradeTargets } from "@/app/lib/mediaUpgrade"
import { isWebUrl } from "@/app/lib/webUrl"

type CurrentUser = { id?: number; is_admin?: boolean } | null | undefined

/**
 * Transcript state as a single control: shows progress, and doubles as the
 * cancel/delete button for whoever owns the media.
 *
 * A transcript-only item is its transcript, so it reads as complete; its delete keeps the
 * item for streaming. A stream-only item's Generate indexes it in place.
 *
 * Icons carry no size class — the containing action strip sets it, so the
 * in-progress ring (an inline <svg>) is sized to match the surrounding icons
 * automatically in both the table cell and the card overlay.
 */
export function TranscriptStatus({
  row,
  user,
  onCancel,
  onGenerate,
}: {
  row: Download
  user: CurrentUser
  onCancel: (mediaId: number) => void
  onGenerate: (mediaId: number) => void
  compact?: boolean
}) {
  const status =
    row.transcript_task_status ?? (row.media_type === "TRANSCRIPT" ? "COMPLETE" : undefined)
  const progress = row.transcript_task_progress
  const isOwnerOrAdmin = row.owner_id === user?.id || user?.is_admin

  const cancel = (e: React.MouseEvent) => {
    e.stopPropagation()
    onCancel(row.media_details_id)
  }

  const regenerate = (e: React.MouseEvent) => {
    e.stopPropagation()
    onGenerate(row.media_details_id)
  }

  if (status === "QUEUED") {
    if (isOwnerOrAdmin) {
      return (
        <button
          onClick={cancel}
          className="group/trans p-1 rounded hover:bg-status-warning/20 transition-colors inline-flex"
          title="Cancel queued transcript"
        >
          <ClockIcon className="text-status-queued group-hover/trans:hidden" />
          <XMarkIcon className="text-status-warning hidden group-hover/trans:inline" />
        </button>
      )
    }
    return (
      <span className="p-1 inline-flex" title="Queued">
        <ClockIcon className="text-status-queued" />
      </span>
    )
  }

  if (status === "IN_PROGRESS") {
    const pct = Math.min(100, Math.max(0, Math.floor((progress ?? 0) as number)))
    const ring = <ProgressRing percent={pct} />
    if (isOwnerOrAdmin) {
      return (
        <button
          onClick={cancel}
          className="group/trans relative p-1 rounded hover:bg-status-warning/20 transition-colors inline-flex items-center"
          title={`Cancel transcript (${pct}%)`}
        >
          {/* Ring stays in flow (invisible, not hidden) so the button width is
              constant when the cancel X overlays it on hover. */}
          <span className="inline-flex group-hover/trans:invisible">{ring}</span>
          <span className="absolute inset-0 hidden items-center justify-center group-hover/trans:flex">
            <XMarkIcon className="text-status-warning" />
          </span>
        </button>
      )
    }
    return (
      <span
        className="p-1 inline-flex items-center"
        title={`Transcribing… ${pct}%`}
      >
        {ring}
      </span>
    )
  }

  if (status === "COMPLETE") {
    const deletesForStreaming = row.media_type === "TRANSCRIPT"
    if (isOwnerOrAdmin && !(deletesForStreaming && !isWebUrl(row.url))) {
      return (
        <button
          onClick={cancel}
          className="group/trans p-1 rounded hover:bg-status-warning/20 transition-colors inline-flex"
          title={
            deletesForStreaming
              ? "Delete transcript (keeps it for streaming)"
              : "Delete transcript"
          }
        >
          <CheckIcon className="text-matrix group-hover/trans:hidden" />
          <XMarkIcon className="text-status-warning hidden group-hover/trans:inline" />
        </button>
      )
    }
    return (
      <span className="p-1 inline-flex" title="Complete">
        <CheckIcon className="text-matrix" />
      </span>
    )
  }

  if (status === "RETRY") {
    return (
      <span className="p-1 inline-flex" title="Retry">
        <XMarkIcon className="text-status-warning" />
      </span>
    )
  }

  if (status === "FAILED" || status === "CANCELLED") {
    const icon =
      status === "FAILED" ? (
        <XMarkIcon className="text-status-error" />
      ) : (
        <NoSymbolIcon className="text-text-muted" />
      )
    if (!isOwnerOrAdmin) {
      return (
        <span className="p-1 inline-flex" title={status === "FAILED" ? "Failed" : "Cancelled"}>
          {icon}
        </span>
      )
    }
    return (
      <button
        onClick={regenerate}
        className="p-1 rounded hover:bg-bg-surface transition-colors"
        title="Retry transcript"
      >
        {icon}
      </button>
    )
  }

  return (
    <button
      onClick={regenerate}
      className="p-1 rounded hover:bg-bg-surface transition-colors"
      title="Generate transcript"
    >
      <BookOpenIcon className="text-text-secondary hover:text-matrix" />
    </button>
  )
}

export type BuildMediaActionsArgs = {
  status: string
  user: CurrentUser
  actions: MediaActions
  dialogs: MediaDialogs
  /** Opens the clipping UI for this row. Omit to hide the clip action. */
  onClip?: (row: Download) => void
  /** SKIPPED-only: fills the download form from this row. */
  onPopulateSkipped?: (row: Download) => void
  /** Transcripts view: opens the transcript viewer. Omit to hide the action. */
  onViewTranscript?: (row: Download) => void
  /** True in the grid/card overlay, where text sits tighter. */
  compact?: boolean
  /** True when the app is showing its downloaded library. */
  offlineMode?: boolean
  /**
   * `useOfflineSupported()`. Required, so no surface can forget it: where offline
   * can't work the save button renders nothing, and a table would keep its column.
   */
  offlineSupported: boolean
}

const canManage = (row: Download, user: CurrentUser) =>
  row.owner_id === user?.id || !!user?.is_admin

const OWNER_ONLY_SHARING = "Only the owner can manage sharing"
const NO_WEB_PAGE = "Uploaded file, no web page"
const noWebPage = (row: Download) => !isWebUrl(row.url)

const tagsAction = (dialogs: MediaDialogs): ActionDescriptor<Download> => ({
  key: "tags",
  title: "Edit tags",
  icon: TagIcon,
  onClick: (row) => dialogs.open("tags", row),
  buttonClassName: "hover:bg-matrix/20",
  iconClassName: "text-text-muted hover:text-matrix",
})

const shareAction = (user: CurrentUser, dialogs: MediaDialogs): ActionDescriptor<Download> => ({
  key: "share",
  title: "Share",
  icon: UserPlusIcon,
  onClick: (row) => dialogs.open("share", row),
  disabled: (row) => !canManage(row, user),
  disabledTitle: OWNER_ONLY_SHARING,
  buttonClassName: "hover:bg-matrix/20",
  iconClassName: "text-text-muted hover:text-matrix",
})

/**
 * The Transcripts view mixes transcript-only items, library media and deleted media
 * whose transcript was kept, under one shared column of actions — so each action
 * decides per row rather than per scope. Playback, clips, playlists and offline stay
 * in the Library, where every row has a file.
 */
function transcriptsViewActions(
  user: CurrentUser,
  dialogs: MediaDialogs,
  onViewTranscript: ((row: Download) => void) | undefined
): ActionDescriptor<Download>[] {
  // A soft delete removed every share and tag, so neither applies to a deleted row.
  const deleted = (row: Download) => row.status === "DELETED"
  const viewTranscript: ActionDescriptor<Download>[] = onViewTranscript
    ? [
        {
          key: "viewTranscript",
          title: "View transcript",
          icon: DocumentTextIcon,
          onClick: onViewTranscript,
          buttonClassName: "hover:bg-matrix/20",
          iconClassName: "text-text-muted hover:text-matrix",
        },
      ]
    : []
  return [
    ...viewTranscript,
    {
      key: "source",
      title: "Open source",
      icon: ArrowTopRightOnSquareIcon,
      unavailable: noWebPage,
      unavailableTitle: NO_WEB_PAGE,
      onClick: (row) => {
        if (row.url) window.open(row.url, "_blank", "noopener,noreferrer")
      },
      buttonClassName: "hover:bg-matrix/20",
      iconClassName: "text-text-muted hover:text-matrix",
    },
    { ...tagsAction(dialogs), disabled: deleted, disabledTitle: "Deleted media has no tags" },
    {
      ...shareAction(user, dialogs),
      disabled: (row) => deleted(row) || !canManage(row, user),
      disabledTitle: (row) => (deleted(row) ? "Deleted media can't be shared" : OWNER_ONLY_SHARING),
    },
    {
      key: "delete",
      title: (row) => (deleted(row) ? "Delete transcript" : "Delete"),
      icon: TrashIcon,
      onClick: (row) => dialogs.open(deleted(row) ? "deleteTranscripts" : "delete", row),
      buttonClassName: "hover:bg-status-error/20",
      iconClassName: "text-text-muted hover:text-status-error",
    },
  ]
}

const OFFLINE_ACTION: ActionDescriptor<Download> = {
  key: "offline",
  title: "Save for offline",
  headerIcon: ArrowDownTrayIcon,
  render: (row) => <OfflineDownloadButton row={row} />,
}

const upgradeAction = (user: CurrentUser, actions: MediaActions): ActionDescriptor<Download> => ({
  key: "upgrade",
  title: "Download",
  headerIcon: ArrowUpCircleIcon,
  unavailable: (row) => noWebPage(row) || upgradeTargets(row.media_type).length === 0,
  unavailableTitle: (row) => (noWebPage(row) ? NO_WEB_PAGE : "Already downloaded"),
  render: (row) => <UpgradeStatus row={row} canManage={canManage(row, user)} actions={actions} />,
})

// What a transcript-only or stream-only row in the All view can't do: it has no file to
// queue or save. Clipping it needs YouTube, which the server cuts the section from.
const noFile = (row: Download) => isNoFileType(row.media_type)

/**
 * Row actions for a media item, as descriptors.
 *
 * Returned as an array so surfaces can extend it by concatenation — the
 * playlist track row is these actions plus move up / move down / remove.
 *
 * Offline mode is playback-only, so it keeps just the offline button (a local
 * remove). Everything else here writes to the server, and offering a button
 * whose only outcome is a failed request reads as a broken app.
 */
export function buildMediaActions({
  status,
  user,
  actions,
  dialogs,
  onClip,
  onPopulateSkipped,
  onViewTranscript,
  compact = false,
  offlineMode = false,
  offlineSupported,
}: BuildMediaActionsArgs): ActionDescriptor<Download>[] {
  if (offlineMode) return [OFFLINE_ACTION]

  if (status === TRANSCRIPTS_SCOPE) {
    return transcriptsViewActions(user, dialogs, onViewTranscript)
  }

  if (status === "SKIPPED") {
    return [
      {
        key: "download",
        title: "Download this media",
        icon: ArrowDownTrayIcon,
        onClick: (row) => onPopulateSkipped?.(row),
        buttonClassName: "hover:bg-matrix/20",
        iconClassName: "text-text-muted hover:text-matrix",
      },
    ]
  }

  if (status === "DELETED") {
    return [
      {
        key: "transcripts",
        title: "Transcripts",
        icon: BookOpenIcon,
        render: (row) =>
          (row.transcript_block_count ?? 0) > 0 ? (
            <button
              onClick={(e) => {
                e.stopPropagation()
                dialogs.open("deleteTranscripts", row)
              }}
              className="p-1 rounded hover:bg-status-warning/20 transition-colors inline-flex items-center gap-0.5"
              title={`Delete ${row.transcript_block_count} transcript blocks`}
            >
              <BookOpenIcon className="text-matrix hover:text-status-warning" />
              <span
                className={`font-mono text-matrix ${compact ? "text-[10px]" : "text-xs"}`}
              >
                {row.transcript_block_count}
              </span>
            </button>
          ) : (
            <span className="p-1 inline-flex">
              <BookOpenIcon className="text-text-muted/30" />
            </span>
          ),
      },
      {
        key: "hardDelete",
        title: "Permanently delete",
        icon: TrashIcon,
        onClick: (row) => actions.hardDeleteMedia(row.media_details_id),
        buttonClassName: "hover:bg-status-error/20",
        iconClassName: "text-text-muted hover:text-status-error",
      },
    ]
  }

  // COMPLETE: Downloads, All and Stream only
  return [
    {
      key: "transcript",
      title: "Transcript Status",
      headerIcon: BookOpenIcon,
      // Generate is the owner's (or an admin's): the server refuses anyone else.
      unavailable: (row) =>
        !row.transcript_task_status && row.media_type !== "TRANSCRIPT" && !canManage(row, user),
      unavailableTitle: "Only the owner can generate a transcript",
      render: (row) => (
        <TranscriptStatus
          row={row}
          user={user}
          compact={compact}
          onCancel={(id) => actions.deleteTranscripts(id)}
          onGenerate={(id) => actions.generateTranscript(id)}
        />
      ),
    },
    upgradeAction(user, actions),
    tagsAction(dialogs),
    {
      key: "playlist",
      title: "Add to playlist",
      icon: PlayCircleIcon,
      unavailable: noFile,
      unavailableTitle: "No file to add to a playlist",
      onClick: (row) => dialogs.open("addToPlaylist", row),
      buttonClassName: "hover:bg-matrix/20",
      iconClassName: "text-text-muted hover:text-matrix",
    },
    shareAction(user, dialogs),
    ...(offlineSupported
      ? [{ ...OFFLINE_ACTION, unavailable: noFile, unavailableTitle: "No file to save offline" }]
      : []),
    {
      key: "clip",
      title: "Create clip",
      icon: ScissorsIcon,
      unavailable: (row) => noFile(row) && !row.youtube_id,
      unavailableTitle: "Only YouTube videos can be clipped without a file",
      onClick: (row) => onClip?.(row),
      buttonClassName: "hover:bg-matrix/20",
      iconClassName: "text-text-muted hover:text-matrix",
    },
    {
      key: "delete",
      title: "Delete",
      icon: TrashIcon,
      onClick: (row) => dialogs.open("delete", row),
      buttonClassName: "hover:bg-status-error/20",
      iconClassName: "text-text-muted hover:text-status-error",
    },
  ]
}
