---
paths:
  - "backend/app/tasks/**/*"
  - "backend/app/models.py"
  - "backend/app/services/in_place.py"
  - "backend/app/services/transcript.py"
  - "backend/app/repositories/media_details.py"
  - "backend/app/repositories/transcript_blocks.py"
  - "backend/app/routers/media_details.py"
  - "backend/app/routers/ytdl_router.py"
  - "backend/tests/**/test_in_place_*.py"
  - "backend/tests/**/test_stream_only_*.py"
  - "backend/tests/**/test_transcript*.py"
  - "backend/tests/**/test_transcription_*.py"
  - "frontend/app/lib/mediaUpgrade.ts"
  - "frontend/app/_hooks/useMediaUpgrade.ts"
---

# Media types, transcripts and changing an item's type

The *why* behind the four `MediaType`s and the transcription pipeline. The orchestrator-side
mechanics of each chain are in `orchestrator.md`, the query-side ones in `backend-domains.md`, the
frontend's in `frontend-library.md` and `frontend-transcripts.md`.

## Transcription Pipeline

`services/transcript.py` chunks audio through ffmpeg rather than loading it whole, and extracts at
**32 kbps / 16 kHz mono** — Whisper's expected input, so anything richer is wasted bytes.

**Captions are best-effort and must never fail a download.** A video with no `en` track just logs
and carries on, but a *listed* track whose fetch fails (a 429 or 403 from the caption endpoint)
makes yt-dlp's `_write_subtitles` raise `DownloadError` before any media moves. Left alone that
retried the whole download to FAILED and the transcript never reached Whisper, so
`_download_with_fallback` (`tasks/downloads.py`) re-runs once with `with_subtitles=False` and the
transcript job falls through to Whisper. Don't reach for `ignoreerrors=True` instead: it swallows
real media errors too, and a download that fetched nothing would return as a success.

**Generate transcript fetches captions before Whisper; a download-chained transcript doesn't.**
The button and a non-overwrite retry of its task put `fetch_captions` in the job payload, and
`run_transcript_job` writes the captions beside the media file, where `create_transcript_blocks`
already looks, before falling through to Whisper. It runs on the ml lane rather than queueing behind
the downloads lane. A chained job skips it because its download already asked for captions in the
same yt-dlp run, so a second fetch would only repeat an `extract_info` for videos that have none.
Startup recovery rebuilds payloads from the database, so a recovered job loses the flag and goes
straight to Whisper.

## Transcript-only media

A `MediaType.TRANSCRIPT` item is indexed for search but never kept as media: its row ends `COMPLETE`
with transcript blocks and no file. **It is a media type rather than a flag on purpose.** Every dedup
key — `uq_media_details_url_type`, `ix_task_records_active_unique`, the subscription filter's
`(url, media_type)` lookup — already includes `media_type`, so a transcript-only row can never make a
later real AUDIO/VIDEO download of the same URL look done, and two users indexing one channel share
one row through the ordinary cross-user grant. The Downloads view lists `LIBRARY_MEDIA_TYPES`; the
All view (`all_types=true`), transcript search and MCP span every type.

The chain is the ordinary DOWNLOAD → TRANSCRIPT pair. The download job only **stages** — YouTube
captions, else the smallest *English* audio stream for Whisper — under `{audio_path}/.transcript-only/{url_hash}.*`,
and never runs ML; the transcript job embeds on the ml lane like any other. Captions are found by that
URL-derived name, not a payload path, because startup recovery rebuilds the transcript job from the
database row alone. The row sits in `POSTPROCESSING` until the transcript lands, and **every way the
chain can end must delete the staging and give the row a terminal status**: the hooks cover jobs that
ran, and the cancel endpoints cover a transcript cancelled while still queued, which no hook ever
sees. Details in `.claude/rules/orchestrator.md`.

**A thumbnail lives as long as the item does, file or not.** A transcript-only item's (YouTube's
480px image, ~20 KB) is staged with its captions and kept only once the transcript lands, so a chain
that fails keeps none. An item with no file keeps its thumbnail in `{audio_path}/.thumbnails/`, named
for its type, and moves it when the type changes: a downgrade moves the sidecar there, an upgrade
replaces it with the new file's sidecar. The delete paths are in `.claude/rules/backend-domains.md`.

**A full download supersedes the transcript-only entry at query time, per viewer**:
`_build_media_conditions` hides a TRANSCRIPT row whenever the user can see a full row of the same URL
that has transcript blocks. Not by deleting access rows — the next subscription tick would re-grant
them, and an owner can't lose `owner_id` — which is also why the subscription filter drops such jobs
*without* the cross-user grant it makes for everything else. Details in
`.claude/rules/backend-domains.md`; the frontend's single media page (no modal) is in
`.claude/rules/frontend-transcripts.md`.

**The owner's download of the URL turns the item itself into audio or video**, keeping its transcript
(see *Changing an item's type in place*). **Anyone else's download adopts the transcript rather than
making another.** On success (or a file already on disk), `_adopt_transcript_only_blocks`
(`tasks/downloads.py`) copies the transcript-only row's blocks and embeddings onto the downloaded row,
which is what lets it supersede the entry, and marks any chained transcript job SKIPPED. A row that
already has blocks is left alone. The copy never raises: the media is already on disk, and the job's
catch-all would retry the whole download.

**Deleting a transcript-only item's transcript keeps it for streaming**: the X in its transcript cell
demotes the same row to `STREAM`.

## Stream-only media

A `MediaType.STREAM` item keeps a `MediaDetails` row (metadata and a kept thumbnail) and nothing
else: no file, no transcript, no sprites. It is watched on the embed page, like a transcript-only
item, and is a media type for the same dedup reason.

**It has no download job.** `create_download_and_transcript_chains_impl` hands it to
`_finish_stream_only` (`tasks/media.py`), which ends it inside the populate job, on the default lane:
a DOWNLOAD job would queue behind hours of media on the 1-wide downloads lane, and need a STREAM
branch in every hook. `sync_finish_stream_only` writes the record and the row COMPLETE in **one
transaction**: the RESOLVING placeholder (guarded on still being RESOLVING, so a cancel during
resolution wins) or, for a subscription job, a fresh COMPLETE record. A crash before the commit leaves
the placeholder RESOLVING for startup recovery to re-run populate. It still writes a `DownloadJob`
row, since subscription sharing finds a subscription's media through those. `run_download_job` and
the retry path refuse a STREAM record, in case one is ever dispatched.

**A fuller row supersedes it at query time, per viewer**, through the same builder as transcript-only
items (`_supersedes`): any **COMPLETE** AUDIO, VIDEO or TRANSCRIPT row of the URL the user can see.
Only COMPLETE, so an upgrade still downloading, or one that failed, leaves the item watchable.
`POST /ytdl/` 409s a STREAM request that would be hidden on arrival, and the subscription filter
drops such jobs without the grant, as for transcripts. Supersede now matters only for rows that are
not the item itself: someone else's fuller row of the URL, or pairs made before items changed type
in place. The frontend's upgrade actions (`lib/mediaUpgrade.ts`) are plain `POST /ytdl/` requests
of the same URL under the fuller type, and Generate transcript on a stream-only item is the ordinary
`POST /media-details/transcripts/{id}/create`; for the owner both change the item in place.

## Changing an item's type in place

**An item is one row, and its type changes in place**, so its id, and with it everything users hang
off it (tags, ratings, resume position, play history, clips, shares), survives every change.
`tests/test_in_place_identity.py` pins this end to end.

- **Up** (`STREAM` → `TRANSCRIPT`, and `STREAM` or `TRANSCRIPT` → `AUDIO` or `VIDEO`): any request
  of the owner (or an admin's Generate on the item) for a fuller type of a URL where they own a
  COMPLETE no-file row. That covers the row's own controls, the download form, the extension, a
  playlist video and the owner's own subscription ticks. `populate_media_details_impl` points the job
  at that row (`_take_in_place_row`); anyone else's request still gets a row of their own.
- **The chain is recognised by its mismatch alone**: a job whose `media_type` is fuller than the row
  it carries (`models.is_in_place`). Recovery and retry rebuild exactly that from the database, so
  nothing else is stored. The row's `download_task_record_id` (and, for an index, its
  `transcript_task_record_id`) point at the chain's records.
- **While it runs the row stays COMPLETE in its old type**, watchable, with no `file_path`: progress
  is the records'. Only a successful end flips the type, in one guarded transaction
  (`sync_finish_in_place`): a download in the job body (`_finish_in_place_download`, so the chained
  sprite and transcript jobs see the new row), an index in `TranscriptHooks`. A failure or cancel
  leaves the row exactly as it was. If someone else's row of the target type got there first, the
  item's users are given that row instead and the download is discarded.
- **Down** is the owner's choice in the delete dialog (`DELETE /media-details/{id}?keep=TRANSCRIPT|STREAM`,
  and the bulk delete's `keep`): the file, and for a stream the transcript, go; the row stays. It
  applies to everyone who has the item. A COMPLETE row of the target type already there absorbs it
  (`_fold_media_into`), since the unique key allows one per type; any other row of that type is only
  in the way, and goes.
- **A downgrade records what it dropped** in `dismissed_media_types`, and the subscription filter drops
  a subscription job of a dropped type for any row of the URL its subscriber can see. A direct request
  still goes through, and a successful change back clears the type.

Where each write is guarded is in `.claude/rules/orchestrator.md`.

