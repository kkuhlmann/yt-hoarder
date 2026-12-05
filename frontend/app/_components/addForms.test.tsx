// @vitest-environment jsdom
import { afterEach, describe, expect, it, vi } from "vitest"
import { cleanup, render, screen } from "@testing-library/react"
import { DownloadButton } from "./DownloadButton"
import { AddSubscriptionButton } from "./AddSubscriptionButton"
import { INITIAL_DOWNLOAD_OPTIONS } from "./downloadOptions"

afterEach(cleanup)

// The desktop themes paint the page background dark and their surfaces light, so a
// control sitting straight on the page can't read well against both. The add-forms
// sit on a card surface for that reason.
describe("add-forms sit on a surface", () => {
  it("puts the download form on a card", () => {
    render(<DownloadButton options={INITIAL_DOWNLOAD_OPTIONS} setOptions={vi.fn()} />)
    const input = screen.getByPlaceholderText("Paste video URL...")
    expect(input.closest(".bg-bg-terminal")).not.toBeNull()
  })

  it("puts the subscription form on a card", () => {
    render(
      <AddSubscriptionButton
        options={{
          mode: "VIDEO",
          overwrite: false,
          url: "",
          generate_transcript: false,
          download_quality: "BEST",
          audio_quality: "BEST",
        }}
        setOptions={vi.fn()}
        fetchSubscriptions={vi.fn()}
        setSubscriptions={vi.fn()}
        setPageCount={vi.fn()}
        pageNumber={1}
      />
    )
    const input = screen.getByPlaceholderText("Channel or Playlist URL")
    expect(input.closest(".bg-bg-terminal")).not.toBeNull()
  })
})
