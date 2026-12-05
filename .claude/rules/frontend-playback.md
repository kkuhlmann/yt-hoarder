---
paths:
  - "frontend/app/page.tsx"
  - "frontend/app/_components/media/AudioMediaPage.tsx"
  - "frontend/app/_components/media/EmbedMediaPage*.tsx"
  - "frontend/app/_components/media/EmbedClipControls.tsx"
  - "frontend/app/_components/transcript/YouTubeEmbed.tsx"
  - "frontend/app/_components/InlinePlaylistVideoPlayer.tsx"
  - "frontend/app/_components/DownloadsCard.tsx"
  - "frontend/app/_components/MediaPlayer.tsx"
  - "frontend/app/_components/AudioVisualizer.tsx"
  - "frontend/app/_components/PlaybackControls*.tsx"
  - "frontend/app/_components/ClipsCard.tsx"
  - "frontend/app/_hooks/useMediaElement*"
  - "frontend/app/_hooks/useAudioAnalyser.ts"
  - "frontend/app/_hooks/useDeepLinkPlayback*"
  - "frontend/app/_hooks/useClipEditor*"
  - "frontend/app/_hooks/useZoom*"
  - "frontend/app/_hooks/useMediaSession.ts"
  - "frontend/app/context/MediaPlayerContext.tsx"
  - "frontend/app/lib/playHistory*.ts"
  - "frontend/app/lib/deepLink*.ts"
  - "frontend/app/lib/device.ts"
---

# Players and playback

The players, the hooks that drive their media elements, and what records a play. The page around them is `frontend-transcripts.md`.

## Pages and deep links

- **Deep links `/?media=<id>&t=<s>`** (what MCP results hand to agents) are parsed once in `page.tsx`'s `useState` initializer, stripped from the address bar on mount, and played by `useDeepLinkPlayback` inside `DownloadsCard`, because the inline `VideoPlayer` only exists there. A transcript-only or stream-only item has no file, so its link opens the embed page instead (`onEmbed`). A query on `/` rather than a path because the static export has no router; it survives sign-in because `AuthGuard` never navigates. An aborted run (StrictMode's double mount) must not mark the link handled, or the second mount has nothing to play
- **An item with no file is clipped on its own page**: `EmbedMediaPage` owns the `useClipEditor` and renders `media/EmbedClipControls.tsx` under the YouTube embed (YouTube only, hidden offline), and the server cuts the section from YouTube. The row's scissors opens that page ready to clip (`TranscriptTarget.clip`, entered once the item loads by a guarded state update during render, since `set-state-in-effect` is an error), and is `unavailable` on a row whose `youtube_id` is null. The editor lives in the page because the page owns the embed it seeks. With no media element, `useClipEditor`'s loop follows the reported `currentTime` and seeks through `onSeek`. Its slider zooms like the video editor's, but with `useZoom`'s `anchorOnSelection`: with no waveform the slider is the only view, so zooming about the media's centre would leave the selection out of sight with both handles pinned to an edge. The save dialog's Audio / Video choice exists only there: a clip of a file is always the file's type, and the server 400s a mismatch
- **The audio page follows the bar, which lives outside every view.** So `page.tsx` holds both the
  bar's `<audio>` and `audioPageOpen`. `AudioPlayer` publishes the element through `onElement`, and
  `useMediaElementTime` reads its position with `useSyncExternalStore`, so only the page re-renders at
  playback rate. Don't move the time into `MediaPlayerContext` state: every consumer would re-render
  several times a second. Its snapshot is the time sampled at the last event, never a live
  `element.currentTime`: WebKit (every iOS browser) extrapolates that from the clock while playing,
  so two reads in one render disagree and React loops until "Maximum update depth exceeded".
  Desktop Chrome and Firefox hold it steady within a task, which is why only iPhones showed it.
- **Seek through `seekMediaElement`.** React Compiler's `immutability` rule is an error and rejects
  assigning `currentTime` on an element a component received as a prop. The helper keeps the
  assignment out of the component.

## `useMediaElement`

**`useMediaElement` starts the next queue track itself, inside the `ended` event.** On a locked
iPhone, WebKit suspends the page soon after its audio stops. If the next track waits for the render
`playNext()` triggers, then for `canplay`, then for `play()`, it starts only when the phone is
unlocked. So the host passes `autoAdvance` (from `MediaPlayerContext`, which derives it the same
way `playNext` does), and `handleEnded` sets `src` and the start position and calls `play()` on the
same element before returning. That `play()` is allowed because a gesture already started this
element. A brand-new element would be refused, which is why an audio↔video change in a mixed queue
still waits for the foreground. Two things keep the render that follows from undoing it:
- **`src` is not a JSX prop on either player.** A layout effect assigns it only when
  `getAttribute("src")` differs. Setting `src` reloads the element even when the value is
  unchanged, and that pauses it and rejects the pending `play()`.
- **`adoptedRef` remembers the track `ended` started** until a render names another. While it is
  set, the start-time effect doesn't seek it back, and `timeupdate` is ignored until the render
  catches up. Otherwise the new track's position would be saved under the finished track's id.

## Play history

**Play history is recorded by `lib/playHistory.ts`, fed from `useMediaElement` and `YouTubeEmbed`.**
Each player gets a `PlayDriver`, and the recorder turns its samples into sessions that the server
upserts by UUID (see `.claude/rules/backend-domains.md`). Six rules hold it together:
- **Recording is opt-in, through the `history` prop.** `MediaClipEditor` and `ClipsCard`'s source
  viewer play with `isClip={false}`, so an opt-out would log clip editing as watching. Clip playback
  never records, because its id is a clip's, not a media item's.
- **The effect is keyed on the element alone**, so a render never splits a session. Ticks are credited
  to `adoptedRef.current?.id ?? idRef.current`, for the same reason the position save checks
  `adoptedRef`: a locked iPhone can play a whole auto-advanced track before the render naming it.
- **It never touches the element.** Anything that pauses or seeks it would stop lock-screen audio.
- **Time counts only when the position moves with the clock** (×rate, with slack). A seek counts for
  nothing, while time the page spent suspended on iOS, where position and clock moved together, is
  credited.
- **Open sessions sit in a module registry keyed by media id** and resume for 30 minutes after their
  last tick. StrictMode's double effects, the audio bar ↔ media page switch and `EmbedMediaPage`'s
  keyed remount would otherwise each start a new session.
- **Page hide sends a `keepalive` fetch *and* queues a copy in IndexedDB.** The copy covers a beacon
  that never lands, and replaying a duplicate is harmless.

## `useAudioAnalyser`

`useAudioAnalyser.ts` - Feeds the visualizer's `AnalyserNode` by routing the real `<audio>` element through `ctx.createMediaElementSource(el)` (per-element WeakMap-cached graph, since that call may run only ONCE per element; a parallel strong `liveGraphs` list closes contexts whose element has left the DOM, bounding live AudioContexts over a long session). **Desktop-only by design, and that gate IS the iOS protection:** `createMediaElementSource` reroutes the element's native output into the AudioContext, and on iOS the browser suspends that context on screen-lock → **silences lock-screen/background audio**, with no way to un-route the element. So `getOrCreateGraph` calls `isDesktop()` (`lib/device.ts`; UA-based iOS/iPadOS detection + `(pointer: coarse)`) and returns null on any iOS or touch device — no AudioContext is ever created there, the `<audio>` tag stays plain and untouched, and the visualizer simply stays inert. Tapping the element via `captureStream()` → `createMediaStreamSource` looks like a way to avoid the reroute and keep the graph everywhere; it is not, because WebKit doesn't implement `captureStream` — that route is desktop-only too, minus the explicit gate. **CORS:** the real `<audio>` still needs `crossOrigin="use-credentials"` (`MediaPlayer.tsx`) or a tainted cross-origin element yields zeroed frequency data. `ensureStarted()` (called from the visualizer toggle click) creates/resumes the graph inside a user gesture — outside one the context stays suspended and the audio routes into a silent graph; a `visibilitychange` + `pointerdown`/`touchend` effect resumes it after the browser auto-suspends on tab background. `enabled`/`isPlaying` are mirrored into refs from a **commit-phase effect**, not during render, so the rAF-driven `getBars`/`isActive` read fresh values without re-creating the memoized handle.

## The YouTube embed (`transcript/YouTubeEmbed.tsx`)

- **The privacy-enhanced domain (`youtube-nocookie.com`), driven over `postMessage`.** Loading the
  IFrame API script instead would make it the app's only third-party script.
- **The player reports its position only after a `listening` message**, sent on the iframe's
  `onLoad`. Position is saved (`savePlaybackPosition`) only while `playerState` is playing, so merely
  opening a page records no watch.
- **`playsinline=1` and `referrerPolicy="strict-origin-when-cross-origin"` are load-bearing on an
  iPhone.** Without them the home-screen app shows an empty player: inline playback keeps iOS from
  handing the video to its native fullscreen player, and YouTube refuses an embed request that
  carries no `Referer` (Error 153). Which of the two fixed the reported case was never isolated, so
  keep both.
