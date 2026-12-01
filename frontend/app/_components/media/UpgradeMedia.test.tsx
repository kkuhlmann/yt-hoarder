// @vitest-environment jsdom
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest"
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react"

const post = vi.fn()

vi.mock("axios", () => {
  const axios = {
    post: (...args: unknown[]) => post(...args),
    defaults: { withCredentials: false },
    interceptors: { response: { use: () => {} } },
    isCancel: () => false,
    isAxiosError: () => false,
  }
  return { default: axios, isCancel: axios.isCancel, isAxiosError: axios.isAxiosError }
})
vi.mock("react-hot-toast", () => ({ default: { success: vi.fn(), error: vi.fn() } }))

const { StreamTranscriptButton, UpgradeMediaButton, UpgradeMediaControls } = await import(
  "./UpgradeMedia"
)
const { ActionMenu } = await import("@/app/_components/data/ActionMenu")

const URL = "https://www.youtube.com/watch?v=abc"

beforeEach(() => {
  post.mockResolvedValue({ data: {} })
})
afterEach(() => {
  cleanup()
  post.mockReset()
})

const radio = (name: RegExp) => screen.getByRole("radio", { name })
const submit = (name: string) => screen.getByRole("button", { name })
const posted = async () => {
  await waitFor(() => expect(post).toHaveBeenCalledTimes(1))
  return post.mock.calls[0][1]
}

describe("UpgradeMediaControls", () => {
  it.each(["STREAM", "TRANSCRIPT"])("offers a %s item video or audio, and no transcript", (type) => {
    render(<UpgradeMediaControls item={{ url: URL, media_type: type }} />)

    expect(screen.getAllByRole("radio").map((r) => r.textContent)).toEqual(["Video", "Audio"])
    expect(screen.queryByRole("checkbox")).toBeNull()
  })

  it("starts nothing until submitted, then sends the type and quality together", async () => {
    render(<UpgradeMediaControls item={{ url: URL, media_type: "STREAM" }} />)

    fireEvent.click(radio(/Audio/))
    fireEvent.change(screen.getByLabelText("Audio quality"), { target: { value: "64K" } })
    expect(post).not.toHaveBeenCalled()

    fireEvent.click(submit("Download audio"))
    expect(await posted()).toMatchObject({
      url: URL,
      media_type: "AUDIO",
      audio_quality: "64K",
      generate_transcript: false,
    })
  })

  it("downloads a transcript-only item at the chosen video quality", async () => {
    render(<UpgradeMediaControls item={{ url: URL, media_type: "TRANSCRIPT" }} />)

    fireEvent.change(screen.getByLabelText("Video quality"), { target: { value: "720P" } })
    fireEvent.click(submit("Download video"))
    expect(await posted()).toMatchObject({ media_type: "VIDEO", download_quality: "720P" })
  })
})

describe("UpgradeMediaButton inside the touch ⋯ menu", () => {
  it("stays open while choosing, then closes both menus on submit", async () => {
    render(<ActionMenu actions={<UpgradeMediaButton row={{ url: URL, media_type: "STREAM" }} />} />)
    fireEvent.click(screen.getByLabelText("Actions"))
    fireEvent.click(screen.getByTitle("Download this item"))

    fireEvent.click(radio(/Audio/))
    fireEvent.change(screen.getByLabelText("Audio quality"), { target: { value: "96K" } })
    expect(screen.getByTitle("Download this item")).toBeTruthy()

    fireEvent.click(submit("Download audio"))
    expect(await posted()).toMatchObject({ media_type: "AUDIO", audio_quality: "96K" })
    await waitFor(() => expect(screen.queryByTitle("Download this item")).toBeNull())
  })
})

describe("StreamTranscriptButton", () => {
  it("indexes a stream-only item's transcript as a transcript-only item", async () => {
    render(<StreamTranscriptButton row={{ url: URL, media_type: "STREAM" }} />)

    fireEvent.click(screen.getByTitle("Generate transcript"))
    expect(await posted()).toMatchObject({ url: URL, media_type: "TRANSCRIPT" })
  })
})
