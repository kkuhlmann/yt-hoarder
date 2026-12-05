// @vitest-environment jsdom
import { afterEach, describe, expect, it, vi } from "vitest"
import { cleanup, fireEvent, render, screen } from "@testing-library/react"
import { MediaModeSelector, formMediaFields, keepsMedia, modeFor } from "./downloadOptions"

afterEach(cleanup)

describe("formMediaFields", () => {
  it.each([
    ["VIDEO", false],
    ["AUDIO", true],
    ["TRANSCRIPT", false],
    ["STREAM", false],
  ] as const)("submits %s with audio_only %s", (mode, audioOnly) => {
    expect(formMediaFields(mode)).toEqual({ media_type: mode, audio_only: audioOnly })
  })
})

describe("keepsMedia", () => {
  it("is true only for the modes that download", () => {
    expect(["VIDEO", "AUDIO", "TRANSCRIPT", "STREAM"].filter((m) => keepsMedia(m as never))).toEqual([
      "VIDEO",
      "AUDIO",
    ])
  })
})

describe("modeFor", () => {
  it.each([
    ["STREAM", false, "STREAM"],
    ["TRANSCRIPT", true, "TRANSCRIPT"],
    ["AUDIO", false, "AUDIO"],
    ["VIDEO", false, "VIDEO"],
    [null, true, "AUDIO"],
  ])("reads %s (audio_only %s) as %s", (mediaType, audioOnly, mode) => {
    expect(modeFor(mediaType, audioOnly)).toBe(mode)
  })
})

describe("MediaModeSelector", () => {
  it("marks the chosen mode and reports a new one", () => {
    const onChange = vi.fn()
    render(<MediaModeSelector value="VIDEO" onChange={onChange} />)

    const radios = screen.getAllByRole("radio")
    expect(radios.map((r) => r.getAttribute("aria-checked"))).toEqual([
      "true",
      "false",
      "false",
      "false",
    ])

    fireEvent.click(radios[3])
    expect(onChange).toHaveBeenCalledWith("STREAM")
  })
})
