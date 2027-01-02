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

const { UpgradeMediaButton, UpgradeMediaPageButton, UpgradeStatus } = await import(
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

describe("an uploaded item", () => {
  const item = { url: "upload:3:9f2c", media_type: "TRANSCRIPT" }

  it("has no Download button in its page header", () => {
    const { container } = render(<UpgradeMediaPageButton item={item} />)

    expect(container.innerHTML).toBe("")
  })

  it("has no Download row action", () => {
    const { container } = render(<UpgradeMediaButton row={item} />)

    expect(container.innerHTML).toBe("")
  })
})

describe("UpgradeMediaPageButton", () => {
  const open = () => fireEvent.click(screen.getByRole("button", { name: "Download" }))

  it.each([
    ["STREAM", "Nothing is downloaded."],
    ["TRANSCRIPT", "Only the transcript is kept."],
  ])("offers a %s item video or audio, and no transcript", (type, note) => {
    render(<UpgradeMediaPageButton item={{ url: URL, media_type: type }} />)
    expect(screen.queryByRole("radio")).toBeNull()

    open()
    expect(screen.getByText(note)).toBeTruthy()
    expect(screen.getAllByRole("radio").map((r) => r.textContent)).toEqual(["Video", "Audio"])
    expect(screen.queryByRole("checkbox")).toBeNull()
  })

  it("starts nothing until submitted, then sends the type and quality together", async () => {
    const onStarted = vi.fn()
    post.mockResolvedValue({ data: { task_id: "dl-9", in_place_media_details_id: 3 } })
    render(<UpgradeMediaPageButton item={{ url: URL, media_type: "STREAM" }} onStarted={onStarted} />)
    open()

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
    await waitFor(() =>
      expect(onStarted).toHaveBeenCalledWith("AUDIO", { taskId: "dl-9", inPlaceMediaId: 3 })
    )
    expect(screen.queryByRole("radio")).toBeNull()
  })

  it("downloads a transcript-only item at the chosen video quality", async () => {
    render(<UpgradeMediaPageButton item={{ url: URL, media_type: "TRANSCRIPT" }} />)
    open()

    fireEvent.change(screen.getByLabelText("Video quality"), { target: { value: "720P" } })
    fireEvent.click(submit("Download video"))
    expect(await posted()).toMatchObject({ media_type: "VIDEO", download_quality: "720P" })
  })

  it("offers nothing on an item with a file", () => {
    render(<UpgradeMediaPageButton item={{ url: URL, media_type: "VIDEO" }} />)

    expect(screen.queryByRole("button")).toBeNull()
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

describe("UpgradeStatus", () => {
  const actions = () => ({
    cancelTask: vi.fn().mockResolvedValue(undefined),
    retryTask: vi.fn().mockResolvedValue(undefined),
    markUpgradeQueued: vi.fn(),
  })
  const task = (status: string) => ({
    status,
    progress: 40,
    media_type: "VIDEO",
    task_id: "dl-1",
    record_id: 7,
  })
  const row = (status?: string) => ({
    media_details_id: 3,
    url: URL,
    media_type: "STREAM",
    upgrade_task: status ? task(status) : null,
  })

  it("offers the menu while nothing is changing the item", () => {
    render(<UpgradeStatus row={row()} canManage actions={actions()} />)

    expect(screen.getByTitle("Download this item")).toBeTruthy()
  })

  it.each([
    ["QUEUED", /queued: cancel/],
    ["IN_PROGRESS", /40%: cancel/],
  ])("lets the owner cancel a %s download", (status, title) => {
    const handlers = actions()
    render(<UpgradeStatus row={row(status)} canManage actions={handlers} />)

    fireEvent.click(screen.getByTitle(title))
    expect(handlers.cancelTask).toHaveBeenCalledWith("dl-1")
  })

  it.each(["FAILED", "CANCELLED"])("lets the owner retry a %s download", (status) => {
    const handlers = actions()
    render(<UpgradeStatus row={row(status)} canManage actions={handlers} />)

    fireEvent.click(screen.getByTitle(/retry$/))
    expect(handlers.retryTask).toHaveBeenCalledWith(7)
  })

  it("shows anyone else the state, with nothing to press", () => {
    render(<UpgradeStatus row={row("IN_PROGRESS")} canManage={false} actions={actions()} />)

    expect(screen.queryByRole("button")).toBeNull()
    expect(screen.getByTitle(/Downloading the video… 40%/)).toBeTruthy()
  })

  it("shows the owner's own item as queued once the server takes the request", async () => {
    post.mockResolvedValue({ data: { task_id: "dl-9", in_place_media_details_id: 3 } })
    const handlers = actions()
    render(<UpgradeStatus row={row()} canManage actions={handlers} />)

    fireEvent.click(screen.getByTitle("Download this item"))
    fireEvent.click(submit("Download video"))

    await waitFor(() =>
      expect(handlers.markUpgradeQueued).toHaveBeenCalledWith(3, "VIDEO", "dl-9")
    )
  })

  it("leaves the item as it is when someone else's row is made instead", async () => {
    post.mockResolvedValue({ data: { task_id: "dl-9", in_place_media_details_id: null } })
    const handlers = actions()
    render(<UpgradeStatus row={row()} canManage={false} actions={handlers} />)

    fireEvent.click(screen.getByTitle("Download this item"))
    fireEvent.click(submit("Download video"))

    await posted()
    expect(handlers.markUpgradeQueued).not.toHaveBeenCalled()
  })
})

describe("UpgradeMediaPageButton while a download runs", () => {
  it("shows its progress instead of the menu", () => {
    render(
      <UpgradeMediaPageButton
        item={{
          url: URL,
          media_type: "STREAM",
          upgrade_task: {
            status: "IN_PROGRESS",
            progress: 55,
            media_type: "AUDIO",
            task_id: "dl-1",
            record_id: 1,
          },
        }}
      />
    )

    const progress = screen.getByRole("button", { name: /Downloading the audio… 55%/ })
    expect((progress as HTMLButtonElement).disabled).toBe(true)
    expect(screen.queryByRole("button", { name: "Download" })).toBeNull()
  })
})
