import { describe, expect, it } from "vitest"
import {
  upgradeRequestBody,
  upgradeStartedMessage,
  upgradeTargets,
} from "./mediaUpgrade"

const URL = "https://www.youtube.com/watch?v=abc"

describe("upgradeTargets", () => {
  it.each([
    ["STREAM", ["VIDEO", "AUDIO"]],
    ["TRANSCRIPT", ["VIDEO", "AUDIO"]],
    ["VIDEO", []],
    ["AUDIO", []],
    [undefined, []],
  ])("offers a %s item %o", (mediaType, targets) => {
    expect(upgradeTargets(mediaType)).toEqual(targets)
  })
})

describe("upgradeRequestBody", () => {
  it("downloads as asked, never asking for a transcript", () => {
    expect(upgradeRequestBody(URL, "AUDIO")).toMatchObject({
      url: URL,
      media_type: "AUDIO",
      audio_only: true,
      generate_transcript: false,
      overwrite: false,
      download_playlist: false,
    })
    expect(upgradeRequestBody(URL, "VIDEO")).toMatchObject({
      media_type: "VIDEO",
      audio_only: false,
      generate_transcript: false,
    })
  })

  it.each([
    ["VIDEO", { download_quality: "720P", audio_quality: "BEST" }],
    ["AUDIO", { download_quality: "BEST", audio_quality: "720P" }],
  ] as const)("puts a %s quality in its own field", (target, fields) => {
    expect(upgradeRequestBody(URL, target, "720P")).toMatchObject(fields)
  })

  it("defaults to the best quality", () => {
    expect(upgradeRequestBody(URL, "VIDEO")).toMatchObject({
      download_quality: "BEST",
      audio_quality: "BEST",
    })
  })
})

describe("upgradeStartedMessage", () => {
  it("says the owner's item changes in place", () => {
    expect(upgradeStartedMessage("VIDEO", "STREAM", true)).toBe(
      "Downloading the video. The item becomes a video when it finishes."
    )
    expect(upgradeStartedMessage("AUDIO", "TRANSCRIPT", true)).toBe(
      "Downloading the audio. The item becomes audio when it finishes."
    )
  })

  it("names what replaces what for anyone else", () => {
    expect(upgradeStartedMessage("AUDIO", "TRANSCRIPT", false)).toBe(
      "Downloading the audio. It replaces the transcript-only entry when it finishes."
    )
    expect(upgradeStartedMessage("VIDEO", "STREAM", false)).toBe(
      "Downloading the video. It replaces the stream-only entry when it finishes."
    )
  })
})
