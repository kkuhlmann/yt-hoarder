// @vitest-environment jsdom
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest"
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react"
import axios from "axios"
import toast from "react-hot-toast"
import { AddToPlaylistDialog } from "./AddToPlaylistDialog"

vi.mock("axios", async (importOriginal) => {
  const actual = await importOriginal<typeof import("axios")>()
  return {
    default: {
      ...actual.default,
      get: vi.fn(),
      post: vi.fn(),
    },
  }
})
vi.mock("react-hot-toast", () => ({ default: { success: vi.fn(), error: vi.fn() } }))
const syncPlaylistQueue = vi.fn()
vi.mock("@/app/context/MediaPlayerContext", () => ({
  useMediaPlayer: () => ({ syncPlaylistQueue }),
}))

const get = vi.mocked(axios.get)
const post = vi.mocked(axios.post)

const PLAYLISTS = [
  { id: 1, name: "Morning", media_count: 3 },
  { id: 2, name: "Gym", media_count: 5 },
  { id: 3, name: "Chill", media_count: 7 },
]

function mockFetch(memberOf: number[] = []) {
  get.mockImplementation(async (url: string) => {
    if (url.includes("/playlists/containing/")) return { data: { playlist_ids: memberOf } }
    return { data: { records: PLAYLISTS } }
  })
}

function renderDialog(ids: number[] = [42]) {
  const onOpenChange = vi.fn()
  render(
    <AddToPlaylistDialog
      open
      onOpenChange={onOpenChange}
      mediaDetailsIds={ids}
      mediaTitle="Some track"
    />
  )
  return { onOpenChange }
}

const row = async (name: string) => (await screen.findByText(name)).closest("button")!

beforeEach(() => {
  vi.clearAllMocks()
})
afterEach(cleanup)

describe("AddToPlaylistDialog multi-select", () => {
  it("adds the track to every ticked playlist", async () => {
    mockFetch()
    post.mockResolvedValue({ data: {} })
    const { onOpenChange } = renderDialog()

    fireEvent.click(await row("Morning"))
    fireEvent.click(await row("Chill"))

    expect((await row("Morning")).getAttribute("aria-pressed")).toBe("true")
    expect((await row("Chill")).getAttribute("aria-pressed")).toBe("true")
    expect((await row("Gym")).getAttribute("aria-pressed")).toBe("false")

    fireEvent.click(screen.getByRole("button", { name: "Add to 2 Playlists" }))

    await waitFor(() => expect(onOpenChange).toHaveBeenCalledWith(false))
    expect(post).toHaveBeenCalledTimes(2)
    expect(post).toHaveBeenCalledWith(expect.stringMatching(/\/playlists\/1\/media$/), {
      media_details_id: 42,
    })
    expect(post).toHaveBeenCalledWith(expect.stringMatching(/\/playlists\/3\/media$/), {
      media_details_id: 42,
    })
    expect(syncPlaylistQueue).toHaveBeenCalledWith(1)
    expect(syncPlaylistQueue).toHaveBeenCalledWith(3)
    expect(toast.success).toHaveBeenCalledWith("Added to 2 playlists")
  })

  it("unticks a playlist on a second click", async () => {
    mockFetch()
    renderDialog()

    fireEvent.click(await row("Gym"))
    fireEvent.click(await row("Gym"))

    expect((await row("Gym")).getAttribute("aria-pressed")).toBe("false")
    expect(screen.getByRole("button", { name: "Add to Playlist" }).hasAttribute("disabled")).toBe(
      true
    )
  })

  it("keeps playlists that already hold the track locked", async () => {
    mockFetch([2])
    renderDialog()

    const gym = await row("Gym")
    expect(gym.hasAttribute("aria-pressed")).toBe(false)
    expect(gym.textContent).toContain("Added")
    fireEvent.click(gym)

    expect(screen.getByRole("button", { name: "Add to Playlist" }).hasAttribute("disabled")).toBe(
      true
    )
  })

  it("stays open with the failed playlist still ticked when one add fails", async () => {
    mockFetch()
    post.mockImplementation(async (url: string) => {
      if (url.includes("/playlists/3/")) throw new Error("boom")
      return { data: {} }
    })
    const { onOpenChange } = renderDialog()

    fireEvent.click(await row("Morning"))
    fireEvent.click(await row("Chill"))
    fireEvent.click(screen.getByRole("button", { name: "Add to 2 Playlists" }))

    await waitFor(() => expect(toast.error).toHaveBeenCalledWith("Failed to add to 1 playlist"))
    expect(onOpenChange).not.toHaveBeenCalled()
    expect(toast.success).toHaveBeenCalledWith("Added to 1 playlist")
    expect((await row("Chill")).getAttribute("aria-pressed")).toBe("true")
    expect((await row("Morning")).textContent).toContain("Added")
  })

  it("posts the bulk endpoint per playlist and sums the counts", async () => {
    mockFetch()
    post.mockResolvedValue({ data: { added: 2, already_present: 1, invalid: 0 } })
    const { onOpenChange } = renderDialog([7, 8, 9])

    fireEvent.click(await row("Morning"))
    fireEvent.click(await row("Gym"))
    fireEvent.click(screen.getByRole("button", { name: "Add to 2 Playlists" }))

    await waitFor(() => expect(onOpenChange).toHaveBeenCalledWith(false))
    expect(get).not.toHaveBeenCalledWith(
      expect.stringContaining("/containing/"),
      expect.anything()
    )
    expect(post).toHaveBeenCalledWith(expect.stringMatching(/\/playlists\/1\/media\/bulk$/), {
      media_details_ids: [7, 8, 9],
    })
    expect(post).toHaveBeenCalledWith(expect.stringMatching(/\/playlists\/2\/media\/bulk$/), {
      media_details_ids: [7, 8, 9],
    })
    expect(toast.success).toHaveBeenCalledWith("Added 4 to 2 playlists, 2 already present")
  })
})
