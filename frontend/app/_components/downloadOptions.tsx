"use client"

import { Checkbox } from "@/components/ui/checkbox"
import { cn } from "@/lib/utils"
import type { SubscriptionType } from "@/app/types/SubscriptionsOptions"
import type { DownloadOptionsType } from "@/app/types/DownloadsOptions"

export const INITIAL_DOWNLOAD_OPTIONS: DownloadOptionsType = {
  download_playlist: false,
  mode: "VIDEO",
  overwrite: false,
  url: "",
  generate_transcript: false,
  download_quality: "BEST",
  audio_quality: "BEST",
}

export const QUALITY_OPTIONS = [
  { value: "BEST", label: "Best" },
  { value: "1440P", label: "1440p" },
  { value: "1080P", label: "1080p" },
  { value: "720P", label: "720p" },
  { value: "480P", label: "480p" },
  { value: "360P", label: "360p" },
]

export const AUDIO_QUALITY_OPTIONS = [
  { value: "BEST", label: "Best" },
  { value: "128K", label: "128 kbps" },
  { value: "96K", label: "96 kbps" },
  { value: "64K", label: "64 kbps" },
  { value: "48K", label: "48 kbps" },
]

// Fixed width: Video and Audio swap lists with different label lengths, and an
// auto-sized select would jump between them.
export const QUALITY_SELECT_CLASS =
  "w-32 px-3 py-1.5 rounded-md text-sm font-mono bg-bg-surface border border-border text-text-secondary cursor-pointer"

export type MediaMode = "VIDEO" | "AUDIO" | "TRANSCRIPT" | "STREAM"

export const TRANSCRIPT_ONLY_HINT =
  "Index the spoken transcript for search without keeping the media. Uses YouTube captions, " +
  "or downloads the audio for Whisper and deletes it afterwards."

export const STREAM_ONLY_HINT =
  "Add it to your library to watch through YouTube, without downloading the media or " +
  "indexing a transcript."

const MEDIA_MODES: { value: MediaMode; label: string; short?: string; hint: string }[] = [
  { value: "VIDEO", label: "Video", hint: "Download the video" },
  { value: "AUDIO", label: "Audio", hint: "Download the audio only" },
  { value: "TRANSCRIPT", label: "Transcript only", short: "Transcript", hint: TRANSCRIPT_ONLY_HINT },
  { value: "STREAM", label: "Stream only", short: "Stream", hint: STREAM_ONLY_HINT },
]

/** Whether a mode downloads media, and so takes a quality and an optional transcript. */
export const keepsMedia = (mode: MediaMode): boolean => mode === "VIDEO" || mode === "AUDIO"

/**
 * What a download or subscription form submits for its mode. audio_only must match the
 * type: the server forces it only for the no-file modes, and a download reads it.
 */
export const formMediaFields = (mode: MediaMode) => ({
  media_type: mode,
  audio_only: mode === "AUDIO",
})

/** The mode a stored media type or subscription stands for. */
export const modeFor = (mediaType: string | null | undefined, audioOnly = false): MediaMode =>
  mediaType === "TRANSCRIPT" || mediaType === "STREAM" || mediaType === "AUDIO"
    ? mediaType
    : audioOnly
      ? "AUDIO"
      : "VIDEO"

export const MEDIA_MODE_LABELS: Record<MediaMode, string> = Object.fromEntries(
  MEDIA_MODES.map((m) => [m.value, m.label])
) as Record<MediaMode, string>

/**
 * One exclusive choice of what to keep, shared by the download and subscription forms and
 * the upgrade menu, which offers only the modes that keep more than the item has.
 */
export function MediaModeSelector({
  value,
  onChange,
  modes,
}: {
  value: MediaMode
  onChange: (mode: MediaMode) => void
  modes?: readonly MediaMode[]
}) {
  return (
    <div
      role="radiogroup"
      aria-label="What to keep"
      className="inline-flex rounded-md border border-border overflow-hidden"
    >
      {MEDIA_MODES.filter((mode) => !modes || modes.includes(mode.value)).map((mode) => (
        <button
          key={mode.value}
          type="button"
          role="radio"
          aria-checked={value === mode.value}
          title={mode.hint}
          onClick={() => onChange(mode.value)}
          className={cn(
            "px-2 sm:px-3 py-1.5 text-xs sm:text-sm font-mono transition-colors",
            value === mode.value
              ? "bg-matrix/10 text-matrix"
              : "text-text-secondary opacity-70 hover:opacity-100 hover:bg-bg-surface"
          )}
        >
          {mode.short ? (
            <>
              <span className="sm:hidden">{mode.short}</span>
              <span className="hidden sm:inline">{mode.label}</span>
            </>
          ) : (
            mode.label
          )}
        </button>
      ))}
    </div>
  )
}

export const qualityLabel = (value: string | undefined, audio: boolean): string => {
  const options = audio ? AUDIO_QUALITY_OPTIONS : QUALITY_OPTIONS
  return options.find((o) => o.value === value)?.label ?? value ?? ""
}

export function OptionToggle({
  label,
  checked,
  onChange,
  title,
}: {
  label: string
  checked: boolean
  onChange: () => void
  title?: string
}) {
  return (
    <label
      title={title}
      className={cn(
        "flex items-center gap-2 px-3 py-1.5 rounded-md text-sm font-mono transition-all cursor-pointer",
        checked
          ? "bg-bg-surface border border-border"
          : "bg-transparent border border-transparent opacity-70 hover:opacity-100"
      )}
    >
      <Checkbox checked={checked} onCheckedChange={onChange} />
      <span className="text-text-secondary">{label}</span>
    </label>
  )
}

export const DEFAULT_SUBSCRIPTION: SubscriptionType = {
  id: 0,
  url: "",
  enabled: true,
  audio_only: false,
  media_type: "VIDEO",
  string_match: "",
  overwrite: false,
  date_filter: new Date(),
  min_duration_seconds: null,
  max_duration_seconds: null,
  channel: "",
  generate_transcript: false,
  download_quality: "BEST",
  audio_quality: "BEST",
}
