---
paths:
  - "frontend/**/*"
---

# Frontend (`frontend/app/`)

Next 16 (Turbopack, flat ESLint config, Tailwind v4 CSS-first), statically exported in production.
This file holds what applies to every frontend file. The rest is split by area, and Claude Code loads
each part only when you open a matching path. Other agents: read the one for the area you touch.

| File | Covers |
|---|---|
| `frontend-toolchain.md` | Turbopack, flat ESLint, the TypeScript 6.x cap, `allowedDevOrigins`, Tailwind v4's `@theme inline` block, the radius scale and `@source` paths, the React Compiler rules held at `warn` |
| `frontend-testing.md` | Vitest: node vs jsdom, globals off, explicit `cleanup()`, locale-safe asserts, the `node_modules` volume trap |
| `frontend-library.md` | Tables and cards: one column per action, the column picker, scopes, upgrades, delete-and-keep, the bulk bar, the mode selector, clip editor wiring |
| `frontend-transcripts.md` | The one media page and its transcript panel: hosts, polling, `<Activity>`, Follow, row memoisation |
| `frontend-playback.md` | Players and their hooks: the audio page, deep links, clipping a no-file item, `useMediaElement` auto-advance, play history, `useAudioAnalyser`, the YouTube embed |
| `frontend-offline.md` | The service worker and IndexedDB store, the offline gates, offline playlists and queued plays |
| `frontend-auth.md` | The auth gate, the change-password and access-token dialogs |
| `frontend-stats.md` | The Stats listening sections and the History heatmap |

## Rules for every file

- **`noUnusedLocals` + `noUnusedParameters` are on**, and `next build` type-checks, so an unused import is a *build failure*, not editor noise.
- **Lint must stay at 0 errors.** The React Compiler rules `purity`, `immutability`, `refs`,
  `set-state-in-effect` and `set-state-in-render` are errors (the rest are held at `warn`, see
  `frontend-toolchain.md`). There is no React Compiler in the build, so nothing memoises for you.
- **Offline mode is playback-only, and the UI enforces it by hiding, not disabling.** A new control
  that writes to the server or reads live server state must join one of the offline gates
  (`buildMediaActions`'s `offlineMode`, `page.tsx`'s `OfflineUnavailable`, or a `useOffline()`
  check). See `frontend-offline.md`.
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
