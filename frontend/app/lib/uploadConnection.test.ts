import { describe, expect, it } from "vitest"

import {
  uploadCommand,
  uploadScriptCommand,
  uploadUrl,
  uploadWithTranscriptCommand,
} from "./uploadConnection"

describe("uploadUrl", () => {
  it("resolves production's relative API path against the page origin", () => {
    expect(uploadUrl("/api/uploads", "https://hoarder.example.com")).toBe(
      "https://hoarder.example.com/api/uploads"
    )
  })

  it("keeps dev's absolute API URL, which is on another port than the page", () => {
    expect(uploadUrl("http://nas:8000/uploads", "http://nas:3000")).toBe("http://nas:8000/uploads")
  })

  it("has no slash at the end", () => {
    expect(uploadUrl("/api/uploads/", "http://nas:8000")).toBe("http://nas:8000/api/uploads")
  })
})

describe("uploadCommand", () => {
  it("ends the address with a slash, so that curl adds the file name", () => {
    expect(uploadCommand("http://nas:8000/api/uploads", "ytdlh_abc")).toBe(
      'curl -T "episode.mp3" -H "Authorization: Bearer ytdlh_abc" "http://nas:8000/api/uploads/"'
    )
  })
})

describe("uploadWithTranscriptCommand", () => {
  it("names the file in the address and asks for a transcript", () => {
    expect(uploadWithTranscriptCommand("http://nas:8000/api/uploads", "ytdlh_abc")).toBe(
      'curl -T "episode.mp3" -H "Authorization: Bearer ytdlh_abc" ' +
        '"http://nas:8000/api/uploads/episode.mp3?transcript=true"'
    )
  })
})

describe("uploadScriptCommand", () => {
  it("sets what the script reads, then runs it over a folder with transcripts", () => {
    expect(uploadScriptCommand("http://nas:8000/api/uploads", "ytdlh_abc")).toBe(
      'export YT_HOARDER_UPLOAD_URL="http://nas:8000/api/uploads"\n' +
        'export YT_HOARDER_UPLOAD_TOKEN="ytdlh_abc"\n' +
        "python3 upload_media.py --transcript ./podcasts"
    )
  })
})
