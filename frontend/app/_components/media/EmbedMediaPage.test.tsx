// @vitest-environment jsdom
import { afterEach, describe, expect, it, vi } from "vitest"
import { cleanup, render, screen } from "@testing-library/react"
import type { ReactNode } from "react"

import type { TranscriptDocument } from "@/app/_components/transcript/transcript"

let doc: TranscriptDocument | null = null

vi.mock("@/app/_hooks/useMediaTranscript", () => ({
  useMediaTranscript: () => ({
    doc,
    failed: false,
    buttonState: "none",
    generate: vi.fn(),
    patchMedia: vi.fn(),
  }),
}))
vi.mock("@/app/context/OfflineContext", () => ({ useOffline: () => ({ offlineMode: false }) }))
vi.mock("@/app/context/MediaPlayerContext", () => ({
  useMediaPlayer: () => ({ closeAudioPlayer: vi.fn() }),
}))
vi.mock("@/app/_components/transcript/YouTubeEmbed", () => ({ YouTubeEmbed: () => null }))
vi.mock("@/app/_components/media/MediaPage", () => ({
  MediaPage: ({ children }: { children: ReactNode }) => <div>{children}</div>,
}))
vi.mock("@/app/_components/media/MediaInfo", () => ({ MediaInfo: () => null }))
vi.mock("@/app/_components/media/UpgradeMedia", () => ({ UpgradeMediaControls: () => null }))
vi.mock("react-hot-toast", () => ({ default: { success: vi.fn(), error: vi.fn() } }))

const { EmbedMediaPage } = await import("./EmbedMediaPage")

const item = (youtubeId: string | null): TranscriptDocument => ({
  media: {
    id: 1,
    url: "https://www.youtube.com/watch?v=abc",
    title: "A Talk",
    channel: "Lectures",
    media_type: "STREAM",
    status: "COMPLETE",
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
  blocks: [],
})

afterEach(() => {
  cleanup()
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
