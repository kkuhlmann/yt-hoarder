"""Converting uploaded files that don't play everywhere."""

import contextlib
import errno
import subprocess
import time
from collections.abc import Callable
from datetime import timedelta

from logger import logger
from models import TaskRecord
from orchestrator import JobCancelled, JobContext
from orchestrator.recovery import find_chained_queued_transcript
from orchestrator.retry import TRANSIENT_DB_ERRORS
from progress_publisher import publish_progress
from repositories import task_records as tr_repo
from repositories import uploads as uploads_repo
from repositories.uploads import CONVERSION_BROKE_OFF_MESSAGE, CONVERTING_MESSAGE
from serializers import media_details_to_dto, serialize_media_details
from services.media_probe import ONLY_THIS_FILE, MediaProbe, probe_media
from services.uploads import DISK_FULL_MESSAGE, store_converted
from tasks.ffmpeg import run_ffmpeg_cancellable
from ytdlp.files import conversion_source_path, delete_conversion_staging

CONVERSION_TIMEOUT = timedelta(hours=24)
PROGRESS_UPDATE_SECONDS = 5.0
PROGRESS_TAIL_BYTES = 2000

TIMEOUT_MESSAGE = 'The conversion took longer than 24 hours and was stopped.'
NOT_CONVERTIBLE_MESSAGE = (
    'This file could not be converted. It may be damaged, or in a format that is not supported.'
)

_COPY_VIDEO = ('-c:v', 'copy')
_COPY_HEVC = (*_COPY_VIDEO, '-tag:v', 'hvc1')
_EVEN_SIZE = 'pad=ceil(iw/2)*2:ceil(ih/2)*2'
_ENCODE_VIDEO = (
    *('-c:v', 'libx264', '-preset', 'fast', '-crf', '23'),
    *('-pix_fmt', 'yuv420p', '-vf', _EVEN_SIZE, '-fpsmax', '60'),
)
_COPY_AUDIO = ('-c:a', 'copy')
_ENCODE_AUDIO = ('-c:a', 'aac', '-b:a', '192k')


class ConversionError(Exception):
    """A conversion that failed, in words for the user."""


def run_conversion_job(ctx: JobContext, _payload: dict) -> dict:
    """Convert an uploaded file to M4A or MP4 and make it an item of the library."""
    task = uploads_repo.sync_get_conversion(ctx.task_id)
    if task is None:
        msg = f'Conversion {ctx.task_id} is not wanted any more'
        raise JobCancelled(msg)
    try:
        return _convert_and_store(ctx, task)
    except (JobCancelled, ConversionError):
        raise
    except Exception as e:
        logger.exception(f'Conversion {ctx.task_id} failed')
        disk_full = isinstance(e, OSError) and e.errno in (errno.ENOSPC, errno.EDQUOT)
        raise ConversionError(
            DISK_FULL_MESSAGE if disk_full else CONVERSION_BROKE_OFF_MESSAGE
        ) from e


def _convert_and_store(ctx: JobContext, task: TaskRecord) -> dict:
    source = conversion_source_path(ctx.task_id)
    probe = probe_media(source)
    if probe is None:
        raise ConversionError(NOT_CONVERTIBLE_MESSAGE)
    converted = f'{source}.converted'
    _run_ffmpeg(ctx, source, probe, converted)

    result = store_converted(task, converted, original=source, probe=probe)
    if result is None:
        msg = f'Conversion {ctx.task_id} was cancelled while it ended'
        raise JobCancelled(msg)
    delete_conversion_staging(ctx.task_id)
    ctx.skip_downstream = find_chained_queued_transcript(ctx.task_id) is None
    return serialize_media_details(media_details_to_dto(result.media))


def _run_ffmpeg(ctx: JobContext, source: str, probe: MediaProbe, dest: str) -> None:
    progress_path = f'{source}.progress'
    cmd = _build_conversion_command(source, probe, dest, progress_path)
    logger.info(f'Converting upload {ctx.task_id}: {" ".join(cmd)}')
    try:
        result = run_ffmpeg_cancellable(
            cmd,
            CONVERSION_TIMEOUT.total_seconds(),
            cancel_event=ctx.cancel_event,
            on_tick=_create_progress_reporter(ctx, progress_path, probe.duration),
        )
    except subprocess.TimeoutExpired as e:
        raise ConversionError(TIMEOUT_MESSAGE) from e
    if result.returncode != 0:
        logger.error(f'Conversion {ctx.task_id}: ffmpeg stderr: {result.stderr}')
        disk_full = 'No space left on device' in result.stderr
        raise ConversionError(DISK_FULL_MESSAGE if disk_full else NOT_CONVERTIBLE_MESSAGE)


def _build_conversion_command(
    source: str, probe: MediaProbe, dest: str, progress_path: str
) -> list[str]:
    """Only the streams a browser would play are taken: the first video and the first sound."""
    streams = []
    if probe.video:
        streams += ['-map', '0:V:0', *_video_codec(probe)]
    if probe.audio:
        audio_codec = _COPY_AUDIO if probe.main_audio_fits_mp4 else _ENCODE_AUDIO
        streams += ['-map', '0:a:0', *audio_codec]
    return [
        *('ffmpeg', '-nostdin', '-v', 'error', '-y'),
        *('-progress', f'file:{progress_path}'),
        *ONLY_THIS_FILE,
        *('-fflags', '+genpts', '-i', f'file:{source}'),
        *streams,
        *('-movflags', '+faststart', '-f', 'mp4' if probe.video else 'ipod'),
        f'file:{dest}',
    ]


def _video_codec(probe: MediaProbe) -> tuple[str, ...]:
    if not probe.main_video_fits_mp4:
        return _ENCODE_VIDEO
    return _COPY_HEVC if probe.video[0] == 'hevc' else _COPY_VIDEO


def _create_progress_reporter(
    ctx: JobContext, progress_path: str, duration: float | None
) -> Callable[[], None]:
    """Tick callback that writes how far ffmpeg is to the task, and stops if its item is gone."""
    last_write = time.monotonic()

    def report() -> None:
        nonlocal last_write
        now = time.monotonic()
        if now - last_write < PROGRESS_UPDATE_SECONDS:
            return
        last_write = now
        with contextlib.suppress(*TRANSIENT_DB_ERRORS):
            if uploads_repo.sync_get_conversion(ctx.task_id) is None:
                ctx.cancel_event.set()
                return
            fields = _progress_fields(_converted_seconds(progress_path), duration)
            tr_repo.sync_update_one(ctx.task_id, fields)
            publish_progress(ctx.task_id, fields, user_id=ctx.user_id)

    return report


def _progress_fields(seconds: float, duration: float | None) -> dict:
    if duration:
        return {'percent_complete': min(99, int(100 * seconds / duration))}
    return {'status_message': f'{CONVERTING_MESSAGE} {timedelta(seconds=int(seconds))} done'}


def _converted_seconds(progress_path: str) -> float:
    """The last position in the file that ffmpeg's -progress appends to."""
    with contextlib.suppress(OSError), open(progress_path, 'rb') as f:
        f.seek(0, 2)
        f.seek(max(0, f.tell() - PROGRESS_TAIL_BYTES))
        for line in reversed(f.read().split(b'\n')):
            key, _, value = line.partition(b'=')
            if key == b'out_time_us' and value.strip().isdigit():
                return int(value) / 1_000_000
    return 0.0
