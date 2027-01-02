# Uploading your own files

You can send audio and video files you already have into your library: recordings, podcast
archives, anything that didn't come from YouTube. An uploaded file is an ordinary audio or video item
there. There is a [script](#the-upload-script) for whole folders, and the
[upload address](#the-upload-address) for scripts of your own.

- [Create a token](#create-a-token)
- [The upload script](#the-upload-script)
- [What happens to a file](#what-happens-to-a-file)
- [The upload address](#the-upload-address)
- [curl](#curl)

## Create a token

Scripts don't sign in with your password. Open the account menu (under your username), choose
**Access tokens**, and create one of the kind **Upload script**. It is shown once, so copy it right
away.

An upload token can only send files in and ask how they are doing. It can't read your library, change
it or delete from it. It stops working when you revoke it, when it expires, or when you change your
password.

Put it in an environment variable, and don't pass it as an option of a command: other users of the
computer can see those.

```bash
export YT_HOARDER_UPLOAD_TOKEN='paste the token here'
```

## The upload script

[`scripts/upload_media.py`](../scripts/upload_media.py) needs only Python 3.9 or newer, so you can
copy that one file to any computer. The upload address is your app's address followed by
`/api/uploads`.

```bash
export YT_HOARDER_UPLOAD_URL=https://host/api/uploads

# A folder
python3 upload_media.py ~/Podcasts

# A folder with a channel
python3 upload_media.py ~/Podcasts --channel "My Podcast"

# The same, with a transcript of each file
python3 upload_media.py ~/Podcasts --channel "My Podcast" --transcript

# Single files, subfolders too, and wait until conversions are done
python3 upload_media.py talk.mov interview.mp3
python3 upload_media.py ~/Recordings --recursive --wait

# Only list what would be sent
python3 upload_media.py ~/Recordings --recursive --dry-run
```

| Option | What it does |
|---|---|
| `--url URL` | The upload address, instead of `YT_HOARDER_UPLOAD_URL` |
| `--channel NAME` | The channel of every file |
| `--title NAME` | The title, only with exactly one file. Without it the file name is the title |
| `--transcript` | Also make a transcript of each file sent. **Without it no transcript is made** |
| `--again` | Also send files that you sent before and then deleted, or kept without their file |
| `--recursive` | Take the files of subfolders too |
| `--wait` | Ask every 5 seconds until conversions, and with `--transcript` the transcripts, are done |
| `--dry-run` | List the files and send nothing |

`python3 upload_media.py --help` explains the same.

Of a folder, the script takes the audio and video files by their ending, sorted by name, and leaves
hidden files out. A file you name directly is always tried. It asks first whether you have sent a
file before, so running it again over the same folder sends nothing twice.

It prints one line for each file (uploaded, converting, skipped or failed) and the numbers at the
end. It stops when the token is refused, your storage limit is reached or the server's disk is full,
since every other file would fail too. After any other error it goes on with the next file. The exit
code is 0 if nothing failed, and 1 otherwise (2 for a wrong command line).

A file that is skipped gets no transcript. You can also start a transcript later in the app.

## What happens to a file

**Title and channel** can be left out. Without a title, the file name without its ending becomes the
title. An upload without a channel is marked **needs details** in the app.

**Files that play in every browser are stored as they are:** MP3, AAC in M4A, FLAC, WAV (PCM), and
MP4 with H.264 or HEVC video and AAC sound or none.

**All other audio and video is converted** in the background, audio to M4A and video to MP4.
**Only the converted file is kept**, so keep your original if you need it. A conversion takes the
first video track and the first sound track. Anything that is neither audio nor video is refused.

**A file you had before is recognised by its content, not its name.** Renaming it changes nothing,
and it is not stored twice. If you deleted it, or kept only its transcript or its stream, it is still
skipped until you ask for it with `again` (`--again`), which brings the file back to the same item.
`again` never stores a second copy of a file that is in your library. A file whose conversion failed
or was cancelled can simply be sent again, unless it was deleted or kept without its file before
that; then it still needs `again`.

**The storage limit counts** for uploads as it does for downloads.

**Transcripts** are made only when you ask, because they take a long time. One is made after the
conversion, if the file needs one.

## The upload address

All routes are below `/api/uploads`, such as `https://host/api/uploads`, and need the header

```
Authorization: Bearer <upload token>
```

A signed-in browser session doesn't work here. (A development setup that doesn't serve the frontend
has no `/api` in front.)

### `GET /uploads/ping`

Whether the token works. Answers `{"username": "..."}`.

### `GET /uploads/check`

Whether you sent a file before, without sending it.

| Parameter | Meaning |
|---|---|
| `sha256` | The SHA-256 of the file's content, 64 hex digits |

Answers `known`, `reason`, `media_details_id` and `title`. When `known` is false, the others are
null, and the file would be stored.

| `reason` | Meaning |
|---|---|
| `in_library` | It is in your library |
| `deleted` | You deleted it, or it is kept without its file; `again=true` brings it back |
| `in_progress` | An earlier upload of it is still being processed |

### `PUT /uploads/{filename}`

Sends a file. The body is the file itself, not a form. `{filename}` is the file's name, encoded for
an address (a space is `%20`).

| Parameter | Meaning |
|---|---|
| `title` | The title. Default: the file name without its ending |
| `channel` | The channel |
| `again` | `true` brings back a file you deleted |
| `transcript` | `true` also makes a transcript |

Answers **201** when the file was taken, and **200** when it was skipped:

| Field | Meaning |
|---|---|
| `status` | `complete` (in the library), `converting` or `skipped` |
| `reason` | Why it was skipped (as for `check`), otherwise null |
| `media_details_id` | The item's id |
| `task_id` | The id of the upload's task, null when skipped |
| `title`, `channel` | Of the item |
| `media_type` | `AUDIO` or `VIDEO` (a skipped item can also be `TRANSCRIPT` or `STREAM`) |
| `transcript` | The item's transcript: `queued`, `running`, `complete`, `failed`, `cancelled` or null. Always null when skipped |

### `GET /uploads/{media_details_id}`

How one of your uploads is doing.

| Field | Meaning |
|---|---|
| `status` | `converting`, `complete`, `failed`, `cancelled` or `deleted` |
| `message` | What the upload's task last said, such as why a conversion failed; can be null |
| `transcript` | As above |

The answer also has `media_details_id`, `title`, `channel` and `media_type`.

### Errors

The answer is JSON with a `detail` field.

| Code | Meaning |
|---|---|
| 400 | The file is empty, or the upload was interrupted |
| 401 | The token is missing, wrong, revoked or expired, or isn't an upload token |
| 403 | Your storage limit is reached, or the file would go over it |
| 404 | `GET /uploads/{media_details_id}`: you have no such upload |
| 415 | Not audio or video |
| 422 | A parameter is wrong, such as a `sha256` that isn't 64 hex digits |
| 429 | Too many requests. Wait as many seconds as the `Retry-After` header says |
| 507 | The server's disk is full |

A reverse proxy in front of the app can have its own limit on the size of a request, and answers
**413** for a larger file. With nginx that is `client_max_body_size`.

## curl

Without a transcript. curl adds the file name after the last slash:

```bash
curl -T "episode.mp3" -H "Authorization: Bearer $YT_HOARDER_UPLOAD_TOKEN" \
  https://host/api/uploads/
```

With a transcript. With options, the file name has to be in the address, and a space in it is `%20`:

```bash
curl -T "episode.mp3" -H "Authorization: Bearer $YT_HOARDER_UPLOAD_TOKEN" \
  "https://host/api/uploads/episode.mp3?transcript=true"
```

Then ask how it is doing, with the `media_details_id` from the answer:

```bash
curl -H "Authorization: Bearer $YT_HOARDER_UPLOAD_TOKEN" https://host/api/uploads/123
```
