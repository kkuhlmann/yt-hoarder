---
paths:
  - "backend/app/repositories/**/*"
  - "backend/app/routers/**/*"
  - "backend/app/services/**/*"
  - "backend/app/models.py"
  - "backend/app/main.py"
  - "backend/migrations/**/*"
---

# Repositories, routers, services, models and migrations

Deep detail for the data and API layers. The access-control tiers live in the root `AGENTS.md`.

## Models (`models.py`) — the constraints worth knowing before you write a query

- `Tag` unique per `(user_id, name)`; `MediaTag` unique per `(user_id, media_details_id, tag_id)`
- `MediaRating` one per `(user_id, media_details_id)`, 1–5 enforced by a CHECK constraint
- `MediaAccess` carries a source type: DIRECT, PLAYLIST, SUBSCRIPTION
- `MediaType` has two no-file values (`NO_FILE_MEDIA_TYPES`): `TRANSCRIPT`, for media indexed but never kept, and `STREAM`, for media kept only to watch through YouTube. `LIBRARY_MEDIA_TYPES` is the other two, and is what the Downloads view lists. A row's type changes in place. The why of all three is in `media-types.md`
- `DEFAULT_PLAYER_CLIENTS` / `DEFAULT_COOKIES_PLAYER_CLIENTS` **only affect a fresh `app_settings` row** — see *The seeded `app_settings` row* below and `ytdlp.md`
- `PlaylistMedia.position` has no unique key, so every writer of positions (add, remove, reorder, a downgrade leaving its playlists) takes a `FOR UPDATE` lock on the `Playlist` row **before** touching its `playlist_media` rows; without it the parallel populate jobs of one downloaded playlist read the same `MAX(position)`, and taken after the rows it deadlocks against an add. An auto-added row keeps its YouTube index in `source_index` and goes in front of the first row from later in the source playlist, so the order is YouTube's, not the jobs' finishing order. Any video added or removed on YouTube renumbers the ones after it, so both pipelines refresh every saved `source_index` (`refresh_playlist_source_indexes`) before `filter_completed_downloads_impl` drops the jobs of already-downloaded videos. The index comes from `get_playlist_indexes`: flat yt-dlp entries carry no `playlist_index`
- `MediaDetails.dismissed_media_types` lists the types the owner dropped by downgrading the item, so a subscription can't bring them back. It is deliberately not in `_UPSERT_FIELDS`
- `Subscription` unique per `(url, string_match, media_type, user_id)` — `media_type`, not `audio_only`, since a transcript-only subscription is `audio_only` without being an audio one. Editing `audio_only` moves `media_type` with it; a TRANSCRIPT or STREAM subscription's mode is fixed
- `User` also holds the recovery columns: `password_reset_requested_at`, `must_change_password`, `password_changed_at`, `recovery_code_hash`, `recovery_code_expires_at`; and the play-history switch, `keep_play_history` and `play_history_cleared_at`
- `PlaySession` is one row per play (a rewatch is a new row), unique on the client-made `session_uuid`. Its media FK is `SET NULL` with a title/channel/type/duration snapshot, so history outlives a hard delete; `imported` rows, seeded from `playback_state`, carry a date but no listening time. `PlaybackState` stays the resume position — see *Play history* below

## Routers (`routers/`)

One per domain, named for the prefix they mount. Two things you wouldn't guess: `/media-details`
also owns **tags and ratings** (they have no router of their own), and its keyword `search` supports `&&` / `||` operators (parsed in `build_search_condition`,
`repositories/media_details.py` — `&&` binds tighter than `||`, and single `&` / `|` are literal).
`/health` is inline in `main.py`, as is the SPA catch-all, which **404s any unmatched path under
`/api/` or `.well-known/`** instead of falling through to `index.html`. Without that guard an unknown
endpoint answers 200 with a page of HTML, which no client can tell from a real response — the service
worker deciding whether a reply is cacheable least of all. `resolve_spa_file` returns `None` for those paths;
everything else still falls back to the shell so client-side routes keep booting. The MCP endpoint
(`{API_PREFIX}/mcp`, `mcp_server/http.py`) is registered there too, as two exact routes ahead of the
catch-all. Personal access tokens, for MCP, the browser extension and uploads, are managed under
`/auth/tokens`; `/uploads` takes upload tokens only; `/extension/me` is how the extension checks its
token and `/extension/tasks` is the task list its popup polls. `/history` records play sessions and serves the listening stats and the
History browser; **every route there is scoped to the caller and ignores `admin_view`**, because play
history is personal.

## Query-building convention

- **Conditions list** for queries with optional/conditional filters: `conditions = []` → append → `stmt.where(and_(*conditions))`
- **Inline `.where()`** for fixed-condition queries: `select(Model).where(Model.id == id)`
- Avoid chaining conditional `.where()` calls; use the conditions list pattern instead

## Storage limits

`User.storage_limit_bytes` (nullable, None = unlimited), set via
`PUT /auth/users/{user_id}/storage-limit`, measured from actual files owned by the user.
Transcript-only and stream-only items are exempt at every check (router, populate, download job): they keep no file.

## Repositories (`repositories/`) — two non-obvious bits

- `task_records/` is a package: `crud.py` (async), `retry.py` (downstream marking + retry/dispatch), `sync_ops.py` (sync, for job bodies), `bulk.py`. `__init__.py` re-exports the externally-used names so `from repositories import task_records` keeps working
- `base_access.py` is a factory — `create_access_functions()` generates share/unshare/has_access for the *three* structurally identical access repos (subscription, playlist, clip). **`media_access.py` is hand-written and cannot join them**: `MediaAccess` is unique on `(user_id, media_details_id, source_type, source_id)`, not `(user_id, fk)`, so one user legitimately holds several rows for the same media and revoking one source must leave the others standing. Every factory signature is 2-arg and its bulk insert hardcodes `index_elements=['user_id', fk]` — wrong constraint, wrong arity. The provenance columns are also what the extra surface exists for: source-scoped revokes, `has_direct_access`, and `get_transfer_candidate_user_ids` (ownership transfer on owner-delete, ordered DIRECT > SUBSCRIPTION > PLAYLIST). Note the owner check reads `MediaDetails.owner_id`, not the `user_id` the factory assumes

## `/semantic/search` scoping

**`/semantic/search` is scoped by the same `_build_media_conditions` the media list uses**, so the
group-folder drill-down, tag chips, minimum rating and the keyword box all narrow which transcripts
are searched. `transcript_embeddings` has no ORM model, so the bridge is
`build_media_scope_subquery`, which compiles those conditions to a SQL fragment spliced into the raw
`text()` queries. Four things there are load-bearing:
- **The compiled fragment's bind names must stay disjoint from the ones the search builders bind by
  hand** (`query`, `embedding`, `limit`, `fts_query`, …); `test_transcript_scope_sql.py` pins it.
  `literal_binds` would remove the problem and add an injection hole — the search string is user
  input.
- **It passes `include_owned=True`.** A soft delete calls `remove_all_access_for_media`, which drops
  every `MediaAccess` row *including the owner's*, so the access subquery alone hides an owner's own
  kept transcripts from them. This is the same gap the list closes with its `owner_id` fallback for
  DELETED/SKIPPED.
- **`status` is deliberately not threaded.** Transcript search spans every status, and passing one
  would also swap that widened access branch back to the narrower `owner_id`-only one.
- **A narrow scope runs through a `MATERIALIZED` CTE specifically to deny the planner the HNSW
  index.** pgvector post-filters an index scan, so a scoped `ORDER BY embedding <=> :q LIMIT n`
  returns far fewer rows than asked — an empty result, not an error — which is exactly what drilling
  into a group folder produces. Flattening that CTE back into the outer query reintroduces it
  silently. Above `_EXACT_SCOPE_MEDIA_LIMIT` media the filter is no longer narrowing enough to beat
  the index, so the index path stays; one `count_scoped_media` query picks between them and
  short-circuits an empty scope before an embedding is ever computed. No dataset a test can seed
  makes the planner choose the index path, so `test_scoped_vector_cte_is_materialized` pins the
  keyword rather than the behaviour.

More rules came with the MCP tools, which call `get_hybrid_search_results` with filters the UI
never sends (`channels`, `released_from`/`released_to`, `title_contains`, `media_ids`, a separate
`fts_text`):
- **New filters belong in `_build_media_conditions`, i.e. in the scope, never in an outer `WHERE`**
  on the search query. Only the scope reaches the `MATERIALIZED` exact path; an outer filter is
  exactly the post-filter that silently returns too few rows. `channels=[]` deliberately matches
  nothing, so a caller whose names all failed to resolve can't get the whole library back.
- **`semantic_cache`'s key is a hand-written tuple: every parameter that changes the result must be
  in it**, or a call differing only in that parameter is served another call's hits. The cache also
  returns its own list object, so callers must copy, never annotate hits in place. Its size is
  counted in hits, not entries: one MCP search caches hundreds.
- **`media_ids` lives in the scope** like every other filter. An empty list matches nothing.

The index path has its own rules:
- **It returns at most `hnsw.ef_search` rows (40 by default), counted before the scope filters
  them**, so a deep or scoped search silently comes back short. `_use_iterative_index_scan` fixes
  this per query:
  - it sets `hnsw.iterative_scan=strict_order` and raises `ef_search` to the requested depth;
  - it uses `set_config(..., true)`, so the settings last only for the transaction and must be
    applied in the same session as the query;
  - only the index path calls it; the exact path needs none of it;
  - `test_transcript_index_path.py` forces the index (exact limit 0, seqscan and sort off), keeps
    a control case proving the cap is real, and rebuilds the index from its own rows first,
    since the session-wide graph left by earlier tests can't reach every live row.
- **No tiebreaker on the index path's `ORDER BY embedding <=> …`.** HNSW order is approximate, and a
  second key only adds a sort node. The exact, keyword and RRF orderings all break ties by block id,
  which is what keeps MCP's search pages stable.

## Transcript block times

**Blocks the aggregator writes now partition the timeline** (`start < end <= next.start`).
`_aggregate_segments_into_blocks` cuts each block off where the next one starts, because caption
cues (YouTube's roll-up auto-captions especially) and Whisper segments overlap their successors.

**Stored rows may still overlap, by a cue or more:** the old aggregator ended each block at the end
of the next block's first cue, and nothing rewrites existing rows. Consequences:
- **Readers place windows by `start_time`.** Overlapping `end_time`s make an end-time overlap test
  return the previous block too; see `get_blocks_in_window`.
- **An end time on an old row is an overestimate**, by about one cue.

## Transcript-only and stream-only media in queries

Why `TRANSCRIPT` and `STREAM` are media types, and the supersede rule's purpose, are in
`media-types.md`. How the queries carry them:

- **`_build_media_conditions` takes `media_types` and `has_transcript`.**
  - The list, `/groups` and `/stats` routers default `media_types` to `LIBRARY_MEDIA_TYPES` through
    `_media_types_filter` (the Downloads view), unless `media_type` names one type or `all_types=true`
    asks for every type (the All view). The transcript search scope and MCP pass none, so
    transcript-only rows stay searchable. Don't default it inside the builder, or search loses them.
  - `has_transcript=true` is the Transcripts view: every status, with `include_owned`, so owner-kept
    DELETED transcripts (from before downgrades kept them as transcript-only items) show — the same
    widened access the search scope uses.
- **`_not_superseded_condition` joins every *user-scoped* query** (list, groups, stats, the search
  scope).
  - It reads the full row's `owner_id` through an alias (`media_details_1`).
    `test_include_owned_widens_access_to_owned_media` therefore asserts on `media_details.owner_id`
    specifically, not on any `owner_id`.
  - The admin all-users view (`user_id` None) deliberately skips it. That keeps the unscoped search
    SQL byte-identical, so it stays on the HNSW index path, and that view shows both rows.
  - What supersedes what lives in one place, `_supersedes`: a TRANSCRIPT row gives way to an AUDIO or
    VIDEO row with transcript blocks, a STREAM row to any COMPLETE AUDIO, VIDEO or TRANSCRIPT row;
    either way one the user can see, by owner or `MediaAccess`. Its batched form for the subscription
    filter is `sync_get_superseded_urls`, and the router's single-URL check is `is_superseded_for`.
    Both build on `_supersedes`, so the three agree by construction; a new rule belongs there.
- **A thumbnail lives as long as the item does.** One with no file is kept under
  `{audio_path}/.thumbnails/`, named by `kept_thumbnail_path(url, media_type)`: the same key as
  `uq_media_details_url_type`, so two rows of one URL never share a file. The paths that enforce it:
  - A downgrade (`sync_downgrade_media`) *moves* the sidecar to the kept path for the new type before
    `delete_file(..., cleanup_sidecars=True)` would take it, as an index does with a stream's kept one.
    An upgrade replaces the kept thumbnail with its new file's sidecar, keeping the old one if that
    fetch fails.
  - A soft delete deletes it. Rows deleted with their transcript kept, as deletes left them before
    downgrades existed, keep theirs until `DELETE /{id}/transcripts` or a hard delete takes it.
  - `cleanup_orphaned_thumbnails` sweeps old files no `thumbnail_path` references: a crash between
    a move and its row write, or a row deleted by URL.
- **A downgrade is a delete that keeps a lesser type** (`keep=TRANSCRIPT|STREAM` on
  `DELETE /media-details/{id}` and the bulk delete; `keep_transcripts=true` is the older spelling of
  `keep=TRANSCRIPT`). Only the owner's or an admin's delete of a COMPLETE item downgrades, with no
  ownership transfer, since it changes the item for everyone who has it; anyone else's still removes
  only their own access. Keeping a transcript the item hasn't got keeps it for streaming, and keeping
  what the item already is changes nothing (outcome `kept`). It is refused (409) while a task still
  runs on the item, and leaves the item's playlists in the same transaction, so a refusal leaves
  them too.
  - **A COMPLETE row of the target type absorbs it** (`_fold_media_into`); any other one, unless a
    task still runs on it, is deleted out of the way, since folded into it the item would leave the
    library (`_downgrade_target_row`). Folding moves access, tags and play history
    move over, the surviving row's rating stays and its resume position yields only to a later one,
    clips and download jobs are repointed, and blocks move when that row has none. The absorbed row is
    *hard* deleted: a DELETED row would make every later request of the URL 409 "previously deleted".
  - **The row remembers what it dropped** in `dismissed_media_types` (text values, not a native enum
    array, which psycopg handles badly), which `sync_get_dismissed_urls` reads per viewer for the
    subscription filter. A change back to a type (`sync_finish_in_place`) removes it.
- **List rows carry `youtube_id`, `transcript_block_count` and `upgrade_task`** on every row:
  `upgrade_task` is the download changing a no-file item into audio or video, while it runs or after
  it failed or was cancelled (`upgrade_task_info`); `GET /{id}/transcript` carries it too.
- **Library stats leave transcript-only and stream-only items out** (`_complete_library_media()` in
  `repositories/stats.py`). The transcription-coverage figures keep every `COMPLETE` row but
  stream-only ones, because transcript-only items are in their numerator, and dropping them from the
  denominator alone could push coverage past 100%. A stream-only item never has a transcript, so it
  could only dilute the figure.
- **Transcript storage stats (`/stats/transcript-storage`) measure physical space**, so their scope
  differs from every other stats figure:
  - **The bytes are real table sizes, apportioned.** `pg_total_relation_size` of `transcript_blocks`
    and of `transcript_embeddings` (heap, TOAST and every index, FTS GIN and HNSW included) is split
    across channels by each one's share of block row bytes (`pg_column_size` of the whole row) and
    of embedding count. **The shares are of the whole instance even in a scoped view**; otherwise a
    one-channel filter would claim both tables outright.
  - **No status and no supersede condition.** A deleted item's kept transcript and a superseded
    transcript-only row both still occupy space. A user's view is "shared with me OR mine" for the
    same soft-delete reason as `include_owned`. `database_bytes` goes only to the admin all-users
    view, since it describes the instance.
  - **One instance-wide snapshot does the expensive part.** It holds the per-media aggregates over
    every transcript row, is cached for 15 minutes, and is loaded single-flight under an
    `asyncio.Lock`. Each view only selects its in-scope media ids and sums snapshot entries in
    Python. **Keep the scope out of the snapshot query**, or every user and filter pays the full
    scan again. The snapshot aggregates per media *before* any join: a join above the scan would
    carry each block's whole-row value through its hash and sort.
  - **Its own endpoint, fetched outside `useStats`'s `Promise.all`**, so a cold snapshot never holds
    up the rest of the Stats page.

## Embeddings (`services/embeddings.py`)

`services/embeddings.py` — `OnnxEmbedder`: all-MiniLM-L6-v2 on onnxruntime, replacing sentence-transformers so
**torch is not a dependency at all** (~1 GB off the venv). onnxruntime/tokenizers/huggingface-hub were
already present for faster-whisper's Silero VAD. Reproduces the sentence-transformers pipeline exactly
— transformer → attention-masked mean pool → L2 normalize — so vectors stay interchangeable with those
written by the old torch build (measured: max component delta 2.3e-07, cosine 0.9999999, identical
result ordering). Two things are load-bearing: `max_seq_length` comes from the repo's
`sentence_bert_config.json` (**256**, not the tokenizer's 512 — getting it wrong silently shifts
embeddings), and the ONNX feed dict is filtered by `session.get_inputs()` since exports differ on
whether `token_type_ids` is declared. `resolve_model_repo` hard-rejects any model but
all-MiniLM-L6-v2; a different model means a different vector space, so allowing one would silently
invalidate every stored embedding.

## Password recovery

No email integration exists — every path is trust- or filesystem-based.

- **Session invalidation** is the load-bearing mechanism: `create_jwt_token` stamps an `iat` and the middleware drops any token whose `iat` predates `User.password_changed_at`. That `iat` carries **sub-second precision on purpose** — the change/reset endpoints write `password_changed_at` and then immediately mint the caller's replacement cookie, so whole-second granularity would make the replacement look contemporaneous with the tokens it must displace (and it did: a test caught exactly this). `password_changed_at` starts NULL, so tokens predating the feature survive until that user's next password change.
- **`must_change_password`** is enforced in `get_required_user_id` *and* `get_admin_user_id`, mirroring the `is_approved` gate. Consequence: `/auth/me/change-password` cannot use those dependencies — it reads `request.state.user_id` directly, since it's the endpoint a locked user needs in order to clear the flag.
- **The invariant that decides who gets flagged: a password *generated for* someone else is always temporary; a password someone *chose themselves* never is.** So `POST /users/{id}/reset-password` always sets the flag (it takes no body — there is deliberately no opt-out, and a stale client sending the old `require_change` field can't resurrect one), while `/auth/me/change-password`, `/auth/admin-recovery/complete` and the CLI script clear it. Don't add a "let them keep it" path: it would leave the admin holding a working credential for another user's account indefinitely, which is the whole thing this prevents.
- **Admin recovery** (`services/admin_recovery.py`) writes a single-use code to `/data/admin-recovery.txt` (host `./data/`, the same mount as `BACKGROUNDS_DIR`). The file holds a **code, not an already-applied password** — a live credential there would let any anonymous caller lock the admin out on demand. Requesting while an unexpired code exists is a no-op, so repeat calls can't invalidate a code the admin is mid-way through fetching. A `PermissionError` surfaces the `chown 1000:1000 data/` hint, and because the file write precedes the DB update, a failure leaves no half-issued code.
- Both unauthenticated endpoints (`/auth/forgot-password`, `/auth/admin-recovery/request`) return an identical response for unknown, non-admin, and valid usernames — they must not become username/admin oracles.
- **CLI fallback**: `backend/app/scripts/reset_password.py`, run as `task admin:reset-password -- <user>`. It lives under `backend/app/` because the prod image copies only that directory (`Dockerfile.prod`); the pre-existing `backend/scripts/` dir is bind-mounted in dev and **does not exist in prod**.

## Migrations

**Adding an enum value takes two revision files.** Postgres rejects DDL/DML referencing a
value added in the same transaction, and `migrations/env.py` sets
`transaction_per_migration=True` precisely so a later revision *can* use it. Put the
`ALTER TYPE` alone in one file and everything that names the value in the next.

**The schema starts at `baseline_schema`; every later revision in `migrations/versions/` is a delta on it.**
Most of it is autogenerated from SQLModel metadata; the block at the end of `upgrade()` is not,
because `--autogenerate` cannot see any of it — the `vector` extension, the `transcript_embeddings`
table and its HNSW index, `transcript_blocks.text_search` (a generated tsvector column) and its GIN
index, the standalone `task_queue_sequence`, and the seeded `app_settings` row. Alembic will
actively propose **dropping** the four schema objects there, since they are absent from
`SQLModel.metadata`. Anything added to that block needs a matching drop in `downgrade()` by hand.
One more autogenerate quirk to expect: it renders `sqlmodel.sql.sqltypes.AutoString()` for string
columns without emitting `import sqlmodel`, so a freshly generated revision `NameError`s until you
add it.

**Every foreign key's `ondelete` must be declared on the model, not just in a migration.**
`tests/conftest.py` builds the test schema with `SQLModel.metadata.create_all`, so a cascade that
exists only because some migration wrote it is absent from every test database — production deletes
cascade, test deletes raise. Declaring it is also what keeps the autogenerated baseline in step with
the live schema. **Eight of the 35 FKs still declare none**, so Postgres's NO ACTION applies:
`media_details`' two task-record ids, `download_jobs.subscription_id`, `clips.task_record_id`, and
`user_id` on `Tag`, `MediaTag`, `MediaRating` and `PlaybackState`. The last four mean that deleting a
user who has tagged, rated or played anything fails with an FK error; giving them `CASCADE` takes a
model change *and* a migration.

**Server defaults are deliberately almost absent** — only `task_records.retry_count` has one. A
`server_default` is what `ADD COLUMN ... NOT NULL` needs to backfill existing rows; it is not a design
choice worth carrying. SQLModel propagates `Field(default=)` to the SQLAlchemy column as
a *Python-side* default, which both the ORM and Core `insert()` apply to omitted columns, so nothing
in the app depends on the database supplying one. Adding `server_default` would duplicate every
default in two places that must then be kept in sync.

## Play history (`play_sessions`)

One row per play, recorded by the client (`frontend/app/lib/playHistory.ts`) and upserted through
`PUT /history/sessions/{uuid}` (`repositories/play_history.py`). `PlaybackState` is separate and
stays the resume position; nothing about history may change it.

- **The upsert is idempotent and only grows.** The client re-sends a session's whole running totals,
  from heartbeats, offline replays and page-hide beacons alike, so they can arrive late, twice or out
  of order. `listened_seconds`, `media_seconds`, `max_position` and `ended_at` take `GREATEST`, and
  `completed` is ORed. The snapshot (title, channel, type, duration) comes from `MediaDetails` when the
  row is created, never from the body. Media access is checked on create. A `playlist_id` the caller
  can't see is stored as NULL rather than left to raise an FK error.
- **Pause and clear are decided by the server.** While `keep_play_history` is off, the endpoint
  answers `{"recorded": false}` with a 200, so client queues drain instead of retrying forever. Clear
  sets `play_history_cleared_at`, and any session that *started* before it is refused afterwards,
  so another device's unsent plays can't resurrect cleared history.
- **History is never pooled.** Every `/history` route takes `get_required_user_id`, never
  `get_effective_user_id`, and nothing is cached: these are cheap indexed single-user queries, and a
  figure lagging a play by the stats cache's five minutes looks broken.
- **`/history/calendar` pages and searches.** It takes `start`/`end` (at most 371 days, the
  desktop grid widened back to a Sunday; `end` clamps to today) and the `/history/search` query `q`,
  which `/history/day` takes too. Both go through `history_search_condition`, where a query of only
  `&&`/`||` matches nothing. `first_date` is the earliest matching play at any time, so the client
  knows when to stop paging back. `q` is a parameter rather than part of `HistoryScope`, because the
  scope also feeds summary, top and rhythm, which a search must not narrow.
- **Imported rows have dates but no time.** The migration seeds one per `playback_state` row with a
  `last_accessed`. They count as plays (calendar, streaks, share of library played,
  watched folders, `play_count`), and every figure measured in time filters `imported = false`.
- **A row stands for `plays` plays**: 1, except an imported row, which carries the item's old
  `access_count` (debounced to one per play session). Per-item and all-time totals — `play_count`,
  the summary's all-time plays, Stats' Most Played — **sum `plays`, never `count(*)`**.
  Per-day figures (calendar, streaks, week/month/year totals, watched folders) count rows, since an
  imported row has one date and stacking its plays there would invent a busy day.
  `playback_state.access_count` is gone (`drop_playback_access_count`): history is the only play
  counter. Most Played (`/stats/engagement`) therefore reads the caller's history even in admin view;
  admin view widens only which media are in scope.
- **Days are the viewer's own.** Timestamps are naive UTC. Buckets convert in SQL with
  `local_ts(col, tz)` (`timezone(tz, timezone('UTC', col))`). Day, month and year *ranges* are
  computed in Python by `local_time.local_bounds_utc`, which handles DST days, and compared against
  the raw column. That keeps the `(user_id, started_at)` index usable and keeps the zone name out of
  the compiled transcript-search scope.
- **The library's play dimensions follow the viewer even in admin view**, keyed on `rating_user_id`
  as tags and ratings are:
  - `date_field='watched'` (with `date_day` and `tz`) and `never_played` are built in
    `_build_media_conditions`, so they reach the transcript search scope. Both are also part of
    `semantic_cache`'s key.
  - `never_played` excludes **both** recorded plays and `PlaybackState` rows that have a
    `last_accessed`, since an item with a resume bar isn't unplayed. Its `NOT IN` filters out NULL
    media ids, because a single NULL in the list would make it match nothing at all.
  - Watched folders (`_media_groups_by_watched`) are built from distinct (media, bucket) pairs. An
    item played twice in a day counts once there, and an item played on two days appears in both.
    It has its own count query because `_count_distinct_groups` can't take a join.

## The seeded `app_settings` row

**Runtime settings** live in the single-row `app_settings` table (see the `AppSettings` model) and are
edited in the Settings UI, taking effect on the next task execution without a restart. **The row is
INSERTed by `baseline_schema.py`, so the model's field defaults never execute for this table** — the
migration is the source of truth for what a live install actually runs, and nothing keeps the two in
step on its own. `tests/test_migration_defaults.py` runs the migration against a scratch database and
asserts the seeded row equals `APP_SETTINGS_DEFAULTS`, column by column over `tuple(APP_SETTINGS_DEFAULTS)`
— so a new column needs its value in the migration *and* in that constant, or the test fails. That is
also why the seed uses literals rather than importing the constant: importing it would make the test
compare the constant against itself. Note the test runs `upgrade head`, not just the baseline, so a
later revision that rewrites a seeded column (`realign_player_clients`) has to agree with the constant
too — and changing a default that existing installs must also pick up takes **both** an edited baseline
seed and a data migration, since the baseline only ever runs on a fresh database.
