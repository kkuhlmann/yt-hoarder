/**
 * Keeping more of an item the library already has: either kind can be downloaded (the upgrade
 * menu), and a stream-only item indexed (its Generate transcript control). Each is an
 * ordinary `POST /ytdl/` of the same URL under the new type; the lesser row hides behind the
 * new one once it completes.
 */
export type UpgradeTarget = "VIDEO" | "AUDIO" | "TRANSCRIPT"

const TARGETS: Record<string, UpgradeTarget[]> = {
  STREAM: ["VIDEO", "AUDIO"],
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
 * The download request for an upgrade, at `quality` (video resolution or audio bitrate).
 * It never asks for a transcript: one is generated afterwards like any download's, and a
 * transcript-only item's existing one is copied over by the download job.
 */
export function upgradeRequestBody(url: string, target: UpgradeTarget, quality = "BEST") {
  return {
    url,
    media_type: target,
    audio_only: target === "AUDIO",
    download_playlist: false,
    overwrite: false,
    generate_transcript: false,
    download_quality: target === "VIDEO" ? quality : "BEST",
    audio_quality: target === "AUDIO" ? quality : "BEST",
  }
}

export function upgradeStartedMessage(target: UpgradeTarget, from: string): string {
  const kind = from === "TRANSCRIPT" ? "transcript-only" : "stream-only"
  const what = target === "TRANSCRIPT" ? "Indexing the transcript" : `Downloading the ${target.toLowerCase()}`
  return `${what}. It replaces the ${kind} entry when it finishes.`
}
