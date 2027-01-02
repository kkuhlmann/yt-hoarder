import os

import repositories.settings as settings_repo
import repositories.task_records as task_repo
from logger import logger
from models import LIBRARY_MEDIA_TYPES, MediaDetails, TaskStatus
from orchestrator import JobCancelled, JobContext
from services.transcript import (
    TranscriptCancelled,
    add_embeddings,
    create_transcript_blocks,
    update_progress,
)
from upload_urls import is_upload_url
from utils import load_embedding_model
from ytdlp.captions import fetch_captions_beside
from ytdlp.cookies import cookie_session
from ytdlp.subtitles import find_subtitle_file


def _fetch_captions_if_missing(ctx: JobContext, media_details: MediaDetails) -> None:
    """Fetch a library item's YouTube captions before Whisper gets the chance.

    Only a manually requested transcript asks for this: a download with transcripts on
    already fetched its captions in the same yt-dlp run.
    """
    file_path = media_details.file_path
    if (
        is_upload_url(media_details.url)
        or media_details.media_type not in LIBRARY_MEDIA_TYPES
        or not file_path
        or not os.path.isfile(file_path)
        or find_subtitle_file(file_path)
        or settings_repo.sync_get_settings().force_whisper_transcription
    ):
        return

    update_progress(
        ctx.task_id,
        media_details.id,
        0,
        'Fetching YouTube captions...',
        user_id=media_details.owner_id,
    )
    with cookie_session(is_retry=ctx.attempt > 0) as cookie_file:
        captions = fetch_captions_beside(media_details.url, file_path, cookie_file=cookie_file)
    if captions is None:
        logger.info(f'No usable YouTube captions for {media_details.url}; using Whisper')
    ctx.check_cancelled()


def run_transcript_job(ctx: JobContext, md: dict):
    """Whisper transcription + embeddings (the transcription job body).

    Runs inside the spawned ML child process (orchestrator.child_main resolves
    the 'transcription' job to this function) — faster-whisper is imported
    lazily inside the service layer, so only that child process ever loads it.
    """
    logger.info(f'Creating transcript blocks for MediaDetails: {md}')
    # Pop the job flags before constructing MediaDetails (neither is a model field)
    force_recompute = md.pop('force_recompute', False) if isinstance(md, dict) else False
    fetch_captions = md.pop('fetch_captions', False) if isinstance(md, dict) else False
    media_details = MediaDetails(**md) if isinstance(md, dict) else md
    task_id = ctx.task_id

    if fetch_captions and not force_recompute:
        _fetch_captions_if_missing(ctx, media_details)

    try:
        transcript_blocks = create_transcript_blocks(
            media_details, task_id=task_id, force_recompute=force_recompute
        )
    except TranscriptCancelled as e:
        logger.info(f'Transcript task {task_id} cancelled during block generation')
        ctx.skip_downstream = True
        msg = f'Transcript task {task_id} cancelled'
        raise JobCancelled(msg) from e
    except JobCancelled:
        raise
    except Exception as e:
        logger.exception(f'Transcript task {task_id} failed, retrying')
        ctx.retry(e)

    if not transcript_blocks:
        ctx.skip_downstream = True
        return

    # Final cancellation check before the atomic embeddings replace.
    # sync_replace_transcript_blocks_with_embeddings deletes old blocks and writes new
    # in one transaction, which would clobber any cancelled state if we proceeded blindly.
    record = task_repo.sync_get_task_by_task_id(task_id)
    if record is not None and record.status == TaskStatus.CANCELLED:
        logger.info(f'Transcript task {task_id} cancelled before embeddings persistence')
        ctx.skip_downstream = True
        msg = f'Transcript task {task_id} cancelled'
        raise JobCancelled(msg)

    add_embeddings(transcript_blocks, load_embedding_model())
