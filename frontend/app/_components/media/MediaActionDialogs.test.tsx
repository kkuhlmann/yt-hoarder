// @vitest-environment jsdom
import { afterEach, describe, expect, it, vi } from "vitest"
import { cleanup, fireEvent, render, screen } from "@testing-library/react"

import type { MediaActions } from "@/app/_hooks/useMediaActions"
import type { Download } from "@/app/types/DownloadsOptions"

vi.mock("@/app/context/AuthContext", () => ({ useAuth: () => ({ user: { id: 1 } }) }))
vi.mock("@/app/_components/TagsDialog", () => ({ TagsDialog: () => null }))
vi.mock("@/app/_components/ShareDialog", () => ({ ShareDialog: () => null }))
vi.mock("@/app/_components/AddToPlaylistDialog", () => ({ AddToPlaylistDialog: () => null }))

const { MediaActionDialogs, useMediaDialogs } = await import("./MediaActionDialogs")

function Harness({ row, deleteMedia }: { row: Download; deleteMedia: () => void }) {
  const dialogs = useMediaDialogs()
  return (
    <>
      <button onClick={() => dialogs.open("delete", row)}>open</button>
      <MediaActionDialogs dialogs={dialogs} actions={{ deleteMedia } as unknown as MediaActions} />
    </>
  )
}

const row = (overrides: Partial<Download>): Download =>
  ({
    media_details_id: 5,
    title: "A Talk",
    channel: "Lectures",
    media_type: "VIDEO",
    url: "https://www.youtube.com/watch?v=abc",
    status: "COMPLETE",
    owner_id: 1,
    transcript_block_count: 4,
    ...overrides,
  }) as Download

const openDelete = (item: Download) => {
  const deleteMedia = vi.fn()
  render(<Harness row={item} deleteMedia={deleteMedia} />)
  fireEvent.click(screen.getByText("open"))
  return deleteMedia
}

const choices = () => screen.queryAllByRole("radio").map((radio) => radio.id)

afterEach(() => {
  cleanup()
})

describe("the delete dialog", () => {
  it("lets the owner keep the transcript of a transcribed video, and starts there", () => {
    const deleteMedia = openDelete(row({}))

    expect(choices()).toEqual(["delete-keep-TRANSCRIPT", "delete-keep-STREAM", "delete-keep-none"])
    fireEvent.click(screen.getByRole("button", { name: "Confirm" }))
    expect(deleteMedia).toHaveBeenCalledWith(5, "TRANSCRIPT")
  })

  it("deletes outright when that is the choice", () => {
    const deleteMedia = openDelete(row({}))

    fireEvent.click(screen.getByRole("radio", { name: /^Delete/ }))
    fireEvent.click(screen.getByRole("button", { name: "Delete" }))
    expect(deleteMedia).toHaveBeenCalledWith(5, null)
  })

  it("can only keep a transcript-only item for streaming", () => {
    openDelete(row({ media_type: "TRANSCRIPT" }))

    expect(choices()).toEqual(["delete-keep-STREAM", "delete-keep-none"])
  })

  it.each([
    ["a stream-only item, which has nothing less to be", { media_type: "STREAM" }],
    ["someone else's item, which only lets go of it", { owner_id: 2 }],
  ])("asks only to confirm deleting %s", (_what, overrides) => {
    const deleteMedia = openDelete(row(overrides))

    expect(choices()).toEqual([])
    fireEvent.click(screen.getByRole("button", { name: "Delete" }))
    expect(deleteMedia).toHaveBeenCalledWith(5, null)
  })
})
