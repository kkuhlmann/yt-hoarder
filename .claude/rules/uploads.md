---
paths:
  - "backend/app/upload_urls.py"
  - "backend/app/routers/uploads.py"
  - "backend/app/repositories/uploads.py"
  - "backend/app/services/uploads.py"
  - "backend/app/services/media_probe.py"
  - "backend/app/services/storage_quota.py"
  - "backend/tests/routers/test_upload_addresses.py"
  - "backend/tests/routers/test_uploads.py"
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
  ends**, a hang-up included. What a crash leaves is swept daily by `cleanup_orphaned_upload_staging`,
  by last write, so a slow upload is never old. The name has no `.part`, or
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

## What the file is (`services/media_probe.py`)

- **The content decides, never the name.** `extension_if_kept` is the one place that says which formats
  are stored as they are. The rest are 415.
- **Every ffprobe and ffmpeg call on an upload needs both whitelists** (`_ONLY_THIS_FILE`). A playlist
  or a concat script is a valid "media file" that names other files and addresses, and ffmpeg would
  open them as the server. The protocol list alone still allows local files. For the same reason the
  path is always given as `file:`.
- **A picture can look like a video.** HEIC and AVIF files are `mov` containers to ffprobe, with a video
  stream, so they are told apart by their major brand. The brand `qt` is QuickTime, not MP4, and
  browsers don't all play it.
- **Never seek for an embedded cover.** With `-ss`, even `-ss 0`, ffmpeg drops an MP3's cover.

## Tests

`TestClient` hands over the whole body at once. A test of what happens *during* an upload, such as the
limit or a hang-up, drives the app over raw ASGI (`_put_over_asgi`).
