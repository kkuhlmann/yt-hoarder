import { describe, expect, it } from "vitest"
import { upgradeRequestBody, upgradeStartedMessage, upgradeTargets } from "./mediaUpgrade"

const URL = "https://www.youtube.com/watch?v=abc"

describe("upgradeTargets", () => {
  it.each([
    ["STREAM", ["VIDEO", "AUDIO", "TRANSCRIPT"]],
    ["TRANSCRIPT", ["VIDEO", "AUDIO"]],
    ["VIDEO", []],
    ["AUDIO", []],
    [undefined, []],
  ])("offers a %s item %o", (mediaType, targets) => {
    expect(upgradeTargets(mediaType)).toEqual(targets)
  })
})

describe("upgradeRequestBody", () => {
  it("downloads a stream-only item as asked, with no transcript", () => {
    expect(upgradeRequestBody(URL, "AUDIO", "STREAM")).toMatchObject({
      url: URL,
      media_type: "AUDIO",
      audio_only: true,
      generate_transcript: false,
      overwrite: false,
      download_playlist: false,
    })
  })

  it("keeps a transcript-only item's transcript, so the download can replace it", () => {
    expect(upgradeRequestBody(URL, "VIDEO", "TRANSCRIPT")).toMatchObject({
      media_type: "VIDEO",
      audio_only: false,
      generate_transcript: true,
    })
  })
})

describe("upgradeStartedMessage", () => {
  it("names what replaces what", () => {
    expect(upgradeStartedMessage("TRANSCRIPT", "STREAM")).toBe(
      "Indexing the transcript. It replaces the stream-only entry when it finishes."
    )
    expect(upgradeStartedMessage("AUDIO", "TRANSCRIPT")).toBe(
      "Downloading the audio. It replaces the transcript-only entry when it finishes."
    )
  })
})
