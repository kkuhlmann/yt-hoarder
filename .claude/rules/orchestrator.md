---
paths:
  - "backend/app/orchestrator/**/*"
  - "backend/app/tasks/**/*"
  - "backend/app/repositories/task_records/**/*"
  - "backend/app/routers/task_records.py"
  - "backend/app/routers/ytdl_router.py"
  - "backend/app/routers/subscriptions.py"
---

# Orchestrator and task-body internals

All background work runs inside the uvicorn process via `orchestrator/`. Postgres `task_records` is
the only durable task state. Job registration lives in `tasks/registry.py` (`register_all_jobs()`),
called from the lifespan.

## Layout

**Orchestrator** (`orchestrator/`) — in-process engine for all background work. The parts you wouldn't
get from the filenames:
- `lanes.py` - pop order `(priority, queue_sequence)`, ties by submission order
- `wrapper.py` - `run_job_sync`: before_start → body → on_success/on_cancel/on_retry/on_failure, NOT_READY guard, never-overwrite-CANCELLED guard, downstream chaining
- `recovery.py` - startup recovery rebuilds lanes from TaskRecord truth, since Postgres is the only durable task state; plus the due-retry loop
- `subprocess_runner.py` / `child_main.py` - spawned child for transcription; faster-whisper/ctranslate2 load **only there**, so it's SIGTERM-cancellable and memory is reclaimed per job

**Tasks** (`tasks/`) — job bodies are plain functions taking `(ctx, payload)`; `registry.py` wires
bodies/lanes/hooks/policies via `register_all_jobs()`.

`__init__.py` re-exports job bodies and deliberately does **not** import `tasks.transcription` —
that keeps faster-whisper out of the main process.

## Lanes

Four lanes (`lanes.py`), each 1 wide by default except `default` at 2. **Widths live in
`app_settings` (one column per lane) and are edited live in the Settings UI**, not in `config.yml` —
the lifespan seeds `orch.start()` from the row via `settings_repo.lane_concurrency`, and every
`/settings` write path re-applies the whole mapping through `orch.set_lane_concurrency`.
`orchestrator/jobs.py`'s `DEFAULT_LANE_CONCURRENCY` is only the no-database fallback; a test pins it
to the model defaults so the two can't drift.

Resizing a lane and retargeting the cron cadence both have constraints — see *Resizing a lane* and
*Retargeting the cron cadence* below.

**Why the subscription pipeline has its own lane:** one pipeline job holds its slot for an entire
channel enumeration plus a DB check per video (minutes for a large channel), and priority orders the
*queue* — it cannot preempt a running job. On the `default` lane the two cron job types could occupy
both slots at once and stall manual downloads regardless of priority.

**Priority ladder** (`JobSpec.priority`, 0 = highest; the lane pops by `(priority, queue_sequence)`,
ties by submission order): `0` = explicit Prioritize button, add-subscription and a subscription's
Check now, `1` = `DIRECT_DOWNLOAD_PRIORITY` (manually-submitted downloads, and what a Check now
finds), `5` = `SUBSCRIPTION_DOWNLOAD_PRIORITY` and the `JobSpec` default. Constants live in `repositories/task_records/crud.py`. **Priority is not
inherited** — `JobContext` doesn't carry it and the orchestrator copies only `args` into downstream
specs, so every fan-out site sets it explicitly. Consequence: a subscription backlog can be starved by
a steady stream of manual downloads. That is intended (explicit user requests beat background sync)
and lossless — a populate that never runs leaves no `MediaDetails`, so the next enumeration
rediscovers the video.

## Subscription pipeline

Fired by the built-in cron every `app_settings.subscription_check_minutes` (Settings UI, 1–1440):

```
run_subscription_pipeline (subscriptions lane, serial; plain control flow, early return ends the tick)
├─ get_all_subscriptions_impl
├─ create_download_jobs_from_subs_impl
├─ filter_completed_downloads_impl   (batched: one url IN (...) query per media_type)
└─ fan out → populate_media_details jobs (default lane, parallel, priority 5)
       throttled: blocks while the default lane holds ≥ FANOUT_QUEUE_TARGET
```

The fan-out crosses a lane boundary, which is why it throttles the producer rather than the cycle
(*Subscription fan-out throttling* below).

**Check now** (`POST /subscriptions/{id}/check`, owner or admin) runs the same steps for one
subscription as `SUBSCRIPTION_CHECK_JOB` (`run_subscription_check`), on the same lane, at priority 0
and **whether or not the subscription is enabled**. What it finds fans out at priority 1, and
`DownloadJobDTO.priority` carries that through populate to the download chain, which otherwise ranks
by `subscription_id`. Its fixed `task_id`, `subscription-check-{id}`, collapses repeat presses into one
channel walk; it is submitted under the *owner's* `user_id`, since `GET /tasks/{id}` lets only that
user (or an admin) poll an untracked job.

## Download chain (per job)

```
POST /ytdl/ writes a RESOLVING placeholder TaskRecord, then submits the pipeline
run_populate_media_details (resolves URL, fetches metadata)
└─ create_download_and_transcript_chains_impl
   ├─ adopts the placeholder as the download row (or inserts one), then dispatch_download_chain →
   ├─ download job (downloads lane)
   └─ (optional) transcript JobSpec attached as `downstream` — enqueued into the
      ml lane with the download's return value once the download succeeds
```

`POST /ytdl/` writes that placeholder before resolution starts so a slow submission is still visible.
Its four invariants — and the reason the task_id must never be a `JobSpec.task_id` — are in
*The RESOLVING placeholder* below.

## Features

- **UUID task IDs** pre-assigned before queueing (`TaskRecord.task_id`); ordering via Postgres sequence `task_queue_sequence`
- **Duplicate detection** — partial unique indexes prevent concurrent downloads of the same URL/media_type
- **Retries** — `RETRY` status + `next_retry_at` scanned by the retry scheduler; exponential backoff (downloads 300s–8h ×20), same task_id across attempts (`retry_count` = attempt number, drives cookies-on-retry)
- **Startup recovery** — re-enqueues QUEUED work, resumes interrupted downloads (yt-dlp continues `.part` files) and re-runs the populate job behind a `RESOLVING` placeholder; `tasks.purge_on_startup: true` cancels pending work instead
- **Cancellation** — queued jobs dequeue instantly; running downloads abort at the next yt-dlp progress tick via a cancel event; the transcription child is SIGTERM'd; clip, sprite and conversion ffmpeg get their process group killed; a `RESOLVING` row is cancelled cooperatively (status only — no job exists under its id yet)
- **Prioritize** reorders the in-memory queue entry to the front, task_id unchanged
- **Phase tracking** distinguishes VIDEO vs AUDIO download phases; rate limiting sleeps between downloads (cancel-event aware)
- **Observability** — `GET /tasks/runtime` (admin) or `task tasks:runtime` shows lanes + queued/running jobs

To clear pending work: cancel from the Tasks UI, set `tasks.purge_on_startup: true`, or `task clean`.

## Cancel and resubmit

**Cancel must write a terminal `MediaDetails.status`** (`mark_download_cancelled` /
`sync_mark_download_cancelled`), from all three cancel paths: `revoke_task`, `bulk_cancel_tasks`, and
`DownloadHooks.on_cancel`. `before_start`/`on_success`/
`on_failure` all write one too. Without it a queued-then-cancelled download keeps populate's `NONE`, which is
absent from `_FILTER_SKIP_STATUSES`, so every later subscription tick re-includes the URL and spawns
a populate job that can never produce a download (the CANCELLED `TaskRecord` blocks task creation
via `ACTIVE_DOWNLOAD_STATUSES`) — a permanent per-tick loop growing with every cancellation. Only
in-flight statuses are overwritten, so cancelling a *transcript* task can't disown a finished download.

**`POST /ytdl/` pre-checks `_URL_BLOCKING_STATUSES` and 409s**, rather than letting the pipeline
discover the conflict. That list mirrors every status which makes `_find_duplicate_active_tasks` stand
down, so a submission that gets past it is guaranteed a chain. `CANCELLED` is checked *before* the
ownership split — a cancel holds the URL's slot against whoever asks next, not just the user who
cancelled it — and gets its own message, since the fix is to retry or delete that task rather than to
resubmit. Without this, re-requesting a cancelled URL returned 201 and then did nothing at all.

## `tasks/media.py` — the deferral rules

**`tasks/media.py` — the deferral rules.** Unreleased videos get a visible NOT_READY placeholder
TaskRecord (upserted per URL at populate time, soft-deleted and replaced by a QUEUED chain once the
video airs). "Unreleased" = live or upcoming premiere, or a finished livestream still flagged
`post_live` **whose VOD formats aren't available yet** — yt-dlp can keep `post_live` set for hours
or days after a downloadable VOD exists, so `is_video_ready_for_download` (`ytdlp/info.py`) allows
post-live once real formats are present.

**A deferral also persists a `NOT_READY` `MediaDetails` row** (`_defer_media`) carrying the expected
`release_timestamp` and a `next_check_at`, because the TaskRecord placeholder alone is invisible to
the subscription filter — which keys on `MediaDetails`, so without the row every premiere and every
unavailable video is re-fetched on *every* tick forever. `next_check_at` is a known future premiere
time, else an age-keyed ladder; `_evaluate_not_ready_media` honours it, except for direct downloads,
which always bypass the backoff. Two ladders: a short one for unreleased videos, a much longer one
for videos yt-dlp *positively* reports as gone. `get_url_info` swallows every failure into a `None`,
so `get_url_info_with_failure` + `classify_extraction_error` decide which — and the long ladder is
opt-in by whitelist, since a 429 or bot-check is otherwise indistinguishable from a private video and
parking a rate-limited channel for a week is the worse error.

**Three places must never accept a deferred row as resolved**, or an unreleased video downloads early
using its premiere metadata: the reuse branch and the pre-fetched-metadata shortcut in
`_use_pending_or_fetch_fresh` (both bypass the yt-dlp fetch, hence the readiness check —
`_reuse_or_delete_existing_media` blocks both at once), and the upsert on the way back out. Deferred
rows are updated in place, never delete-and-recreated like SKIPPED: the delete would reset
`created_at`, which the ladder reads. Clearing needs the explicit `sync_clear_deferral` because
`_copy_upsert_fields` refuses to write `status` when it is `NONE`.

## Resizing a lane

Three constraints on resizing:
- **A shrink is necessarily lazy.** Surplus permits are held by *running* jobs and reclaiming one
  would mean killing its job, so `set_concurrency` only retargets and the dispatcher retires permits
  via `absorb_surplus_permit` as jobs finish. `Lane.capacity` (in the `/tasks/runtime` snapshot) is
  what's actually in circulation and trails `concurrency` until then. When `absorb_surplus_permit`
  returns True the dispatcher must neither dispatch nor release — releasing would undo the shrink.
- **`set_lane_concurrency` is event-loop-thread only**, like every other queue mutation. The settings
  router is `async`, so it already is.
- **`downloads` above 1 changes what `download_sleep_seconds` means** — the sleep is per job body, so
  it stops pacing the deployment as a whole. `ml` above 1 runs a faster-whisper child per job, each
  sized by `transcription.whisper_cpu_threads`. Both are bounded to 1–8 server-side.

## Retargeting the cron cadence

**The cron cadence is retargeted live, and that needs `CronJob.schedule_token`.** `cron_loop`
recomputes a fire time only *after* firing, so a change from 60 to 5 would otherwise sit unapplied
until the top of the hour. `IntervalSchedule.version` bumps on a real change and
`refresh_stale_schedules` replaces the pending fire time — before the due-time check, so a retarget
displaces the pending fire rather than racing it. `next_fire_every_n_minutes` anchors its slots on
**midnight, not the hour**, which is what lets a value above 60 mean what it says; the hour-anchored
version silently collapsed everything above 60 to hourly.

## Subscription fan-out throttling

**The fan-out crosses a lane boundary, and that is the whole reason it needs throttling.** A lane
comes from the `JobDefinition`, not the submitting job (`JobSpec` has no `lane` field;
`_submit_nowait` resolves it via `get_job_definition`), so the pipeline holds the single
`subscriptions` slot while every `POPULATE_JOB` it emits lands on `DEFAULT_LANE`. A large channel
would otherwise park thousands of untracked, in-memory-only jobs there — a spike a restart silently
loses.

`_wait_for_fanout_capacity` (`tasks/subscriptions.py`) instead blocks the producer on
`orch.queued_count(DEFAULT_LANE)`, bounding peak depth without capping throughput (the lane still
drains at its own rate; we top it up). Safe to run long because `_fire_cron_job` submits with a fixed
`task_id` and `_submit_nowait` ignores a resubmit whose task_id is already queued or running — a long
pipeline suppresses its own overlapping ticks. `FANOUT_MAX_WAIT_SECONDS` bails if the default lane
wedges, losslessly: the next tick re-enumerates.

Throttle the producer, never the cycle. A pre-enumeration backlog guard that skips the whole tick
throws away a completed channel walk and stalls every *other* subscription for the duration of a
drain.

## The RESOLVING placeholder

Resolution is slow enough to look like a hang — a yt-dlp metadata fetch, a whole
playlist enumeration for `download_playlist`, and a wait behind `DEFAULT_LANE`'s
width — so a submission must be visible before populate finishes. `POST /ytdl/`
writes the download `TaskRecord` up front in `RESOLVING`, titled with the raw URL,
and the chain **adopts that row** rather than minting its own, so the task_id the
user is watching never changes.

Four things the code can't state:

- **The placeholder task_id must never be a `JobSpec.task_id`.** The chain is dispatched
  from *inside* the still-running populate job, so `_submit_nowait`'s idempotence guard
  (`core.py`) would see that id already in `_handles` and silently drop the download. It
  travels as payload data (`DownloadJobDTO.placeholder_task_id`), which is also why
  cancellation is cooperative — `orch.cancel` has nothing to dequeue, so `revoke_task`
  writes `CANCELLED` and `_adopt_placeholder` reads it and stands down.
- **`RESOLVING` is in `ix_task_records_active_unique`'s predicate but *not* in
  `ACTIVE_DOWNLOAD_STATUSES`.** The index gives double-submits the same DB-level dedup
  every other active status gets; staying out of the status list keeps
  `_find_duplicate_active_tasks` blind to the chain's *own* placeholder, which would
  otherwise make it stand down against itself.
- **`guard_resolving_placeholders` wraps *outside* `retry_transient_db`** (see
  `registry.py`). It is the guarantee that no submission is stranded in `RESOLVING` —
  every early return and raise lands in its `finally`, and `sync_retire_placeholder`
  no-ops unless the row is still `RESOLVING`. Inside the retry wrapper it would retire
  the row between attempts, and the retry would find nothing to adopt.
- **The guard is only for a body that owns the row to resolution.** `POPULATE_JOB` does —
  it adopts or writes a specific outcome before returning. `DIRECT_DOWNLOAD_PIPELINE_JOB`
  does *not*: it hands each row to a populate job and returns while that job is still
  queued, so a blanket retire-on-exit kills every chain it just started (silently — the
  chain stands down on the non-`RESOLVING` row and `SKIPPED` is not in the default Tasks
  filter). It is therefore registered unguarded and tracks a `unclaimed` set of task_ids
  in `run_direct_download_pipeline`, discarding each on hand-off and retiring the rest in
  a `finally`. Compare by id *value*: `expand_playlists_impl` round-trips every job
  through `serialize_download_job`, so the dict submitted is never the one that arrived.
  That `finally` is also why the retry moved *inside* the body, onto
  `_fan_out_download_chains` — the ordering rule above still applies.
- **Per-video placeholders are created *after* `filter_completed_downloads_impl`**, so a
  500-video playlist where 480 are already downloaded surfaces 20 rows, not 500 that
  instantly flip to SKIPPED. The rule: a placeholder exists for every URL the user
  explicitly named, plus every video that survives playlist filtering.

Startup recovery resumes these from `TaskRecord.pending_payload`, which is what keeps a
restart mid-resolution from losing the download with no trace: both the pipeline and
populate jobs are `tracked=False`, so the persisted payload is the only record of them.

## Lifecycle hooks (`orchestrator/hooks.py`, run by `orchestrator/wrapper.py`)

`BaseStatusHooks` (status writes + SSE) · `DownloadHooks` (live-row re-resolution, NOT_READY-preserving
success guard, downstream failure marking, cancel file cleanup) · `TranscriptHooks` / `ClipHooks` /
`SpriteHooks` (cleanup of partial transcripts / clip files / truncated sprite sheets `on_cancel`) ·
`ConversionHooks` (see *Upload conversions*).

## Sprite generation

Runs on the `ml` lane as a tracked `SPRITE_GENERATION` task (`SPR` in the Tasks UI). The row is
created at **populate time** by `_persist_download_chain_state`, alongside the download and transcript
rows (VIDEO only), and dispatched later. **The visible SPR row is the point**: the transcript behind
it sits `QUEUED`, and without a row holding the slot that wait looked like a hang.

Four constraints the code can't state:
- **`queue_sequence` is the "dispatched yet?" marker.** The chain row is inserted with it NULL, which
  is what `crud.py`'s queue-position pass and startup recovery both key on — recovery must leave a
  QUEUED sprite alone while `_upstream_still_pending`, or it tiles a file that isn't on disk yet. The
  retry path re-arms a sprite row by clearing it back to NULL.
- **Dispatch lives in `DownloadHooks.on_success`, not the job body**, because that fires for exactly
  the right outcomes: normal success plus the repeat-download and file-already-exists paths (which
  have a file on disk), but not superseded/quota (`SkipJob`, no hooks) or not-ready (returns early on
  the NOT_READY retval). It is the last statement in the hook, so a raise — absorbed by
  `wrapper._run_hook` — costs only the sheet. Moving it back into the body loses all of that.
  Sprites still beat the transcript to the lane, since `core.py` enqueues `spec.downstream` only
  after `run_job_sync` returns.
- **Sprite rows set `download_job_url`**, so `ix_task_records_active_unique` dedups the automatic and
  manual paths for free. But that index counts `CANCELLED` as active, so a cancelled row must be
  retired before inserting (status → `DELETED`; setting `deleted_at` alone does **not** free the slot
  — the predicate has no `deleted_at` clause). Scope of a cancel: **within one chain it sticks** (the
  hook must not silently recreate the row, or the cancel button is a visible no-op), **a new download
  chain wipes the slate**, and **the manual Generate button always wins** (`revive_cancelled=True`).
- **ffmpeg cannot report progress on this pipeline.** `tile` buffers every frame and emits one packet
  at EOF, and `-progress`'s counters track the first output stream — the sheet. Measured on a 30-min
  video: one progress block, at the end; `split` + a second probe output (`null`, `rawvideo`,
  `mpegts`) all still gave one. Only a two-stage pipeline (frames to a temp dir, then tile) yields a
  real percentage. Hence the elapsed-time ticker via `run_ffmpeg_cancellable`'s `on_tick` — don't
  "fix" it by reaching for `-progress` again.

**`mark_downstream_stmt` sweeps every downstream task type by default**, which is what makes a
cancelled or failed download take its whole chain with it. The one exception is the pair of
download-skip paths (repeat download / file already exists): they must end the transcript *without*
touching the sibling sprite row that `on_success` is about to dispatch, hence
`sync_skip_downstream_transcripts` and the `task_types` filter. Both paths must write *something*:
`ctx.skip_downstream` only suppresses the in-memory enqueue, so a path that writes nothing strands
the transcript at `QUEUED` forever.

## Upload conversions

`CONVERSION_JOB` (`run_conversion_job`, `tasks/uploads.py`) turns an uploaded file into M4A or MP4, as a
`MEDIA_CONVERSION` task. What it makes of the file is in `uploads.md`. It runs on the `ml` lane, since it
takes as much CPU as Whisper and must not slow down downloads, at `DIRECT_DOWNLOAD_PRIORITY`.

- **Task and item change together, in one transaction, and only while the task is QUEUED or
  IN_PROGRESS** (`_lock_conversion`, `repositories/uploads.py`). `sync_finish_conversion` and
  `sync_end_conversion` are the only two ways out, and whichever comes first wins: a late cancel can't
  undo a finished item, and a cancelled job can't place its file. Never write a conversion's status with
  `update_one`. The job itself writes COMPLETE, so `ConversionHooks.on_success` does nothing.
- **Every end that is no success goes through `sync_end_conversion`**, which also deletes what was
  staged: the hooks, `revoke_task`, `bulk_cancel_tasks`, `stop_conversion` (the item is deleted), startup
  recovery with its purge, and the stranded sweep. The cancel paths need it because a job cancelled
  while it waits runs no hook; the hook then deletes again what ffmpeg wrote until it was killed.
- **A cancelled conversion gives up its slot when the file is sent again** (`_release_cancelled_slot`),
  as a sprite row does, and stays visible in the Tasks tab until then.
- **It is never retried**, by hand or by a policy, since its file is gone once it has ended.
- **A restart starts it from the beginning**, or fails it if the staged file is gone. A shutdown
  therefore must not delete the source: the job removes it only after COMPLETE.
- **The progress comes from a file** (`-progress file:`) that `on_tick` reads, because
  `run_ffmpeg_cancellable` hands out ffmpeg's output only at the end. The tick also stops the job when
  its item is gone: removing a deleted item for good cancels nothing.

## The transcript-only chain

`media-types.md` has why `TRANSCRIPT` is a media type and the end-every-path rule. The parts the
code can't state:

- **`_run_transcript_only` (`tasks/downloads.py`) decides what to stage and nothing more.**
  1. Reuse anything an earlier attempt staged.
  2. Rate-limit sleep: caption fetches talk to YouTube like downloads do.
  3. A captions-only pass, skipped when `force_whisper_transcription` is on. It sets
     `ignore_no_formats_error`, since formats don't matter for captions and a video whose formats come
     back empty can still be indexed from them.
  4. Parse the caption file (pure Python) only to decide whether audio is needed. An unusable file is
     *deleted*, or the transcript job would pick it up in place of the Whisper audio.
  5. Anything short of usable captions downloads the smallest *English* stream
     (`_TRANSCRIPT_ONLY_AUDIO`, `ytdlp/options.py`) with no re-encode, since Whisper resamples
     anyway. `YtPostProcessor` records it as `file_path`, which is what recovery reads. **Never
     `worstaudio`**: it inverts the whole format sort, language preference included, so on a
     video carrying YouTube auto-dubs it picks a dub, and `tiny.en` renders that as English-looking
     noise. `lang` must also lead `format_sort`, since `+size` alone still lands on whichever dub
     encodes smallest. HLS comes first within each tier because on some videos YouTube 403s every
     https audio stream partway through while the HLS one completes — `worstaudio` only ever
     worked because it happened to land on HLS.

  A subtitle-fetch `DownloadError` goes to Whisper, not to `ctx.retry`.
- **Staged files are named by URL hash alone**, so `cleanup_task_files`, which matches
  `'{title} [{hash}]'`, never finds them. `DownloadHooks.on_failure`/`on_cancel` delete them
  explicitly for TRANSCRIPT jobs. `on_success` writes `POSTPROCESSING`, never `COMPLETE`, and
  dispatches no sprite.
- **`TranscriptHooks` end the item.**
  - `on_success` → `COMPLETE` (stamping `downloaded_at`, which the Transcripts view groups as "Added").
  - `on_failure` → `FAILED`; `on_cancel` → `CANCELLED`.
  - Each deletes the staging; `on_retry` keeps it.

  `sync_finish_transcript_only` always clears `file_path` but moves `status` only off an in-flight
  one (the `_CANCELLABLE_MEDIA_STATUSES` guard), so a late hook can't knock a `COMPLETE` row back.
- **The thumbnail is staged too, and kept only by `on_success`.** The download job saves YouTube's
  480px `hqdefault` as `{staging}.thumb.jpg`; `_finish_transcript_only` moves it to
  `.thumbnails/` **before** deleting the staging, which would otherwise take it, and writes its
  path in the same UPDATE. Every other ending is then covered by the staging cleanup it already has.
  The column is only ever *set* there, so a late failure hook can't clear a kept thumbnail.
- **A queued transcript cancelled by the user runs no hook at all.** So `revoke_task` and the bulk
  cancel call `finish_transcript_only` for either half of a TRANSCRIPT chain. Skip it and the row sits in
  `POSTPROCESSING` forever: the subscription filter skips `POSTPROCESSING`, and the sweep keeps the
  files of anything in flight.
- **Retrying a TR row that has nothing staged re-runs its download.** That happens after a terminal
  failure or a cancel, both of which deleted the staging. The download row is `COMPLETE`, which the
  ordinary retry refuses, so `_retry_transcript_only_from_download` re-arms it directly, with the TR
  chained behind.
- **`create_transcript_blocks` raises when a TRANSCRIPT row has neither captions nor a file**, rather
  than producing an empty transcript that would mark the item done.
- **The staging sweep (`cleanup_orphaned_transcript_staging`) keeps an in-flight item's files
  regardless of age.** A Whisper backlog on the serial ml lane can legitimately outlast
  `cleanup_age_hours`.

## The stream-only finish

`media-types.md` has why a `STREAM` item has no download job. The parts the code can't state:

- **It is the populate job's last step**, after the same resolution, date and duration filters and
  NOT_READY deferral as any download, so an unreleased video still waits for its premiere.
- **Its thumbnail is fetched before the commit and kept straight away**, at
  `kept_thumbnail_path(url, STREAM)`. A failed fetch leaves none and the item completes anyway. If a
  cancel wins the race, the file just written is deleted; anything left by a crash is the orphan
  sweep's. A re-run reuses the kept file, so recovery re-finishing an item fetches nothing.
- **The record is a DOWNLOAD record written straight to COMPLETE** with the message *Added for
  streaming*, and published over SSE like a finished download. COMPLETE is outside
  `ix_task_records_active_unique`, so it never holds the URL's slot. It sets `percent_complete` too,
  since the Tasks UI and the extension draw a bar from it.
- **A deleted stream-only item is re-added without Overwrite.** `POST /ytdl/` sets `overwrite` on an
  owner's request instead of recording the FAILED *previously deleted* attempt every other type
  gets: there is no file for Overwrite to protect.

## In-place chains

`media-types.md` has why an item changes type in place and who may ask. The parts the code
can't state:

- **A chain is in place when its job type is fuller than the row it carries** (`models.is_in_place`,
  sources in `IN_PLACE_SOURCES`). Nothing else marks it, so the payloads recovery and retry rebuild
  carry it for free. Both pick the item's `DownloadJob` of the record's type (`pick_download_job`),
  since an item changed in place holds one per type it has been asked for, not `download_jobs[0]`.
- **Every write a download chain makes to its row is guarded, and the row is written only at the
  end.** Until then it is still the item it was:

  | Write site | In place |
  |---|---|
  | `_resolve_live_media_details` | the row by id, not `(url, job type)`; already of the job's type means an earlier attempt landed, and the job carries on as an ordinary download of it |
  | the record's `media_type` | the job's, so the record holds the new type's slot in `ix_task_records_active_unique` |
  | `_check_repeat_download` | never a repeat |
  | quota and not-ready skips | write the record only; never SKIPPED onto the row, never delete it |
  | `YtPostProcessor` | not attached; `CapturePathPostProcessor` remembers the path, which the row gets only at the flip |
  | file already on disk | goes to `_finish_in_place_download` |
  | `DownloadHooks._update_entity_status`, `on_cancel`'s `mark_download_cancelled` | skipped |
  | `DownloadHooks.on_success` for an index | "Staged for transcription", no row write, no sprites |
  | `TranscriptHooks._finish_transcript_only` | a STREAM payload is an index: `_finish_indexing_in_place` |

  A row with no `file_path` mid-chain is also what keeps `has_playable_file`, `/media/{id}`, the
  clip-from-source choice and the storage sums right. An index's staged audio is found by URL
  (`create_transcript_blocks` falls back to `find_staged_audio`), and the staging sweep keeps a
  stream being indexed through `sync_get_in_flight_transcript_only_urls`.
- **A download flips in its body, an index in its hook.** The sprite and transcript jobs chained after
  a download must see the new row, and `core.py` enqueues them only after the body returns; an index
  has nothing chained after its transcript. A playlist video's playlist add waits for the flip too,
  since playlists hold only items with a file.
- **The flip is one guarded transaction** (`sync_finish_in_place`): the row must still be the COMPLETE
  source type, or it is `GONE`. A target row of the URL that is COMPLETE or still running wins
  (`GRANTED`): the item's users get access to it and the download is deleted unless another row uses
  the file. A leftover target row from a chain that ended only holds the key, so it goes, its users
  given the item; not when its owner skipped or deleted it, which the ordinary path deletes without
  a grant too.
- **Two chains must never run on one row**: the second would race the first's flip. Populate stands
  down on a busy row (`_take_in_place_row`), and `POST /ytdl/` 409s it up front.
- **Cancelling an index from the item leaves its links**, so its transcript cell shows the cancel and
  the next Generate starts over, releasing the item's own cancelled slot first.
- **A TRANSCRIPT job with no transcript job of its own stands down**
  (`create_download_and_transcript_chains_impl`): staging alone would leave the item in POSTPROCESSING
  with nothing coming to end it.

## Clips from the source

An item with no file (transcript-only, stream-only, or deleted media that kept its transcript) is
clipped from YouTube by `CLIP_FROM_SOURCE_JOB` (`run_source_clip_job`, `tasks/clips.py`). The router picks it
whenever `has_playable_file` is false, never on a bare `file_path` check: a transcript-only row
mid-chain carries its *staged Whisper audio* as `file_path`, which is neither the media nor kept.

- **yt-dlp only resolves the streams; the app's own ffmpeg fetches and cuts the section.** yt-dlp's
  `download_ranges` runs ffmpeg under a blocking `proc.wait()` with no progress hooks, so a cancel
  could not land until the fetch finished, and a precise cut there needs `force_keyframes_at_cuts`,
  which encodes to the container's defaults, so an MP3 takes a second lossy pass. Through
  `run_ffmpeg_cancellable` a cancel kills the process group like any clip's, and the output is
  encoded once, exactly as a clip of a local file is.
- **ffmpeg must be handed what yt-dlp would send.** `_source_clip_inputs` copies `FFmpegFD`
  (`yt_dlp/downloader/external.py`): each stream's `http_headers` as `-headers`, and the session's
  cookies for its URL as `-cookies`. The command is therefore never logged — it holds signed URLs
  and cookies.
- **ffmpeg must also wait as yt-dlp would.** YouTube holds a session's streams back for the length
  of the pre-roll ad it would have shown, and 403s any fetch before then. yt-dlp records the moment
  as each format's `available_at` and its downloader sleeps until it, which is why its own range
  download works where a fetch straight after `extract_info` fails. `_wait_until_streams_served`
  copies the sleep on the job's cancel event. Measured 2026-10-21: a ~3s wait, and fetches of
  `web_embedded` streams made before it 403'd.
- **It runs on the downloads lane**, paced with the downloads, since it talks to YouTube. On `ml`
  it would wait behind Whisper. It is still a `CLIP_GENERATION` task with `ClipHooks`, so recovery
  and the retry ceiling treat it as any clip.
- **Its options carry `sleep_interval_requests` but never `ratelimit`**, the same split as
  metadata extraction: yt-dlp transfers nothing. The format selectors exclude
  `http_dash_segments`, a manifest only yt-dlp's own downloader can assemble.
