---
paths:
  - "backend/app/upload_urls.py"
  - "backend/app/routers/uploads.py"
  - "backend/app/repositories/uploads.py"
  - "backend/app/services/uploads.py"
  - "backend/app/services/media_probe.py"
  - "backend/app/services/storage_quota.py"
  - "backend/app/tasks/uploads.py"
  - "backend/tests/routers/test_upload_addresses.py"
  - "backend/tests/routers/test_uploads.py"
  - "backend/tests/routers/test_upload_transcripts.py"
  - "backend/tests/test_upload_conversion.py"
  - "backend/tests/test_upload_script.py"
  - "scripts/**"
  - "docs/UPLOADS.md"
---

# Uploaded files

`PUT /uploads/{filename}` takes a file from a script and makes it an ordinary AUDIO or VIDEO item.
The token side (scope, limiters, why it is token-only) is in `mcp.md`.

## The address

**An upload's `MediaDetails.url` is `upload:{user_id}:{sha256}`** (`upload_urls.py`). Everything else
about an item hangs on its `url`, so a made-up one needs no change to the table, and
`uq_media_details_url_type` keeps one row per user and content.

- **The user id in it is the uploader, not the owner.** An item can move to another owner, and the
  address stays. `GET /uploads/{id}` and the skipping ask for the address, never for `owner_id`.
- **It must be refused wherever a URL comes in.** `POST /ytdl/` grants access to a URL that is already
  in the library, so a guessed or leaked address would hand one user's file to another.
  `is_upload_url` guards `POST /ytdl/` and new or changed subscriptions (422), and drops entries
  of a playlist or channel. A new route that takes a URL needs it too. It ignores case and outer
  spaces, since the URL is trimmed later than it is checked.

## Skipping what was sent before

`KnownUpload.reason` (`repositories/uploads.py`) decides for all three routes:

| The user's row | Reason | `again=true` |
|---|---|---|
| a conversion of it waits or runs, whatever the row's status | `in_progress` | still skipped |
| none, FAILED or CANCELLED | none: stored, in the same row if there is one | |
| COMPLETE with a file they can see | `in_library` | still skipped |
| DELETED, or COMPLETE but kept without its file (`TRANSCRIPT`, `STREAM`) | `deleted` | the file comes back in the same row, with its transcript |
| COMPLETE, but they have no access any more (it moved to another owner) | `deleted` | access comes back, nothing is stored twice, and the answer is `in_library` |
| anything else | `in_progress` | still skipped |

- **Restoring a row makes the sender its owner.** When the row was still an item without a file, its
  owner until then keeps access, and a title or channel that wasn't sent stays as it was.
- **`find_upload` runs before the probe only to save work.** The decision that counts is made again in
  `sync_store_upload` under `FOR UPDATE`. Two first uploads of one file have no row to lock: the unique
  key stops the second, which then tries once more and finds the first.

## Staging and the move into the library

- **The body goes to `{audio_path}/.uploads/{uuid}`, and `staged_upload` removes it however the request
  ends**, a hang-up included. A file to convert is renamed first, so that removal misses it (see
  below). What a crash leaves is swept daily by `cleanup_orphaned_upload_staging`, by last write, so a
  slow upload is never old. The name has no `.part`, or
  `cleanup_incomplete_downloads` could take it after an hour.
- **The audio and video folders can be different mounts.** The file is copied to `.{uuid}.part` beside
  its destination first, so the transaction that holds the row's lock waits only for a rename.
- **The file is placed after the row is claimed and before the commit** (`place_file`). Two identical
  uploads have the same destination: placed earlier, the loser would overwrite the winner's file and
  then delete it. Placed after the commit, a move that
  fails would leave an item without a file.
- **The storage limit is checked three times**: against `Content-Length` before a byte is read, while
  receiving, since that header can be missing, and before storing, since another upload may have landed
  in between.

## Transcripts

`PUT /uploads/{filename}?transcript=true` asks for one. Without it none is made: Whisper takes long,
and a script that sends 100 files would block the `ml` lane.

- **The transcript's task is written in the same transaction as the upload**, so a restart can't lose
  it. A file stored at once submits it right away, without `fetch_captions`: an `upload:` address has
  none, and `_fetch_captions_if_missing` asks nothing for one, whoever set the flag.
- **Behind a conversion it is the job's `downstream`**, which `build_conversion_spec` attaches from the
  task's `upstream_task_ids`, both on upload and after a restart.
- **`sync_end_conversion` ends it with the conversion**, in the same transaction: `UPSTREAM_FAILED`
  behind a failure, `CANCELLED` behind a cancel. A transcript cancelled on its own while it waits is
  not run. One that fails leaves the item in the library.
- **None is made for a skipped file**, since an upload token only adds things, nor for an item that
  has a transcript or one on the way (`again=true` on a kept transcript).
- **The field `transcript`** of `PUT` and `GET /uploads/{media_details_id}` is the item's own, asked for
  by this upload or not: `queued`, `running`, `complete`, `failed`, `cancelled` or null. A skipped
  `PUT` answers null.

## What the file is (`services/media_probe.py`)

- **The content decides, never the name.** `extension_if_kept` is the one place that says which formats
  are stored as they are. All other audio and video is converted; only what is neither gets 415.
- **Every ffprobe and ffmpeg call on an upload needs both whitelists** (`ONLY_THIS_FILE`). A playlist
  or a concat script is a valid "media file" that names other files and addresses, and ffmpeg would
  open them as the server. The protocol list alone still allows local files. For the same reason the
  path is always given as `file:`.
- **A picture can look like a video.** HEIC and AVIF files are `mov` containers to ffprobe, with a video
  stream, so they are told apart by their major brand. The brand `qt` is QuickTime, not MP4, and
  browsers don't all play it.
- **Never seek for an embedded cover.** With `-ss`, even `-ss 0`, ffmpeg drops an MP3's cover.

## Converting what doesn't play everywhere (`tasks/uploads.py`)

`sync_queue_conversion` writes the row and a QUEUED `MEDIA_CONVERSION` task, and `run_conversion_job`
makes the item later through the same `_move_into_library` and `_make_item` as a file stored at once, so
the two can't drift apart. How the job is cancelled, ended and resumed is in `orchestrator.md`.

- **The `task_id` is the name of the staged file** (`conversion_source_path`), and everything else the
  job stages starts with it. So nothing more is stored to resume a conversion, to clean up after one
  (`delete_conversion_staging`), or to tell the daily sweep what is still needed, however old it is.
- **The file is renamed before the commit** (`keep_source`), so there is never a task without its file.
- **A row that was there before is not touched until the conversion succeeds**, only linked to the task
  through `download_task_record_id`. A deleted item, or one kept as its transcript, is therefore left
  as it was by a failure. Its `reason` is then still `deleted`, so sending the file again needs
  `again=true` as before, while `GET /uploads/{id}` says `failed` or `cancelled`: it asks the linked
  task first. Deleting the item removes that link (`stop_conversion`), or it would go on saying so.
- **Streams are copied when they fit, each on its own**: H.264 and HEVC in 8-bit 4:2:0, and AAC. HEVC
  counts because an MP4 with it is stored as it is; it needs the tag `hvc1`, without which iPhones
  refuse it. `+genpts` is for AVI, whose H.264 has no timestamps to copy.
- **Only the first video and the first sound are taken.** Browsers play no other, and iPhones add a
  second sound track (`apac`) that ffmpeg can't read, which would fail the whole file.
- **The thumbnail comes from the original**: the converted file has no cover. Size and duration come from
  the converted file, since a recording made by a browser has no duration in it.
- **Errors reach the user only as a `ConversionError`**, whose text is written for them. The cause is in
  the log.

## The script and the docs page

`scripts/upload_media.py` and `docs/UPLOADS.md` repeat the routes, parameters and answers, so a
change to `routers/uploads.py` goes into both.

- **The script is one file with only the standard library, for Python 3.9**, since users copy it to
  other computers. `scripts/ruff.toml` holds Ruff to that version.
- **It sends `Expect: 100-continue`**, so a 401, 429 or storage limit, all decided before the body is
  read, is answered without the file being sent.

## Tests

`test_upload_conversion.py` replaces the orchestrator's queue with `Jobs`, which runs a conversion
through the real job wrapper when the test says so.

`TestClient` hands over the whole body at once. A test of what happens *during* an upload, such as the
limit or a hang-up, drives the app over raw ASGI (`_put_over_asgi`).
