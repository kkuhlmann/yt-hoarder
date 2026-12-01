"""Fetching a library item's YouTube captions on their own, after its download."""

import os

from yt_dlp import YoutubeDL

from logger import logger
from ytdlp.options import create_caption_fetch_options
from ytdlp.subtitles import prefer_untranslated_captions, usable_subtitle_file


def fetch_captions_beside(url: str, media_file_path: str, *, cookie_file: str | None) -> str | None:
    """Write `url`'s English captions beside `media_file_path`, where the transcript job
    looks for them, and return the caption file's path if it holds a usable transcript.

    Best-effort: any failure is logged and returns None, so the caller falls back to
    Whisper rather than retrying the job over captions.
    """
    base_path = os.path.splitext(media_file_path)[0]
    try:
        with YoutubeDL(create_caption_fetch_options(url, base_path, cookie_file)) as ydl:
            info = ydl.extract_info(url, download=False)
            prefer_untranslated_captions(info)
            ydl.process_ie_result(info, download=True)
    except Exception as e:  # noqa: BLE001 — no captions means Whisper, never a failed job
        logger.warning(f'Could not fetch captions for {url}: {e}')
    return usable_subtitle_file(media_file_path)
