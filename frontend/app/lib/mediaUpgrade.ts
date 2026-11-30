/**
 * Keeping more of an item the library already has: a stream-only item can be downloaded or
 * indexed, and a transcript-only one downloaded. Each is an ordinary `POST /ytdl/` of the
 * same URL under the new type; the lesser row hides behind the new one once it completes.
 */
export type UpgradeTarget = "VIDEO" | "AUDIO" | "TRANSCRIPT"

const TARGETS: Record<string, UpgradeTarget[]> = {
  STREAM: ["VIDEO", "AUDIO", "TRANSCRIPT"],
  TRANSCRIPT: ["VIDEO", "AUDIO"],
}

export const UPGRADE_LABELS: Record<UpgradeTarget, string> = {
  VIDEO: "Download video",
  AUDIO: "Download audio",
  TRANSCRIPT: "Index transcript",
}

export function upgradeTargets(mediaType: string | null | undefined): UpgradeTarget[] {
  return (mediaType && TARGETS[mediaType]) || []
}

/**
 * The download request for an upgrade. From a transcript-only item it keeps a transcript:
 * the full row only replaces the transcript-only one once it has transcript blocks, so
 * without one both would stay listed.
 */
export function upgradeRequestBody(url: string, target: UpgradeTarget, from: string) {
  return {
    url,
    media_type: target,
    audio_only: target === "AUDIO",
    download_playlist: false,
    overwrite: false,
    generate_transcript: from === "TRANSCRIPT",
    download_quality: "BEST",
    audio_quality: "BEST",
  }
}

export function upgradeStartedMessage(target: UpgradeTarget, from: string): string {
  const kind = from === "TRANSCRIPT" ? "transcript-only" : "stream-only"
  const what = target === "TRANSCRIPT" ? "Indexing the transcript" : `Downloading the ${target.toLowerCase()}`
  return `${what}. It replaces the ${kind} entry when it finishes.`
}
