"use client"

import type { ReactNode } from "react"
import { PlayIcon } from "@heroicons/react/20/solid"

import { Thumb, ThumbPlaceholder } from "@/app/_components/data/Thumb"
import type { PlaySessionRecord } from "@/app/types/HistoryOptions"
import { formatListenTime } from "./format"

const SOURCE_LABELS: Record<string, string> = {
  library: "library",
  playlist: "playlist",
  tag_mix: "tag mix",
  library_queue: "library queue",
  embed: "YouTube embed",
  clip_source: "clip",
}

/** A naive-UTC timestamp from the API as a Date. */
export function fromUtc(naive: string): Date {
  return new Date(/[Zz]|[+-]\d\d:?\d\d$/.test(naive) ? naive : `${naive}Z`)
}

function Chip({ children }: { children: ReactNode }) {
  return <span className="px-1.5 py-px rounded border border-border bg-bg-elevated">{children}</span>
}

const clamp01 = (value: number) => Math.min(1, Math.max(0, value))

/** One play in a history list: when, what, how far, and from where. */
export function PlaySessionRow({
  play,
  onPlay,
  showDate = false,
}: {
  play: PlaySessionRecord
  onPlay?: (mediaId: number) => void
  showDate?: boolean
}) {
  const started = fromUtc(play.started_at)
  const when = showDate
    ? started.toLocaleString(undefined, {
        day: "numeric",
        month: "short",
        hour: "2-digit",
        minute: "2-digit",
      })
    : started.toLocaleTimeString(undefined, { hour: "2-digit", minute: "2-digit" })
  const mediaId = play.media_details_id
  const playable = play.available && mediaId !== null

  const span =
    !play.imported && play.duration && play.max_position !== null
      ? {
          from: clamp01((play.start_position ?? 0) / play.duration),
          to: clamp01(play.max_position / play.duration),
        }
      : null

  return (
    <li className="flex items-center gap-3 py-2">
      <div className="relative w-20 aspect-video shrink-0 overflow-hidden rounded bg-bg-elevated">
        {playable ? (
          <Thumb mediaId={mediaId} mediaType={play.media_type} />
        ) : (
          <ThumbPlaceholder mediaType={play.media_type} />
        )}
      </div>
      <div className="min-w-0 flex-1">
        <div className="flex items-baseline gap-2 min-w-0">
          <span className="text-xs font-mono text-text-muted tabular-nums shrink-0">{when}</span>
          <span className="text-sm text-text-primary truncate" title={play.title ?? undefined}>
            {play.title ?? "Untitled"}
          </span>
        </div>
        {play.channel && <p className="text-xs text-text-muted truncate">{play.channel}</p>}
        {span && (
          <div
            className="relative h-1 mt-1 rounded bg-bg-elevated overflow-hidden"
            title={`Played ${Math.round(span.from * 100)}% → ${Math.round(span.to * 100)}%`}
          >
            <div
              className="absolute inset-y-0 bg-matrix/60"
              style={{ left: `${span.from * 100}%`, width: `${Math.max(0.01, span.to - span.from) * 100}%` }}
            />
          </div>
        )}
        <div className="flex flex-wrap items-center gap-1.5 mt-1 text-[10px] font-mono text-text-muted">
          {play.imported ? (
            <Chip>from before history was kept</Chip>
          ) : (
            <span>{formatListenTime(play.listened_seconds)} listened</span>
          )}
          {play.completed && <Chip>finished</Chip>}
          {!play.imported && <Chip>{SOURCE_LABELS[play.source] ?? play.source}</Chip>}
          {play.device && <Chip>{play.device}</Chip>}
          {play.offline && <Chip>offline</Chip>}
          {!play.available && <Chip>no longer in your library</Chip>}
        </div>
      </div>
      {playable && onPlay && (
        <button
          type="button"
          onClick={() => onPlay(mediaId)}
          title="Play"
          aria-label={`Play ${play.title ?? "this"}`}
          className="shrink-0 p-1.5 rounded text-text-muted hover:text-matrix hover:bg-matrix/10 transition-colors"
        >
          <PlayIcon className="h-5 w-5" />
        </button>
      )}
    </li>
  )
}
