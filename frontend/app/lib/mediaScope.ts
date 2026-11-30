/**
 * The media list's scopes. Downloads ("COMPLETE"), Skipped and Deleted are MediaDetails
 * statuses over the downloaded types. All and Stream only are COMPLETE media of every type
 * and of stream-only items. The Transcripts view is everything the user can search, of any
 * status and media type, so it is a different query rather than a different status.
 */
export const TRANSCRIPTS_SCOPE = "TRANSCRIPTS"
export const ALL_SCOPE = "ALL"
export const STREAM_SCOPE = "STREAM"
export const DOWNLOADS_SCOPE = "COMPLETE"

/** The list / groups / stats query params a scope stands for. */
export function scopeParams(scope: string | null | undefined): Record<string, string | boolean> {
  if (!scope) return {}
  if (scope === TRANSCRIPTS_SCOPE) return { has_transcript: true }
  if (scope === ALL_SCOPE) return { status: "COMPLETE", all_types: true }
  if (scope === STREAM_SCOPE) return { status: "COMPLETE", media_type: "STREAM" }
  return { status: scope }
}

/** Scopes listing finished media, which share the library's controls: play, group, rate. */
export function isCompleteScope(scope: string): boolean {
  return scope === DOWNLOADS_SCOPE || scope === ALL_SCOPE || scope === STREAM_SCOPE
}

/** Types the app keeps no media file for; they play through the YouTube embed. */
export function isNoFileType(mediaType: string | null | undefined): boolean {
  return mediaType === "TRANSCRIPT" || mediaType === "STREAM"
}

export const NO_FILE_TYPE_LABELS: Record<string, string> = {
  TRANSCRIPT: "Transcript only",
  STREAM: "Stream only",
}

/** Where a Transcripts-view row's transcript lives. */
export type TranscriptOrigin = "transcript-only" | "library" | "deleted"

export function transcriptOrigin(row: { media_type: string; status?: string }): TranscriptOrigin {
  if (row.media_type === "TRANSCRIPT") return "transcript-only"
  return row.status === "DELETED" ? "deleted" : "library"
}

export const TRANSCRIPT_ORIGIN_LABELS: Record<TranscriptOrigin, string> = {
  "transcript-only": "Transcript only",
  library: "In library",
  deleted: "Deleted",
}

/**
 * A row's type badge. The Transcripts view says where each transcript lives, which is
 * what a mixed list needs; the media type alone can't tell a deleted video from a kept one.
 */
export function mediaTypeLabel(
  scope: string,
  row: { media_type: string; status?: string },
): string {
  if (scope === TRANSCRIPTS_SCOPE) return TRANSCRIPT_ORIGIN_LABELS[transcriptOrigin(row)]
  return NO_FILE_TYPE_LABELS[row.media_type] ?? row.media_type
}

/** The Transcripts view mixes in deleted media, which, as in the Library, isn't rated. */
export function isRatable(scope: string, row: { status?: string }): boolean {
  return isCompleteScope(scope) || (scope === TRANSCRIPTS_SCOPE && row.status === "COMPLETE")
}
