---
paths:
  - "frontend/**/*"
---

# Frontend (`frontend/app/`)

## Toolchain — upgraded July 2026; the non-obvious parts
- **Turbopack is the builder** for both `next dev` and `next build`. `--turbopack` is the default in 16, not a flag.
- **Lint is flat config only**: `eslint.config.mjs` + `"lint": "eslint ."`. `next lint` was removed in Next 16 and `.eslintrc.json` is gone — don't reintroduce either.
- **`noUnusedLocals` + `noUnusedParameters` are on**, and `next build` type-checks, so an unused import is a *build failure*, not editor noise.
- **`tsconfig.json` pins `"target": "ES2022"` with an explicit `"useDefineForClassFields": false`.** The second flag looks redundant and is not: Next passes `Boolean(compilerOptions.useDefineForClassFields)` straight to SWC and never derives it from `target`, so a bare `ES2022` would leave tsc assuming define-semantics the emitter doesn't produce. Leave it.
- **Node 24** is the pinned build version in both `frontend/Dockerfile` and `Dockerfile.prod`'s frontend-builder.
- **TypeScript is capped at 6.x, and that is a ceiling rather than a stale pin.** 6.0 is the last release with a JavaScript compiler API; 7.0 is the Go port, and its package exports only `{ version, versionMajorMinor }` — `lib/typescript.js` is gone. `typescript-eslint` (transitively, via `eslint-config-next`) reads `versionMajorMinor` at module load and throws on major ≥ 7, so `npm run lint` cannot start. `tsc --noEmit`, Vitest and `next build` all pass on 7.0 — lint alone is the blocker, which is why the failure looks narrower than it is. `.github/dependabot.yml` therefore ignores typescript majors. The documented `@typescript/typescript6` shim does work, but it costs `experimental.useTypeScriptCli: false` in `next.config.js` (Next 16 defaults that to true and needs a real `typescript/bin/tsc`; the shim ships `bin/tsc6`), and the build then type-checks through the TS 6 API anyway — so it buys a faster `tsc` step and nothing else. Neither 7.0 nor the shim ships `lib/tsserver.js`, so both break an editor's "Use Workspace Version".
- **Next 16 enforces `allowedDevOrigins`** (advisory in 15): cross-origin requests to `/_next/*` and HMR are blocked unless the host is listed. Same-origin page loads send no `Origin` and are never blocked, so in practice this governs **hot reload**. `next.config.js` ships `["**.*"]`, the widest pattern Next's matcher accepts — every IPv4 literal and every dotted name. **A bare `"*"` or `"**"` matches nothing**: `matchWildcardDomain` (`next/dist/server/app-render/csrf-protection`) rejects a single-segment wildcard outright, so "simplifying" the pattern silently blocks everything. Nothing can match a single-label host (`http://nas:3000`) or an IPv6 literal — that is what `ALLOWED_DEV_ORIGINS` (comma-separated) remains for. `localhost` is always allowed by Next itself. Prod is a static export and unaffected.
- **Tailwind is v4 and CSS-first — there is no `tailwind.config.ts`.** The theme lives in an `@theme inline` block at the top of `app/globals.css`; `components.json` carries `"config": ""` to say so. Four things there are load-bearing and easy to undo by accident:
  - **`inline` is mandatory.** It makes each utility emit the *runtime* variable (`.bg-matrix` → `background-color: var(--matrix-green)`) instead of a copy resolved once at `:root`, which is the only reason the 92 `[data-theme]` blocks can still repaint the app. Note `inline` does **not** suppress the `:root` copy of a theme variable — it only changes what utilities reference.
  - **Theme keys must not share a name with a runtime var.** Identical names emit `--x: var(--x)` at `:root`. The theme blocks' shadow vars are called `--glow*` purely so the `--shadow-glow*` keys have something distinct to point at. No `--font-sans`/`--font-mono` keys exist for the same reason — v4 defines both by default and the unlayered theme blocks already override them.
  - **The radius scale is deliberately non-monotonic** (`--radius-xs` > `--radius-sm`). v4 shifted every rounding class one step down (`rounded` → `rounded-sm`), so the values shift one step up to cancel it out and keep the v3 pixels. Don't "fix" it without re-checking 58 call sites across all 92 themes.
  - **v4 emits real `@layer` at-rules; v3 did not.** Unlayered CSS now outranks every Tailwind utility regardless of specificity. The theme blocks, the `.rdp-*`/`.slider-matrix` overrides and the mobile-zoom rule at the bottom of `globals.css` all depend on staying unlayered — moving any of them into a `@layer` silently breaks it. This is also why that mobile rule no longer needs `!important`.
- **`@source` paths in `globals.css` are relative to that file**, i.e. to `frontend/app/` — so it is `../components`, not `../../components`. Combined with `source(none)` they replace v4's automatic detection, which would otherwise walk up to the repo root and scan `backend/`. Get one wrong and those files' classes are silently dropped from the build.
- **React Compiler rules — 10 are deliberately held at `warn`, and that list is a regression net, not a backlog.** `eslint-config-next@16` pulls in `eslint-plugin-react-hooks@7`, which turns the whole React Compiler rule set on as errors; that was 78 findings on arrival, so `reactCompilerRules` in `eslint.config.mjs` downgraded them to be worked off rule by rule. Every rule that ever had a finding — `purity`, `immutability`, `refs`, `set-state-in-effect`, `set-state-in-render` — is now clear and back at `error`. The 10 still listed have **zero** findings in the current tree and stay at `warn` only so a future violation surfaces as a warning to triage rather than an immediate hard build break. **This is intentional, not a broken config** — anything absent from that array keeps the default `error`, so removing a rule from it is how a rule gets promoted. Lint must stay at **0 errors**.

## Components with constraints worth knowing (the rest are named for what they do)
- `AuthGuard.tsx` gates on `must_change_password` → `ForcePasswordChange.tsx`, mirroring the server-side gate. `LoginPage` swaps its card body between sign-in and the two recovery panels in `auth/`
- `auth/ChangePasswordDialog.tsx` is opened from the `KeyIcon` in `NavigationBar`, **not** Settings — that tab is `adminOnly` and every `/settings` endpoint requires `get_admin_user_id`, so a non-admin would never reach it. Shares `auth/changePassword.ts` with `ForcePasswordChange`
- `auth/AccessTokensDialog.tsx` (personal access tokens, MCP and browser extension) lives in the account menu for the same reason, for every user, whether or not MCP is on. `/auth/me`'s `mcp_enabled` gates only the dialog's **AI agent (MCP)** choice, because the server 404s MCP-token creation while MCP is off; without it the dialog makes extension tokens only. The created view branches on the new token's `scope`: MCP gets the `claude mcp add` / `mcp.json` snippets, an extension token gets its server URL (`lib/extensionConnection.ts`). The plaintext token is cleared on close so reopening can never show it again
- **Deep links `/?media=<id>&t=<s>`** (what MCP results hand to agents) are parsed once in `page.tsx`'s `useState` initializer, stripped from the address bar on mount, and played by `useDeepLinkPlayback` inside `DownloadsCard`, because the inline `VideoPlayer` only exists there. A transcript-only or stream-only item has no file, so its link opens the embed page instead (`onEmbed`). A query on `/` rather than a path because the static export has no router; it survives sign-in because `AuthGuard` never navigates. An aborted run (StrictMode's double mount) must not mark the link handled, or the second mount has nothing to play
- `media/MediaClipEditor.tsx` is the single surface behind every scissors action (`media/actions.tsx`), dispatching on `media_type`. Note `MediaListView`'s `onClip` is optional and the scissors button renders regardless, so a new list surface that forgets to pass it gets a **silently dead button**
- **An item with no file is clipped on its own page**: `EmbedMediaPage` owns the `useClipEditor` and renders `media/EmbedClipControls.tsx` under the YouTube embed (YouTube only, hidden offline), and the server cuts the section from YouTube. The row's scissors opens that page ready to clip (`TranscriptTarget.clip`, entered once the item loads by a guarded state update during render, since `set-state-in-effect` is an error), and is `unavailable` on a row whose `youtube_id` is null. The editor lives in the page because the page owns the embed it seeks. With no media element, `useClipEditor`'s loop follows the reported `currentTime` and seeks through `onSeek`. Its slider zooms like the video editor's, but with `useZoom`'s `anchorOnSelection`: with no waveform the slider is the only view, so zooming about the media's centre would leave the selection out of sight with both handles pinned to an edge. The save dialog's Audio / Video choice exists only there: a clip of a file is always the file's type, and the server 400s a mismatch
- **Stats' listening sections load through `stats/usePlayHistoryStats.ts`, outside `useStats`' `Promise.all`**, and never send `adminParam`: history is the caller's own, and a failure there must not blank the library stats. The History heatmap is the exception: `stats/HistorySection.tsx` fetches its own calendar, since its window (the ‹ › paging) and the search box both change it. The window comes from `heatmapRange`, so the request and the drawn grid can't disagree. `stats/CalendarHeatmap.tsx` keys days with `localDateKey`, never `toISOString`, which names the UTC day and so shifts cells by one for part of every day anywhere off UTC. Plays started from Stats go through the deep-link path (`page.tsx`'s `playFromStats`), which already picks audio, video or embed.
- **A table's actions are one column each** (`actionColumns`, `data/ActionList.tsx`), headed by the action's icon, so the table itself keeps every button under its header icon. An action a row can't use is marked `unavailable`: the table draws its icon grayed with `unavailableTitle`, while cards and the ⋯ menu (`ActionList`), which have no header, leave it out. So a `render` must not `return null` for a per-row reason — mark it `unavailable` instead. An action that can't work on this install at all leaves the list, so no column heads empty cells: offline save where `useOfflineSupported()` is false, which is why `buildMediaActions` takes `offlineSupported` as a *required* argument
- `TagMixView.tsx` plays through `MediaPlayerContext` under the sentinel `TAG_MIX_PLAYLIST_ID`, and renders through the same `MediaListView`/`media/columns.tsx` as the library, so mix rows get the library's actions for free
- **`ColumnsPopover` stores overrides, not a column list** (`useColumnVisibility`, one `mediaColumns` key for every media table). A key's absence leaves the column's `breakpoint` in charge, `true` shows it at every table width, `false` drops it. A box set back to what the current width shows deletes its key, so the default layout stays responsive. Overrides reach only `DataTable`'s desktop table; the mobile cards ignore them. A column joins the picker by setting `hideable` in `media/columns.tsx`, and needs a plain-string `label` to appear there

## The media page and transcripts

**One page plays everything, with its transcript beside it; there is deliberately no transcript
modal.** `media/MediaPage.tsx` is the frame: the way back, `TranscriptButton`, and `TranscriptPanel`
(beside the player on `lg`, below it on phones). Each host owns its playback, renders its player and
info as children, and calls `useMediaTranscript(mediaId)` itself. The hosts:
- `DownloadsCard`'s video page
- `InlinePlaylistVideoPlayer`, the library queue and playlists
- `EmbedMediaPage`, for no-file items, through YouTube
- `AudioMediaPage`, which follows the bottom bar

A new playback surface should be one more host, not a second copy of the panel.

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
- **`useMediaTranscript` polls only while a job runs.** It opens the panel itself when a job it was
  watching delivers. The panel's open state is one remembered preference (`showTranscript`, read
  through `useTranscriptOpen`). Entry points that came *for* a transcript switch it on via
  `showTranscriptPanel()`: the Transcripts view, transcript search hits, and the bottom bar's
  transcript button.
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
- **`TRANSCRIPTS_SCOPE` is not a status.** `scopeParams` (`lib/mediaScope.ts`) turns it into
  `has_transcript=true` for the list, groups and stats. Its rows mix three origins, so its actions
  (`transcriptsViewActions`) decide per row rather than per scope. The type chip and the stars go
  through `mediaTypeLabel` / `isRatable` there too, so the table and the grid can't disagree.
  Its grid keeps its own view-mode key (`"transcripts"`), falling back to the Library's.
- **The library's scopes are All (the default), Downloads, Stream only, Transcripts, Skipped and
  Deleted** (`ScopeSelector`). `scopeParams` is the only place a scope becomes query params: Downloads
  is the `COMPLETE` status over the server's default types, All adds `all_types=true`, and Stream only
  names `media_type=STREAM`. The three share the library's controls through `isCompleteScope`, never a
  `status === "COMPLETE"` check. All mixes in rows with no file, so:
  - a click on one opens the embed page (`openNoFilePage` in `DownloadsCard`) rather than playing it,
    with the transcript panel showing only for a transcript-only item;
  - its row actions mark what needs a file (playlist, offline save; clip without YouTube)
    `unavailable` per row, and add the upgrade action, unavailable on a row that has a file. Every row
    gets `TranscriptStatus`: a transcript-only item reads as complete, with its X keeping it for
    streaming, and Generate (unavailable to anyone but the owner or an admin) indexes a stream-only
    item in place;
  - Play All and Shuffle already skip it: the queue pool keeps only rows with a file, and a no-file
    track would make neither player visible.
- **Upgrades are plain `POST /ytdl/` requests** (`lib/mediaUpgrade.ts`, `useMediaUpgrade`). For the
  owner the server changes the item in place (see `media-types.md`), and says so with
  `in_place_media_details_id`; anyone else gets a row of their own.
  - **Downloads** come from the upgrade menu on a stream-only or transcript-only item's row and its
    embed page. Both render one form (`UpgradeForm`): `MediaModeSelector` limited to Video and
    Audio, the download form's quality list, and a submit button; nothing is sent before it. It
    never asks for a transcript: the row's book icon makes one afterwards, and a transcript-only
    item keeps its own.
  - **While the download runs the item is still what it was**, so its progress is the row's
    `upgrade_task`, not its status. The ⬆ cell (`UpgradeStatus`) shows it the way `TranscriptStatus`
    shows a transcript job, with cancel and, after a failure, retry for the owner or an admin; the
    embed page's controls show it in place of the form, and `useMediaTranscript` polls until it lands.
    A request the server took for the owner's own item is shown queued at once (`markUpgradeQueued`).
  - **A stream-only item's transcript** comes from its Generate transcript controls, the row's book
    icon and the media page's button, through `POST …/transcripts/{id}/create`, not from that menu.
  - The server's 409s already explain a refusal, so the hook shows them as they are.
- **Delete offers what to keep** (`lib/deleteChoices.ts`, `DeleteKeepChoice`), least destructive
  first, to the owner or an admin only: the transcript (when the item has one) or the item for
  streaming, which downgrade it in place for everyone who has it, or a plain delete. A stream-only
  item, or anyone else's, gets a plain confirm; theirs only lets go of their access. The bulk bar
  offers the same for its selection.
- **An action that opens its own popover marks its trigger *and* content
  `data-action-menu-keep-open`, and closes the menu with `useCloseActionMenu`.** On touch devices the
  row's actions sit inside `ActionMenu`, which closes on any tap inside it, and React events reach it
  from the portalled popover too. Unmarked, that close unmounts the nested popover as it opens (on a
  phone it flashes and vanishes) or on any tap at its controls.
- **The download and subscription forms choose one mode** (`MediaModeSelector`, `downloadOptions.tsx`):
  Video, Audio, Transcript only or Stream only. `formMediaFields` turns it into `media_type` and a
  matching `audio_only`, which a download still reads.
- **The bulk bar decides per row too** (`MediaBulkActions`, splitting on `transcriptOrigin`). Its
  keep choice is built from the selected items the user owns.
  - A deleted row gets no tags or shares. The server would tag one anyway, because its owner still
    passes `user_can_access_media`.
  - A deleted row's delete goes to `DELETE …/{id}/transcripts`, as its own button's does, rather than
    `bulk-delete`. On an already-deleted row, `bulk-delete` tries an ownership transfer first.
  - Selection is keyed on `grouping.leafKey` as well as the page, since this table, unlike the
    Library's, sits inside group folders.
- **The Resume button is shared.** The Transcripts view uses the Library's stored preference, but not
  the Library's pause-while-a-queue-plays, since these pages don't use the queue.

### The YouTube embed (`transcript/YouTubeEmbed.tsx`)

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

## Hooks

`useFetchEffect` is the project's data-fetching effect, registered in `eslint.config.mjs`
`additionalHooks` so exhaustive-deps checks it. **There are two hook directories**:
`hooks/useTaskProgress.ts` (SSE, auto-reconnect with backoff) lives in `app/hooks/`, everything else
in `app/_hooks/`.

**`useFetchEffect`'s `pollMs` runs are quiet: they never raise `isLoading`.** A poll tick refreshes
data already on screen, so announcing it blanks a populated list every interval — and on a slow
connection every fetch outlives `useDelayedFlag`'s 500ms grace, so the spinner is up more than it is
down. Mount, a `deps` change and `refetch()` all stay loud, because `refetch` is only ever called
from a user action (the Refresh button, or the reload after a delete/tag/retry). That is why no list
surface needs its own `rows.length === 0` guard around the spinner — `isLoading` already means "the
user asked for this".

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

`useAudioAnalyser.ts` - Feeds the visualizer's `AnalyserNode` by routing the real `<audio>` element through `ctx.createMediaElementSource(el)` (per-element WeakMap-cached graph, since that call may run only ONCE per element; a parallel strong `liveGraphs` list closes contexts whose element has left the DOM, bounding live AudioContexts over a long session). **Desktop-only by design, and that gate IS the iOS protection:** `createMediaElementSource` reroutes the element's native output into the AudioContext, and on iOS the browser suspends that context on screen-lock → **silences lock-screen/background audio**, with no way to un-route the element. So `getOrCreateGraph` calls `isDesktop()` (`lib/device.ts`; UA-based iOS/iPadOS detection + `(pointer: coarse)`) and returns null on any iOS or touch device — no AudioContext is ever created there, the `<audio>` tag stays plain and untouched, and the visualizer simply stays inert. Tapping the element via `captureStream()` → `createMediaStreamSource` looks like a way to avoid the reroute and keep the graph everywhere; it is not, because WebKit doesn't implement `captureStream` — that route is desktop-only too, minus the explicit gate. **CORS:** the real `<audio>` still needs `crossOrigin="use-credentials"` (`MediaPlayer.tsx`) or a tainted cross-origin element yields zeroed frequency data. `ensureStarted()` (called from the visualizer toggle click) creates/resumes the graph inside a user gesture — outside one the context stays suspended and the audio routes into a silent graph; a `visibilitychange` + `pointerdown`/`touchend` effect resumes it after the browser auto-suspends on tab background. `enabled`/`isPlaying` are mirrored into refs from a **commit-phase effect**, not during render, so the rAF-driven `getBars`/`isActive` read fresh values without re-creating the memoized handle.

## Testing

Frontend tests run via **Vitest** — `task frontend:test`, or `npm test` from `frontend/`. Tests
are **co-located** next to their source as `*.test.ts` / `*.test.tsx`.

- **`environment: "node"` is the default** (`vitest.config.ts`); a file that touches the DOM opts
  in per-file with a `// @vitest-environment jsdom` docblock as its first line.
  `environmentMatchGlobs` was removed in Vitest 4, and the current file count doesn't justify a
  `projects` config.
- **Globals are off** — every test imports `describe`/`it`/`expect`/`vi`/etc. explicitly from
  `"vitest"`. That is what keeps `tsconfig.json` untouched (no `"types": ["vitest/globals"]`
  needed). Test files still sit under `tsconfig.json`'s `**/*.ts(x)` include glob like every other
  file, so they're checked by the same `next build` type-check as app code — a type error in a
  test fails the build exactly like one anywhere else.
- **RTL's automatic `cleanup()` never registers with globals off** — its `afterEach` guard probes
  for a *global* `afterEach`, which doesn't exist here. Every jsdom test file must call
  `cleanup()` from its own explicit `afterEach`, or DOM/mounted state leaks into the next test in
  that file.
- **Never assert exact output of locale-dependent formatting** (anything through
  `toLocaleString`) — CI's ICU/locale/TZ differs from a dev machine's. Assert shape with a regex
  instead, e.g. `/^in 4m \(.+\)$/`.
- **The anonymous `node_modules` volume trap:** `docker-compose.dev.yml` mounts `./frontend:/app`
  plus an anonymous `/app/node_modules` volume that masks the host directory, so after editing
  `package.json` the container keeps the old `node_modules` (`vitest: not found`) until `task
  frontend:install` runs `npm install` into the volume — the lockfile writes back through the
  bind mount, `node_modules` doesn't.

## Offline mode and the service worker

Offline playback is a service worker (`sw/sw.ts`) plus an IndexedDB store
(`app/lib/offlineDb.ts`). The parts that are load-bearing:

- **`sw/` is excluded from the root `tsconfig.json` and type-checked by its own
  `sw/tsconfig.json`** (`npm run typecheck:sw`, chained off `build`). That config uses
  `lib: ["ES2022", "WebWorker"]` — WebWorker *replaces* DOM rather than joining it, since the two
  redeclare the same globals and including both is a wall of duplicate-identifier errors. The
  consequence is a real constraint: **everything `sw.ts` imports must be free of
  `window`/`document`/`localStorage`.** `offlineRange.ts`, `offlineDb.ts` and `offlineRoutes.ts` are
  written that way, and the tsconfig's `include` is an explicit list rather than a glob so a new
  page-side module can't be dragged in by accident. Adding a `document` reference to any of the three
  fails `typecheck:sw` with a clear error — the guard is not decorative.
- **Offline support is gated three ways** (`app/_hooks/useOfflineSupported.ts`): a production build,
  service-worker support, and a secure context. Every offline control consults it and renders nothing
  when it is false, so the affordance is never offered where it would fail later. The production
  clause is the non-obvious one — without it the controls appear on `http://localhost:3000`, which
  *is* a secure context, while `ServiceWorkerRegistrar` has deliberately skipped registering there.
  Downloads would fill IndexedDB and never play back. The secure-context clause is why
  `docs/OFFLINE.md` carries a TLS section: off localhost, offline mode needs HTTPS.
- **`out/sw.js` is generated by `scripts/build-sw.mjs`, wired as npm's `postbuild`.** It esbuild-bundles
  the worker and injects the precache list plus a build hash. Emitting into `out/` rather than
  `public/` is what keeps a generated file out of the source tree *and* keeps the worker away from
  `next dev`, where it would cache the dev server's output and break HMR. Because it hangs off
  `postbuild`, `Dockerfile.prod`'s `RUN npm run build` picks it up with no Dockerfile change.
- **`cache.addAll()` is atomic: one unfetchable entry rejects the whole install and the worker never
  activates**, silently. If offline support stops working after a build change, check that every
  injected precache URL is actually served before looking anywhere else.
- **Media cannot go through the Cache API.** `cache.put()` rejects a non-200, and
  `media.py`'s `_build_stream_response` answers every ranged request with 206 — which is every
  request a `<video>` makes. Hence chunked blobs in IndexedDB, assembled and re-served as synthesized
  206s. **Safari probes a media source with `bytes=0-1` and abandons the element if the reply is
  malformed**, which presents as "it downloaded but won't play" rather than as a range error, so
  `offlineRange.ts` is worth reading before touching that shape.
- **`contentType` is captured from the origin's own response**, not guessed from the file extension,
  so the worker replays exactly what the server would have sent — including its deliberate
  `video/mp4` for every video container.
- **The worker's whole routing decision is `classifyRequest` in `offlineRoutes.ts`**, kept pure so the
  rules about what *not* to claim are testable: the SSE stream must never be intercepted
  (`useTaskProgress` would wait forever), and no navigation fallback may apply under `/api/`.
- **`useMediaElement` needs no offline branch.** It points `src` at `/api/media/{id}` and the worker
  answers from storage, so video, audio, seeking and Media Session lock-screen controls all work
  offline unchanged. (The clip *editor* would play too, but clipping is a server job, so its entry
  points are hidden offline — next bullet.)
- **Offline mode is playback-only, and the UI enforces it by hiding, not disabling.** Nothing that
  writes to the server or reads live server state is rendered while the mode is on: no download
  form, clip/tag/share/delete/transcript actions, ratings clicks, bulk bar, scope selector,
  semantic search, group-by, playlist create/reorder/remove/delete/share/sync, Sign out, Change
  Password, admin view. A new server-touching control must join one of the gates: `buildMediaActions`
  takes `offlineMode` and returns only the offline button (that single choke point covers the
  library, playlist detail and tag mix via `MediaListView`, which also drops `onRate` so
  `StarRating` renders read-only); `page.tsx` shows `OfflineUnavailable` for Subscriptions, Clips,
  Tasks, Stats and Settings and pins the library scope to `COMPLETE`; `DownloadsCard`,
  `PlaylistsCard`, `PlaylistDetailView`, `NavigationBar` and `MobileNavMenu` each read `useOffline()`
  and skip their own controls. Reads that can be answered locally are swapped rather than hidden
  (`fetchOfflineStats`, `offlineTags`, the playlist helpers below); reads that can't are simply
  not issued (`MediaPlayerContext`'s per-track detail GET, the storage poll).
- **Playlists work offline from a membership snapshot, not from the items store.** A downloaded
  record carries no playlist ids and `OfflineItem.source` names at most one collection (overwritten
  to `manual` on a hand download), so `offlinePlaylists.ts` keeps its own `playlists` store: every
  playlist's ordered `media_ids`, fetched in one call from `GET /playlists?include_media_ids=true`
  by `snapshotPlaylists()`. `OfflineProvider` refreshes it on **both** edges of the switch — online
  launches keep it fresh, and switching offline is usually done while still connected, so it is the
  last-chance refresh. Which playlists to *show* is decided at read time (≥ 1 downloaded member),
  with counts and durations describing what is on the device. Adding the store was a `DB_VERSION`
  bump: every store in `openOfflineDb` is created under an `if (!contains)` guard, so bumping the
  version is the whole migration. Offline playback of a playlist goes through `playMediaQueue` with
  the stored tracks — a real playlist id is fine there, and `setQueueResume` skips its refetch
  offline as it already does for virtual ids.
- **Offline capability is read per-component, not passed down.** `OfflineDownloadButton` and
  `CollectionOfflineButton` call their own hooks rather than taking handlers through
  `buildMediaActions`, deliberately avoiding the `onClip` trap above — an optional prop whose button
  renders regardless and does nothing where a surface forgot to wire it.
- **The library swap is one line in `page.tsx`.** `fetchDownloadJobs` returns `fetchOfflineLibrary(…)`
  when offline mode is on. That is the only path by which the list is loaded, and its filter and sort
  semantics deliberately mirror `repositories/media_details.py` (`&&` binding tighter than `||`, tags
  as "any of", `NULLS LAST`) so a query that works online doesn't quietly return nothing offline.
- **Queued plays have their own store, `playSessions` (`DB_VERSION` 3), separate from the position
  outbox.** The outbox keeps one row per media id and the latest position overwrites the last, which
  would collapse two plays into one. `playSessions` keeps one row per session. Each entry carries its
  `userId`, and `PlayHistorySync` (inside `AuthGuard`) flushes only the signed-in user's entries, so a
  shared device never files one account's plays under another's cookie. An entry is deleted only if
  its `seq` is still the one sent, so a newer snapshot written mid-flush survives. 401, 403, 429,
  5xx and network failures keep entries; anything else drops them. `openOfflineDb` closes its
  connection on `versionchange`, or a tab still open on an old build would block the next upgrade.
- **Offline mode is a manual switch and never inferred from `navigator.onLine`** — a phone reports
  itself online on a captive portal. It is also what `AuthContext` consults to skip its 30×2s retry
  loop, which otherwise stalls an offline cold start on "Loading…" for a full minute.
- **Installed-app safe areas.** `layout.tsx` ships `viewportFit: "cover"` with
  `appleWebApp.statusBarStyle: "black-translucent"`, so in iOS standalone mode the page extends
  under the status bar *and* the home indicator, and nothing reserves either space. Every
  viewport-pinned surface pads itself with `env(safe-area-inset-*)`: `NavigationBar`'s
  `.status-bar-inset` strip (top — painted `#0a0a0a` on the light-theme list at the tail of
  `globals.css`, because iOS draws the clock white over whatever is beneath it), `StatsCard`'s
  sticky filter bar and `StatsPanel`'s `scroll-mt` (both hang off the nav's 3.5rem and must add
  the same inset), and the audio bar's inner element in `page.tsx` plus the `Toaster` (bottom).
  A new `fixed`/`sticky` element at either edge needs the same treatment. jsdom can't evaluate
  `env()`, so this is verified on a device, not in Vitest.
