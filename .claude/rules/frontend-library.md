---
paths:
  - "frontend/app/_components/data/**/*"
  - "frontend/app/_components/media/actions*.tsx"
  - "frontend/app/_components/media/columns*"
  - "frontend/app/_components/media/MediaListView.tsx"
  - "frontend/app/_components/media/MediaCard*.tsx"
  - "frontend/app/_components/media/MediaBulkActions*.tsx"
  - "frontend/app/_components/media/MediaActionDialogs*.tsx"
  - "frontend/app/_components/media/UpgradeMedia*.tsx"
  - "frontend/app/_components/media/MediaClipEditor.tsx"
  - "frontend/app/_components/DownloadsCard.tsx"
  - "frontend/app/_components/ScopeSelector*.tsx"
  - "frontend/app/_components/ColumnsPopover*.tsx"
  - "frontend/app/_components/TagMixView.tsx"
  - "frontend/app/_components/*BulkActionsBar.tsx"
  - "frontend/app/_components/BulkBar.tsx"
  - "frontend/app/_components/downloadOptions*.tsx"
  - "frontend/app/_hooks/useMediaActions.ts"
  - "frontend/app/_hooks/useMediaUpgrade.ts"
  - "frontend/app/_hooks/useColumnVisibility*.ts"
  - "frontend/app/lib/mediaScope*.ts"
  - "frontend/app/lib/mediaUpgrade*.ts"
  - "frontend/app/lib/deleteChoices*.ts"
---

# Library and list surfaces

Tables, cards, scopes and the actions on a row. The media page itself is `frontend-transcripts.md`; the players are `frontend-playback.md`.

## Components

- `media/MediaClipEditor.tsx` is the single surface behind every scissors action (`media/actions.tsx`), dispatching on `media_type`. Note `MediaListView`'s `onClip` is optional and the scissors button renders regardless, so a new list surface that forgets to pass it gets a **silently dead button**
- **A table's actions are one column each** (`actionColumns`, `data/ActionList.tsx`), headed by the action's icon, so the table itself keeps every button under its header icon. An action a row can't use is marked `unavailable`: the table draws its icon grayed with `unavailableTitle`, while cards and the ⋯ menu (`ActionList`), which have no header, leave it out. So a `render` must not `return null` for a per-row reason — mark it `unavailable` instead. An action that can't work on this install at all leaves the list, so no column heads empty cells: offline save where `useOfflineSupported()` is false, which is why `buildMediaActions` takes `offlineSupported` as a *required* argument
- `TagMixView.tsx` plays through `MediaPlayerContext` under the sentinel `TAG_MIX_PLAYLIST_ID`, and renders through the same `MediaListView`/`media/columns.tsx` as the library, so mix rows get the library's actions for free
- **`ColumnsPopover` stores overrides, not a column list** (`useColumnVisibility`, one `mediaColumns` key for every media table). A key's absence leaves the column's `breakpoint` in charge, `true` shows it at every table width, `false` drops it. A box set back to what the current width shows deletes its key, so the default layout stays responsive. Overrides reach only `DataTable`'s desktop table; the mobile cards ignore them. A column joins the picker by setting `hideable` in `media/columns.tsx`, and needs a plain-string `label` to appear there

## Scopes, row actions and the bulk bar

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
  - **Downloads** come from the upgrade menu on a stream-only or transcript-only item's row and the
    Download button in its embed page's header. Both open one popover (`UpgradePopover`) around one
    form (`UpgradeForm`): `MediaModeSelector` limited to Video and Audio, the download form's
    quality list, and a submit button; nothing is sent before it. It never asks for a transcript:
    the row's book icon makes one afterwards, and a transcript-only item keeps its own.
  - **While the download runs the item is still what it was**, so its progress is the row's
    `upgrade_task`, not its status. The ⬆ cell (`UpgradeStatus`) shows it the way `TranscriptStatus`
    shows a transcript job, with cancel and, after a failure, retry for the owner or an admin; the
    embed page's header shows it in place of its Download button, and `useMediaTranscript` polls
    until it lands.
    A request the server took for the owner's own item is shown queued at once (`markUpgradeQueued`).
  - **A stream-only item's transcript** comes from its Generate transcript controls, the row's book
    icon and the media page's button, through `POST …/transcripts/{id}/create`, not from that menu.
  - The server's 409s already explain a refusal, so the hook shows them as they are.
- **Delete offers what to keep** (`lib/deleteChoices.ts`, `DeleteKeepChoice`), least destructive
  first, to the owner or an admin only: the transcript (when the item has one) or the item for
  streaming, which downgrade it in place for everyone who has it, or a plain delete. A stream-only
  item, or anyone else's, gets a plain confirm; theirs only lets go of their access. The bulk bar
  offers the same for its selection. An upload can't be kept for streaming, so it has at most the
  transcript choice, and uploads mixed with other items leave the choices to those.
- **A link needs a web address** (`lib/webUrl.ts`). An upload's `url` is made up, so whatever opens,
  links or downloads from a `url` asks `isWebUrl` first, not whether the item is an upload.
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
