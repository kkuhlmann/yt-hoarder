/**
 * What a delete may leave of an item: its owner (or an admin) can keep a lesser type of it in
 * place instead of deleting it outright (`DELETE /media-details/{id}?keep=`).
 */
export type DeleteKeep = "TRANSCRIPT" | "STREAM" | null

export type DeleteKeepOption = { value: DeleteKeep; label: string; hint: string }

const KEEP_TRANSCRIPT: DeleteKeepOption = {
  value: "TRANSCRIPT",
  label: "Keep the transcript",
  hint: "The file is deleted. It stays searchable, and watchable from its source.",
}
const KEEP_FOR_STREAMING: DeleteKeepOption = {
  value: "STREAM",
  label: "Keep for streaming",
  hint: "The file and transcript are deleted. It stays in your library to watch from its source.",
}
const DELETE: DeleteKeepOption = {
  value: null,
  label: "Delete",
  hint: "It leaves your library.",
}

/**
 * The choices a delete of this item offers, the least destructive first. Empty when there
 * is nothing to choose: a stream-only item has nothing lesser to become.
 */
export function deleteKeepOptions(item: {
  media_type: string
  transcript_block_count?: number
}): DeleteKeepOption[] {
  if (item.media_type === "TRANSCRIPT") return [KEEP_FOR_STREAMING, DELETE]
  if (item.media_type !== "AUDIO" && item.media_type !== "VIDEO") return []
  return (item.transcript_block_count ?? 0) > 0
    ? [KEEP_TRANSCRIPT, KEEP_FOR_STREAMING, DELETE]
    : [KEEP_FOR_STREAMING, DELETE]
}

/**
 * The choices for deleting several items at once. Keeping transcripts keeps each item's if
 * it has one, and keeps the rest for streaming, as the server does.
 */
export function bulkDeleteKeepOptions(items: { media_type: string }[]): DeleteKeepOption[] {
  if (items.some((item) => item.media_type === "AUDIO" || item.media_type === "VIDEO")) {
    return [
      {
        value: "TRANSCRIPT",
        label: "Keep transcripts",
        hint: "Files are deleted. Items with a transcript stay searchable; the rest stay for streaming.",
      },
      KEEP_FOR_STREAMING,
      DELETE,
    ]
  }
  if (items.some((item) => item.media_type === "TRANSCRIPT")) return [KEEP_FOR_STREAMING, DELETE]
  return []
}
