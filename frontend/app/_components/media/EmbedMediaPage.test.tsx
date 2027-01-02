// @vitest-environment jsdom
import { afterEach, describe, expect, it, vi } from "vitest"
import { cleanup, fireEvent, render, screen } from "@testing-library/react"
import type { ReactNode } from "react"

import type { TranscriptDocument } from "@/app/_components/transcript/transcript"

let doc: TranscriptDocument | null = null
let offlineMode = false
const markUpgradeStarted = vi.fn()

vi.mock("@/app/_hooks/useMediaTranscript", () => ({
  useMediaTranscript: () => ({
    doc,
    failed: false,
    buttonState: "none",
    generate: vi.fn(),
    patchMedia: vi.fn(),
    markUpgradeStarted,
  }),
}))
vi.mock("@/app/context/OfflineContext", () => ({ useOffline: () => ({ offlineMode }) }))
vi.mock("@/app/context/MediaPlayerContext", () => ({
  useMediaPlayer: () => ({ closeAudioPlayer: vi.fn() }),
}))
vi.mock("@/app/_components/transcript/YouTubeEmbed", () => ({ YouTubeEmbed: () => null }))
vi.mock("@/app/_components/media/MediaPage", () => ({
  // The button stands in for a click on a line of the transcript.
  MediaPage: ({
    actions,
    children,
    onSeek,
  }: {
    actions?: ReactNode
    children: ReactNode
    onSeek: (seconds: number) => void
  }) => (
    <div>
      <header>{actions}</header>
      {children}
      <button onClick={() => onSeek(30)}>a line</button>
    </div>
  ),
}))
vi.mock("@/app/_components/media/MediaInfo", () => ({ MediaInfo: () => null }))
vi.mock("@/app/_components/media/UpgradeMedia", () => ({
  // Stands in for a submit the server accepted: for this item, or as a row of the user's own.
  UpgradeMediaPageButton: ({
    onStarted,
  }: {
    onStarted: (target: string, started: { taskId: string; inPlaceMediaId: number | null }) => void
  }) => (
    <>
      <button onClick={() => onStarted("VIDEO", { taskId: "dl-1", inPlaceMediaId: 1 })}>
        changes this item
      </button>
      <button onClick={() => onStarted("VIDEO", { taskId: "dl-2", inPlaceMediaId: null })}>
        makes a row of their own
      </button>
    </>
  ),
}))
vi.mock("react-hot-toast", () => ({ default: { success: vi.fn(), error: vi.fn() } }))

const { EmbedMediaPage } = await import("./EmbedMediaPage")

const item = (
  youtubeId: string | null,
  {
    mediaType = "STREAM",
    status = "COMPLETE",
    url = "https://www.youtube.com/watch?v=abc",
    blocks = [] as TranscriptDocument["blocks"],
  } = {}
): TranscriptDocument => ({
  media: {
    id: 1,
    url,
    title: "A Talk",
    channel: "Lectures",
    media_type: mediaType,
    status,
    duration: 600,
    release_timestamp: null,
    thumbnail_path: null,
    playable: false,
    rating: null,
    play_count: 0,
    playback_position: 120,
    owner_id: 1,
    transcript_task_status: null,
    transcript_task_progress: null,
  },
  youtube_id: youtubeId,
  blocks,
})

afterEach(() => {
  cleanup()
  offlineMode = false
  markUpgradeStarted.mockClear()
  vi.restoreAllMocks()
})

describe("EmbedMediaPage opened from a row's scissors", () => {
  it("opens ready to clip", () => {
    doc = item("abc")
    render(<EmbedMediaPage target={{ mediaId: 1, seconds: null, clip: true }} onReturn={vi.fn()} />)

    expect(screen.getByText("Clip Selection")).toBeTruthy()
  })

  it("opens as usual otherwise", () => {
    doc = item("abc")
    render(<EmbedMediaPage target={{ mediaId: 1, seconds: null }} onReturn={vi.fn()} />)

    expect(screen.queryByText("Clip Selection")).toBeNull()
    expect(screen.getByRole("button", { name: /Create Clip/ })).toBeTruthy()
  })

  it("can't clip a source that isn't YouTube", () => {
    doc = item(null)
    render(<EmbedMediaPage target={{ mediaId: 1, seconds: null, clip: true }} onReturn={vi.fn()} />)

    expect(screen.queryByText("Clip Selection")).toBeNull()
    expect(screen.queryByRole("button", { name: /Create Clip/ })).toBeNull()
  })
})

describe("EmbedMediaPage starting a download", () => {
  it("shows a change of this item at once, and watches it land", () => {
    doc = item("abc")
    render(<EmbedMediaPage target={{ mediaId: 1, seconds: null }} onReturn={vi.fn()} />)

    fireEvent.click(screen.getByText("changes this item"))
    expect(markUpgradeStarted).toHaveBeenCalledWith("VIDEO", "dl-1")
  })

  it("leaves the item alone when the user gets a row of their own", () => {
    doc = item("abc")
    render(<EmbedMediaPage target={{ mediaId: 1, seconds: null }} onReturn={vi.fn()} />)

    fireEvent.click(screen.getByText("makes a row of their own"))
    expect(markUpgradeStarted).not.toHaveBeenCalled()
  })
})

describe("EmbedMediaPage's Download action", () => {
  it.each(["STREAM", "TRANSCRIPT"])("is in the header of a %s item", (mediaType) => {
    doc = item("abc", { mediaType })
    render(<EmbedMediaPage target={{ mediaId: 1, seconds: null }} onReturn={vi.fn()} />)

    expect(screen.getByRole("banner").textContent).toContain("changes this item")
  })

  it("isn't offered offline", () => {
    doc = item("abc")
    offlineMode = true
    render(<EmbedMediaPage target={{ mediaId: 1, seconds: null }} onReturn={vi.fn()} />)

    expect(screen.queryByText("changes this item")).toBeNull()
  })

  it("isn't offered on deleted media that kept its transcript", () => {
    doc = item("abc", { mediaType: "VIDEO", status: "DELETED" })
    render(<EmbedMediaPage target={{ mediaId: 1, seconds: null }} onReturn={vi.fn()} />)

    expect(screen.queryByText("changes this item")).toBeNull()
  })
})

describe("EmbedMediaPage of a source it can't play", () => {
  const openPage = (url: string) => {
    doc = item(null, { mediaType: "TRANSCRIPT", url })
    const open = vi.spyOn(window, "open").mockReturnValue(null)
    render(<EmbedMediaPage target={{ mediaId: 1, seconds: null }} onReturn={vi.fn()} />)
    fireEvent.click(screen.getByText("a line"))
    return open
  }

  it("opens a web source at the line that was clicked", () => {
    const open = openPage("https://example.com/a")

    expect(open).toHaveBeenCalledWith(
      "https://example.com/a?t=30",
      "_blank",
      "noopener,noreferrer"
    )
    expect(screen.getByText(/Pick a passage to open it there/)).toBeTruthy()
  })

  it("opens nothing for an upload, and says its file is gone", () => {
    const open = openPage("upload:3:9f2c")

    expect(open).not.toHaveBeenCalled()
    expect(
      screen.getByText("The file of this upload was deleted. Only the transcript is kept.")
    ).toBeTruthy()
    expect(screen.queryByText(/can't be played here/)).toBeNull()
  })
})
