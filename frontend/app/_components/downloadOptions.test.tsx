// @vitest-environment jsdom
import { afterEach, describe, expect, it, vi } from "vitest"
import { cleanup, fireEvent, render, screen } from "@testing-library/react"
import {
  MediaModeSelector,
  OptionToggle,
  formMediaFields,
  keepsMedia,
  modeFor,
} from "./downloadOptions"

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

// Faded inactive controls fell under 4.5:1 in about half the themes; the unchosen
// state is told apart by its missing background, not by dimming the label.
describe("inactive controls keep full text contrast", () => {
  it("does not dim an unchosen mode", () => {
    render(<MediaModeSelector value="VIDEO" onChange={vi.fn()} />)
    const audio = screen.getAllByRole("radio")[1]
    expect(audio.className).toContain("text-text-secondary")
    expect(audio.className).not.toMatch(/\bopacity-/)
  })

  it("does not dim an unchecked option", () => {
    render(<OptionToggle label="Playlist" checked={false} onChange={vi.fn()} />)
    const label = screen.getByText("Playlist").closest("label")!
    expect(label.className).not.toMatch(/\bopacity-/)
  })
})
