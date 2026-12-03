---
paths:
  - "frontend/app/_components/transcript/**/*"
  - "frontend/app/_components/media/MediaPage.tsx"
  - "frontend/app/_components/media/AudioMediaPage.tsx"
  - "frontend/app/_components/media/EmbedMediaPage*.tsx"
  - "frontend/app/_components/InlinePlaylistVideoPlayer.tsx"
  - "frontend/app/_components/DownloadsCard.tsx"
  - "frontend/app/_hooks/useMediaTranscript.ts"
---

# The media page and transcripts

**One page plays everything, with its transcript beside it; there is deliberately no transcript
modal.** `media/MediaPage.tsx` is the frame: the way back, the host's own header `actions` (the embed
page's Download), `TranscriptButton`, and `TranscriptPanel` (beside the player on `lg`, below it on
phones). Each host owns its playback, renders its player and info as children, and calls
`useMediaTranscript(mediaId)` itself. The hosts:
- `DownloadsCard`'s video page
- `InlinePlaylistVideoPlayer`, the library queue and playlists
- `EmbedMediaPage`, for no-file items, through YouTube
- `AudioMediaPage`, which follows the bottom bar

A new playback surface should be one more host, not a second copy of the panel. **A host's player
fills its column**, so a video is as wide as a stream's embed: `VideoPlayer` takes
`className="max-w-none"` here, since its default 896px cap is for the clip surfaces.

- **`useMediaTranscript` polls only while a job runs.** It opens the panel itself when a job it was
  watching delivers. The panel's open state is one remembered preference (`showTranscript`, read
  through `useTranscriptOpen`), on every page, a transcript-only item's included, so hiding it gives
  the player the full width. Entry points that came *for* a transcript switch it on via
  `showTranscriptPanel()`: the Transcripts view, transcript search hits, a transcript-only row, a
  deep link to anything but a stream-only item, and the bottom bar's transcript button. A new way
  into a page with a transcript to show needs the same call, or it opens with the panel the user last
  hid.
- **`MediaPage` hides a closed panel with `<Activity>` rather than unmounting it.** In Chromium,
  closing the panel on a long transcript (~1,800 passages) spent ~40 ms in the browser's native
  `removeChild`, not in React, so no render optimisation could reach it. Rebuilding the rows on
  reopen cost 100 ms in a production build and nearly 400 ms under `next dev`. Hidden, the panel
  keeps its search and scroll position, and its effects stop, so Follow re-aligns when it shows
  again. In exchange, a page whose panel starts closed still builds the rows once, at idle priority,
  after the page opens.
- **`TranscriptButton`'s states mirror the server's rules** (`transcriptButtonState`). Generate shows
  only for the owner or an admin, since `POST …/transcripts/{id}/create` refuses anyone else, and
  only with something to transcribe: a file, or a stream-only item, which that endpoint indexes in
  place (it becomes transcript-only). Nothing shows offline.
- **`TranscriptPanel`'s search keeps passages containing every typed word**, and the list stops
  auto-scrolling while a search is active, so results don't move under the user.
- **`TranscriptPanel` holds the playing passage second from the top while Follow is on**, with the
  passage before it above. **Follow** is a toggle beside the search box. Any scroll of the list by the
  user turns it off, and it never comes back on by itself. Follow, a click on a passage, or a change
  to the search turns it back on. Only the user's own input (wheel, touch, keys, pointer) counts as
  scrolling, so the panel's own scrolls never turn it off. Five choices here are deliberate:
  - **The control and the playing passage live at the top of the list.** The list's bottom edge is
    often below the screen. On a phone the panel sits below the player at `60vh`. On desktop the sticky
    panel's `calc(100dvh-10rem)` assumes it starts near the top of the window, which it doesn't. A
    floating button at the bottom, and a follow that parked the passage at the nearest edge, both
    ended up out of sight.
  - **Any user scroll turns Follow off, not just one that hides the playing passage.** A lock that
    re-snapped at the next passage would yank away whatever the user was reading. A tap that never
    scrolled clears the input flag on `touchend` / `pointerup`. Left set, a later scroll event from
    layout, as rows grow out of their placeholders, would pass for the user's.
  - **It scrolls the list with `list.scrollTo`, never `scrollIntoView`.** `scrollIntoView` moves the
    page too, and on a phone, where the panel sits below the player, it pulls the video off screen.
  - **A passage more than a view away is an instant jump, not an eased scroll.** Easing across a
    long transcript runs through rows `content-visibility` hasn't laid out. They grow from the 5rem
    placeholder to their real height as it goes, so the target keeps moving, and in Chromium the
    scroll ends thousands of pixels from it. A jump has the same problem on a smaller scale: the rows
    it lands among grow and move the passage off its place. A `ResizeObserver` on the passage and its
    anchor re-aligns them. It fires in the frame they grow, after layout and before paint. Its first
    callback, at `observe()`, still sees placeholder geometry, which is why it stays connected until
    the next passage instead of disconnecting after one call. A `requestAnimationFrame` pass would work
    too, but it paints one frame of the wrong passages first.
  - **A passage click skips following until the host's time moves.** Hosts report the seek a tick
    later, and following the stale `active` meanwhile would jump away from the passage just clicked.
- **`TranscriptPanel` re-renders at playback rate, but its passages mustn't.** Hosts pass a new
  `currentTime` several times a second and a fresh `onSeek` each time, and a 10-hour transcript is
  ~1,800 passages. So rows are `memo`ised with props that hold still between ticks (`terms`, `shown`
  and the highlight `pattern` are `useMemo`d), and a click seeks through one handler on the `<ol>`
  rather than a callback per row. That leaves a tick redrawing only the two rows whose highlight moves.
  There is no React Compiler in the build, so nothing memoises for you. Rows also carry
  `content-visibility: auto`, so the browser skips laying out the ones out of view.
