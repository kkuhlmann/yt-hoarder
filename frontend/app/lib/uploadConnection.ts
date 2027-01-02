export function uploadUrl(apiUploadsUrl: string, origin: string): string {
  return new URL(apiUploadsUrl, origin).href.replace(/\/$/, "")
}

export function uploadCommand(url: string, token: string): string {
  return `${curlUpload(token)} "${url}/"`
}

export function uploadWithTranscriptCommand(url: string, token: string): string {
  return `${curlUpload(token)} "${url}/episode.mp3?transcript=true"`
}

export function uploadScriptCommand(url: string, token: string): string {
  return [
    `export YT_HOARDER_UPLOAD_URL="${url}"`,
    `export YT_HOARDER_UPLOAD_TOKEN="${token}"`,
    "python3 upload_media.py --transcript ./podcasts",
  ].join("\n")
}

function curlUpload(token: string): string {
  return `curl -T "episode.mp3" -H "Authorization: Bearer ${token}"`
}
