/**
 * Keeping more of an item the library already has: downloading a stream-only or
 * transcript-only item as video or audio (the upgrade menu). It is an ordinary `POST /ytdl/`
 * of the same URL under the new type. The owner's item turns into it in place once the
 * download lands; anyone else gets a row of their own, which the item then hides behind.
 */
export type UpgradeTarget = "VIDEO" | "AUDIO"

const TARGETS: Record<string, UpgradeTarget[]> = {
  STREAM: ["VIDEO", "AUDIO"],
  TRANSCRIPT: ["VIDEO", "AUDIO"],
}

export const UPGRADE_LABELS: Record<UpgradeTarget, string> = {
  VIDEO: "Download video",
  AUDIO: "Download audio",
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

/**
 * The toast for a started upgrade. `inPlace`: the server is changing the caller's own item
 * (`in_place_media_details_id` in its reply) rather than making them a row of their own.
 */
export function upgradeStartedMessage(target: UpgradeTarget, from: string, inPlace: boolean): string {
  const what = `Downloading the ${target.toLowerCase()}`
  if (inPlace) {
    return `${what}. The item becomes ${target === "VIDEO" ? "a video" : "audio"} when it finishes.`
  }
  const kind = from === "TRANSCRIPT" ? "transcript-only" : "stream-only"
  return `${what}. It replaces the ${kind} entry when it finishes.`
}
