"use client"

import { useEffect, useRef, useState } from "react"
import toast from "react-hot-toast"
import { formatTime } from "@/app/utils"
import { LoadingSpinner } from "@/app/_components/LoadingSpinner"
import { EmbedClipControls } from "@/app/_components/media/EmbedClipControls"
import { MediaInfo } from "@/app/_components/media/MediaInfo"
import { MediaPage } from "@/app/_components/media/MediaPage"
import { UpgradeMediaPageButton } from "@/app/_components/media/UpgradeMedia"
import { YouTubeEmbed } from "@/app/_components/transcript/YouTubeEmbed"
import {
  resumePosition,
  sourceUrlAt,
  type TranscriptTarget,
} from "@/app/_components/transcript/transcript"
import { MIN_CLIP_SECONDS, useClipEditor, type ClipOutputType } from "@/app/_hooks/useClipEditor"
import { saveRating } from "@/app/_hooks/useMediaActions"
import { useMediaTranscript } from "@/app/_hooks/useMediaTranscript"
import { useMediaPlayer } from "@/app/context/MediaPlayerContext"
import { useOffline } from "@/app/context/OfflineContext"
import { isWebUrl } from "@/app/lib/webUrl"

/**
 * The page for an item with no file to play: a transcript-only or stream-only item, or
 * deleted media that kept its transcript. It plays through the YouTube embed (or, for
 * another site, links out). The transcript panel follows the same toggle as every media
 * page, so the entry points that come for a transcript turn it on (`showTranscriptPanel`).
 * A COMPLETE no-file item also offers, in the header, to download itself.
 */
export function EmbedMediaPage({
  target,
  onReturn,
}: {
  target: TranscriptTarget
  onReturn: () => void
}) {
  // Keyed so each opening starts from its own moment, not the last one's, and a scissors
  // click on the item already open still enters clip mode.
  return (
    <EmbedPageBody
      key={`${target.mediaId}:${target.seconds}:${target.clip ? "clip" : ""}`}
      target={target}
      onReturn={onReturn}
    />
  )
}

function EmbedPageBody({ target, onReturn }: { target: TranscriptTarget; onReturn: () => void }) {
  const transcript = useMediaTranscript(target.mediaId)
  const { doc, failed, patchMedia, markUpgradeStarted } = transcript
  const { offlineMode } = useOffline()
  // null until the embed reports, so a resume shows its own position before playback.
  const [reportedTime, setReportedTime] = useState<number | null>(target.seconds)
  const [startedOver, setStartedOver] = useState(false)
  const [clipping, setClipping] = useState(false)
  // Opened from a row's scissors: enter clip mode once the item has loaded.
  const [clipRequested, setClipRequested] = useState(target.clip === true)
  const [outputType, setOutputType] = useState<ClipOutputType>("VIDEO")
  const seekRef = useRef<((seconds: number) => void) | null>(null)

  // One thing plays at a time: the embed starts playing on its own.
  const { closeAudioPlayer } = useMediaPlayer()
  useEffect(() => {
    closeAudioPlayer()
  }, [closeAudioPlayer])

  const startAt = doc ? (target.seconds ?? resumePosition(doc.media)) : 0
  const currentTime = reportedTime ?? startAt
  const offerStartOver =
    target.seconds === null && startAt > 0 && !startedOver && doc?.youtube_id != null

  const seek = (seconds: number) => {
    setReportedTime(seconds)
    if (doc && !doc.youtube_id) {
      if (isWebUrl(doc.media.url)) {
        window.open(sourceUrlAt(doc.media.url, seconds), "_blank", "noopener,noreferrer")
      }
      return
    }
    seekRef.current?.(seconds)
  }

  // The row's duration can be missing; the transcript's last passage is a floor for it.
  const duration = doc
    ? doc.media.duration || (doc.blocks.at(-1)?.end_time ?? 0)
    : 0

  const exitClipping = () => {
    setClipping(false)
    clipEditor.stopLooping()
    clipEditor.setShowSaveDialog(false)
    clipEditor.setTitle("")
    clipEditor.setDescription("")
  }

  const clipEditor = useClipEditor({
    mediaDetailsId: target.mediaId,
    duration,
    currentTime,
    onSeek: seek,
    onSaved: exitClipping,
    outputType,
  })

  const enterClipping = () => {
    const start = Math.max(0, currentTime - 5)
    const end = duration > 0 ? Math.min(duration, currentTime + 10) : currentTime + 10
    clipEditor.setStartTime(start)
    clipEditor.setEndTime(Math.max(end, start + MIN_CLIP_SECONDS))
    setClipping(true)
  }

  const canClip = doc?.youtube_id != null && !offlineMode
  const streamOnly = doc?.media.media_type === "STREAM"

  // State adjusted during render rather than in an effect, which would paint the page once
  // without the clip panel first (and set-state-in-effect is a lint error here).
  if (clipRequested && doc) {
    setClipRequested(false)
    if (canClip) enterClipping()
  }

  const rate = async (rating: number | null) => {
    if (!doc) return
    const previous = doc.media.rating
    patchMedia({ rating })
    try {
      await saveRating(doc.media.id, rating)
    } catch {
      toast.error("Failed to update rating")
      patchMedia({ rating: previous })
    }
  }

  return (
    <MediaPage
      transcript={transcript}
      onReturn={onReturn}
      currentTime={currentTime}
      onSeek={seek}
      actions={
        doc &&
        !offlineMode &&
        doc.media.status === "COMPLETE" && (
          <UpgradeMediaPageButton
            item={doc.media}
            onStarted={(target, started) => {
              // Only a change of this item itself; anyone else gets a row of their own.
              if (started.inPlaceMediaId === doc.media.id) {
                markUpgradeStarted(target, started.taskId)
              }
            }}
          />
        )
      }
    >
      {failed ? (
        <p className="text-sm text-status-error">This item couldn&apos;t be loaded.</p>
      ) : !doc ? (
        <LoadingSpinner />
      ) : (
        <>
          {doc.youtube_id ? (
            <YouTubeEmbed
              mediaId={doc.media.id}
              videoId={doc.youtube_id}
              start={startAt}
              title={doc.media.title ?? "Video"}
              onTimeUpdate={setReportedTime}
              seekRef={seekRef}
            />
          ) : (
            <p className="text-sm text-text-muted">
              {!isWebUrl(doc.media.url)
                ? "The file of this upload was deleted. Only the transcript is kept."
                : streamOnly
                  ? "This source can't be played here. Open it at its source below."
                  : "This source can't be played here. Pick a passage to open it there."}
            </p>
          )}
          {offerStartOver && (
            <p className="text-xs font-mono text-text-muted text-center">
              Resumed at {formatTime(startAt)} ·{" "}
              <button
                onClick={() => {
                  setStartedOver(true)
                  seek(0)
                }}
                className="text-matrix hover:underline"
              >
                Start over
              </button>
            </p>
          )}
          {canClip && (
            <EmbedClipControls
              editor={clipEditor}
              clipping={clipping}
              onEnter={enterClipping}
              onExit={exitClipping}
              duration={duration}
              currentTime={currentTime}
              outputType={outputType}
              onOutputTypeChange={setOutputType}
            />
          )}
          <MediaInfo
            title={doc.media.title ?? "Untitled"}
            channel={doc.media.channel}
            url={sourceUrlAt(doc.media.url, currentTime)}
            urlLabel={`Open source at ${formatTime(currentTime)}`}
            releaseTimestamp={doc.media.release_timestamp}
            playCount={doc.media.play_count > 0 ? doc.media.play_count : undefined}
            // As in the library, deleted media shows no rating.
            rating={doc.media.status === "COMPLETE" ? doc.media.rating : undefined}
            onRate={rate}
          />
        </>
      )}
    </MediaPage>
  )
}
