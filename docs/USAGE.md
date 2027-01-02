# Using YT-Hoarder

The tour of the app after [installation](../README.md#installation): what each tab is for, every
download and subscription option, and how search, play history, transcripts and stream-only items
behave.

- [Getting started](#getting-started)
- [Tabs](#tabs)
- [Download options](#download-options)
- [Uploading your own files](#uploading-your-own-files)
- [Subscription options](#subscription-options)
- [Searching](#searching)
- [Play history](#play-history)
- [Transcripts](#transcripts)
- [Stream-only items](#stream-only-items)
- [Offline mode](#offline-mode)

## Getting started

1. **Register** the first account, which becomes the administrator.
2. **Add content:** create a subscription for a channel or playlist, or paste a single video or
   playlist URL to download on demand.
3. **Monitor the Tasks tab** as downloads and optional transcription run. A pasted URL appears
   immediately as **Resolving** while its details are fetched.
4. **Open a download** in the built-in player. Playback position is saved per user, and transcribed
   items show their transcript beside the player, to follow along, search, and jump to any line.
5. **Clip, collect, and share:** extract a clip on the waveform, add media to a playlist, and share
   any of it with other users on the instance.
6. **Research it (optional):** turn on MCP and ask an AI agent what your channels have said — see
   [Research with an AI agent](../README.md#research-with-an-ai-agent).

## Tabs

| Tab | Purpose |
|-----|---------|
| **Library** | Browse the library, play media, search transcripts, create clips, rate and tag; sort by plays or filter to what you've never played; pick which table columns to show; switch to grid view and group into folders by channel, tag, download or upload date, or the day you watched it. A picker at the top switches views: **All** (the default) lists everything you've kept, **Downloads** only downloaded audio and video, **Stream only** only [stream-only items](#stream-only-items), and **Transcripts** everything with a transcript, including transcript-only items |
| **Subscriptions** | Add and edit channel and playlist subscriptions and their filters |
| **Clips** | Manage clips created from your media, including those cut straight from YouTube for transcript-only and stream-only items |
| **Playlists** | Create and order playlists, play them through, and create clips from any track |
| **Tasks** | Monitor active downloads and transcription jobs. A submitted URL appears as **Resolving**, then **Queued** with the real title. Unreleased videos (live streams, upcoming premieres, post-live processing) appear as **Not Released**; subscriptions retry them automatically, one-off downloads must be re-added once the video airs. A task awaiting an automatic retry shows what failed and when it will retry (`HTTP 403 (3/20): Retries in 4m`) |
| **Stats** | Your listening (see [Play history](#play-history)), storage on disk and transcripts' space in the database (text vs embeddings, by channel), download trends, transcription coverage, and your most played items and channels |
| **Settings** | Runtime configuration (admin only) |

## Download options

The choices beside the URL box on the **Library** tab. They apply to that submission only.

| Option | What it does |
|---|---|
| **Video** / **Audio** | Downloads the video, or only its audio, saved as m4a to the audio path. Audio switches the quality selector to bitrate tiers. |
| **Transcript only** | Keeps only the transcript, for searching: from YouTube's captions, or if a video has none, from Whisper run on a temporary audio download that is deleted afterwards. It doesn't count toward your storage limit. Hides the options below that it makes irrelevant. See [Transcripts](#transcripts). |
| **Stream only** | Downloads nothing and indexes nothing: the video joins your library with its title, channel and thumbnail, and plays through YouTube. It doesn't count toward your storage limit. See [Stream-only items](#stream-only-items). |
| **Playlist** | Treats the URL as a playlist and expands it into one download per video. Off, a `watch?v=…&list=…` URL downloads only the single video it points at. |
| **Overwrite** | Re-downloads a URL already in your library, replacing the existing copy and its transcript. Off, an already-downloaded URL is skipped. |
| **Transcript** | Makes the item searchable by spoken content. Uses the video's English YouTube captions (manual or auto-generated) when they can be fetched, and transcribes it with Whisper after it downloads otherwise — a caption fetch that fails never fails the download. |
| **Quality** | Caps the resolution — **Best** takes the highest available, otherwise the best format at or below the height you pick (1440p–360p). |
| **Quality** (audio-only) | Caps the bitrate. **Best** and **128 kbps** copy YouTube's native AAC stream untouched; 96/64/48 kbps re-encode down to hit the target. |

## Uploading your own files

Audio and video you already have can be sent into your library with a script, whole folders at a
time. See [UPLOADS.md](UPLOADS.md).

## Subscription options

Set per subscription when you add it, and editable afterwards. Subscriptions carry the same
**Video** / **Audio** / **Transcript only** / **Stream only** choice and the **Overwrite**,
**Transcript**, and **Quality** options as above, applied to every video they find, plus filters
deciding *which* videos qualify. Transcript only and Stream only are fixed once the subscription
exists — to switch a channel between them and downloading, add a second subscription.

| Option | What it does |
|---|---|
| **Date filter** | Ignores anything released on or before this date, so a new subscription doesn't pull in a channel's entire back catalogue. |
| **Title filter** | Only downloads videos whose title contains this as a whole word, case-insensitive — `mix` matches "Mix" but not "remix". |
| **Min / Max duration** | Skips videos shorter or longer than the given number of **minutes**. Useful for excluding Shorts, or multi-hour streams. |
| **Enabled** | The switch on each row in the Subscriptions table. Pauses scheduled checking without deleting the subscription or anything it downloaded. |

Filtered-out videos are recorded as skipped rather than re-examined every cycle. Loosening a filter
later re-evaluates them, so widening a duration range or clearing a title filter picks up the videos
it previously passed over. How often subscriptions are checked is set in **Settings**, not here.

To check one subscription right away instead of waiting for the schedule, press the bolt icon on its
row (**Check for new videos now**). It works on a subscription that is switched off too, so a disabled
subscription can serve as a manual-only one, and the videos it finds are queued ahead of scheduled
subscription downloads. Only the subscription's owner, or an admin, sees the button.

## Searching

The Library tab has two search boxes.

- **Search downloads** matches channel and title. Combine terms with `&&` (both) and `||` (either):
  `lofi && mix` needs both words, `cats || dogs` either one. `&&` binds tighter, so `a && b || c`
  reads as `(a && b) || c`. A single `&` or `|` is matched as text, so `Q&A` finds "Q&A".
- **Transcript search** finds passages by what was said, each linked to its moment. A slider sets the
  balance between exact words (**Keyword**) and meaning (**Semantic**). Results are narrowed by the
  downloads search, the open folder, the tag chips and the minimum rating.

## Play history

Every time you play something it is recorded for your account: when, for how long, how far you got,
and whether you finished. Watching the same video twice, or on two days, makes two entries. A play
counts once you have listened for 10 seconds. Plays made in [offline mode](#offline-mode) are kept on
the device and sent once you are back online.

- **Stats** shows your listening over time (by day, week or month, audio and video apart), your
  current and longest streak, the hours you usually listen at, your most played items and channels,
  the channels you spend the most time on, and what you played on this day in earlier years. The
  **History** panel lists every play for a day: pick one on the calendar or with the date picker, or
  search everything you have ever played by title or channel. The calendar shows a year at a time
  (13 weeks on a phone); its ‹ › arrows step back through earlier listening. While you search, it
  lights up only the days with matching plays, and picking a day lists just that day's matches.
  History is personal: an admin's all-users view does not show anyone else's.
- **Downloads** can sort by **Plays**, filter to **Never played** (under **Filters**), and group into
  **Watched date** folders, by year, month and day. Days follow your device's time zone.
- **Keep play history stats** in your account menu (the menu under your username) turns recording
  off. That only pauses it: what is already recorded stays until you choose **Clear play history**
  at the bottom of the History panel. Resume positions are separate and are kept either way.

History started the day this feature arrived. Anything you had played before then is listed once,
on the day you last played it, without a listening time. Its play count still includes every time
you had opened it before, so **Plays** and **Most Played** show the whole total.

## Transcripts

- **Watch with the transcript.** The **Transcript** button on any media page shows it beside the
  player (below it on a phone); press it again to hide it and give the player the full width. The
  page remembers your choice, and opening an item for its transcript shows it again. The playing line is highlighted, clicking a line jumps there, and the
  search box filters to matching lines. Media without one offers **Generate transcript**, which
  uses the video's English YouTube captions when it can fetch them and runs Whisper otherwise.
- **The Transcripts view**, picked at the top of the Library tab, lists everything you can search:
  transcript-only items and library media with a transcript. It has the other views' grid, folders
  and bulk actions.
- **Transcript-only items** keep just the transcript and a thumbnail. The text comes from YouTube's
  English captions, or from Whisper run on a temporary audio download when there are none. They play
  through YouTube's privacy-enhanced embed (`youtube-nocookie.com`) and remember your position. They
  show in the All view but not in Downloads or playlists, and the **Download** button on their page,
  like the ⬆ on their row, offers **Download video** and **Download audio**.
- **Clip without a file.** The scissors on a YouTube item's row, or **Create Clip** under its embedded
  player, saves a section as MP4 or MP3; the server fetches just that part from YouTube.

Good to know:

- **An item changes in place.** When you download your own transcript-only item, it becomes the video
  (or audio), keeping its transcript, tags, rating, resume position and play history. Until the
  download finishes it stays as it was; its row shows the progress. Someone you shared it with who
  downloads it gets a copy of their own instead.
- **Deleting keeps what you choose.** Deleting your own media offers to keep the transcript (it
  becomes transcript-only) or to keep it for streaming, as well as to delete it outright. Deleting a
  transcript-only item's transcript (the ✕ on its row) keeps it for streaming. Either way it changes
  for everyone you shared it with, and a subscription won't bring back what you removed.
- Captions and Whisper are English-only. Whisper is CPU-heavy and runs one job at a time, so a large
  backlog of videos without captions takes a while.

## Stream-only items

Pick **Stream only** to keep a video in your library without downloading it or indexing a
transcript, so you can watch it here through YouTube's privacy-enhanced embed.

- **It's added straight away.** No download is queued: the task finishes as soon as the video's
  title, channel and thumbnail are fetched, and shows *Added for streaming*.
- **It lives in the All and Stream only views**, with ratings, tags, sharing and the resume position
  like anything else, but not in Downloads, playlists or offline mode, since there is no file.
- **Keep more of it later.** Its page's **Download** button and its row's ⬆ offer **Download video**
  and **Download audio**, and its transcript controls **Generate transcript**. The item itself
  becomes what you asked for, with its tags, rating, resume position and play history, once that
  finishes; until then it stays watchable, and a download that fails leaves it as it was. Only the
  item's owner (or an admin) can change it this way; anyone else who downloads it gets a copy of
  their own.
- **Clip it** from its row's scissors or its page, as for transcript-only items: the server fetches
  just that section.
- It doesn't count toward your storage limit, and a subscription set to Stream only adds a channel's
  new videos the same way.

## Offline mode

Audio and video can be saved to a phone and played with no connection. It needs HTTPS and a
production install; setup, storage limits and what works offline are in [OFFLINE.md](OFFLINE.md).
