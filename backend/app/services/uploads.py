"""Receiving a file from a script and turning it into an item of the library."""

import asyncio
import contextlib
import errno
import hashlib
import os
import re
import shutil
import uuid
from collections.abc import AsyncIterator, Callable, Iterator
from contextlib import asynccontextmanager, contextmanager
from dataclasses import dataclass
from functools import partial

import aiofiles
from fastapi import HTTPException, status

from config import settings
from logger import logger
from models import MediaDetails, MediaType, TaskRecord, TaskStatus, TaskType
from orchestrator import OrchestratorNotRunningError, orch
from orchestrator.recovery import build_conversion_spec, build_transcript_spec
from progress_publisher import publish_status_change
from repositories import task_records as tr_repo
from repositories import uploads as uploads_repo
from repositories.task_records import DIRECT_DOWNLOAD_PRIORITY
from repositories.uploads import KnownUpload, NewUpload, StoreResult, UploadedItem
from serializers import media_details_to_dto, serialize_media_details
from services.cleanup import delete_file
from services.media_probe import MediaProbe, extension_if_kept, extract_thumbnail, probe_media
from services.storage_quota import StorageAllowance, get_storage_allowance
from tasks.sprites import sync_submit_sprites_job
from upload_urls import upload_url
from utils import sanitize_folder_name
from ytdlp.files import (
    conversion_source_path,
    delete_thumbnail,
    move_thumbnail,
    upload_staging_dir,
)
from ytdlp.options import clean_outtmpl
from ytdlp.urls import get_url_hash

UNTITLED = 'Untitled'
EMPTY_MESSAGE = 'The uploaded file is empty.'
DISK_FULL_MESSAGE = "The server's disk is full, so the file was not stored."
NOT_MEDIA_MESSAGE = 'This is not an audio or video file.'
MAX_TITLE_LENGTH_IN_FILE_NAME = 200

_FILE_ENDING = re.compile(r'\.[A-Za-z][A-Za-z0-9]{0,4}$|\.3g[p2]$')
_OUTTMPL_ENDING = '.%(ext)s'
_DISK_FULL_ERRORS = (errno.ENOSPC, errno.EDQUOT)


@dataclass(frozen=True)
class StagedFile:
    path: str
    sha256: str
    size: int


@dataclass(frozen=True)
class UploadRequest:
    user_id: int
    filename: str
    title: str | None
    channel: str | None
    again: bool
    transcript: bool


@contextmanager
def _full_disk_is_507() -> Iterator[None]:
    try:
        yield
    except OSError as e:
        if e.errno not in _DISK_FULL_ERRORS:
            raise
        raise HTTPException(
            status_code=status.HTTP_507_INSUFFICIENT_STORAGE, detail=DISK_FULL_MESSAGE
        ) from e


def _discard(path: str) -> None:
    with contextlib.suppress(FileNotFoundError):
        os.remove(path)


@asynccontextmanager
async def staged_upload(
    chunks: AsyncIterator[bytes], allowance: StorageAllowance
) -> AsyncIterator[StagedFile]:
    """The body as a file outside the library, which is gone when the block ends."""
    path = os.path.join(upload_staging_dir(), str(uuid.uuid4()))
    try:
        with _full_disk_is_507():
            staged = await _receive(path, chunks, allowance)
        if staged.size == 0:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=EMPTY_MESSAGE)
        yield staged
    finally:
        _discard(path)


async def _receive(
    path: str, chunks: AsyncIterator[bytes], allowance: StorageAllowance
) -> StagedFile:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    digest = hashlib.sha256()
    size = 0
    async with aiofiles.open(path, 'wb') as f:
        async for chunk in chunks:
            size += len(chunk)
            allowance.check(size)
            digest.update(chunk)
            await f.write(chunk)
    return StagedFile(path=path, sha256=digest.hexdigest(), size=size)


async def store_upload(staged: StagedFile, request: UploadRequest) -> StoreResult:
    """Put the staged file into the library or in line for a conversion, or say why it is skipped.

    Raises HTTPException when it can't be stored.
    """
    known = await uploads_repo.find_upload(request.user_id, staged.sha256)
    if known is not None and known.is_skipped(request.again):
        return StoreResult(media=known.media, skip_reason=known.reason)

    probe = await asyncio.to_thread(probe_media, staged.path)
    if probe is None:
        raise HTTPException(
            status_code=status.HTTP_415_UNSUPPORTED_MEDIA_TYPE, detail=NOT_MEDIA_MESSAGE
        )
    (await get_storage_allowance(request.user_id)).check(staged.size)

    title, channel = _title_and_channel(request, known)
    item = UploadedItem(
        user_id=request.user_id,
        url=upload_url(request.user_id, staged.sha256),
        media_type=probe.media_type,
        title=title,
        channel=channel,
    )
    extension = extension_if_kept(probe)
    if extension is None:
        return await asyncio.to_thread(_queue_conversion, staged, item, request)
    return await asyncio.to_thread(_store, staged, item, request, probe, extension)


def _store(
    staged: StagedFile,
    item: UploadedItem,
    request: UploadRequest,
    probe: MediaProbe,
    extension: str,
) -> StoreResult:
    upload = NewUpload(
        **vars(item),
        file_path=_library_path(item, extension),
        file_size_bytes=staged.size,
        duration=probe.duration,
    )
    store = partial(
        uploads_repo.sync_store_upload,
        again=request.again,
        transcript_priority=DIRECT_DOWNLOAD_PRIORITY if request.transcript else None,
    )
    with _full_disk_is_507():
        result = _move_into_library(staged.path, upload, store, original=staged.path, probe=probe)
    if result.task_id:
        _welcome(result)
    if result.transcript is not None:
        _submit_transcript(result.transcript, result.media)
    return result


def _queue_conversion(
    staged: StagedFile, item: UploadedItem, request: UploadRequest
) -> StoreResult:
    """Keep the file for a conversion job, which makes it an item later."""
    source = None

    def keep_source(task_id: str) -> None:
        nonlocal source
        source = conversion_source_path(task_id)
        os.replace(staged.path, source)

    try:
        result = uploads_repo.sync_queue_conversion(
            item,
            again=request.again,
            priority=DIRECT_DOWNLOAD_PRIORITY,
            keep_source=keep_source,
            transcript=request.transcript,
        )
    except Exception:
        if source:
            _discard(source)
        raise

    if result.transcript is not None:
        _publish_queued(result.transcript)
    if result.task is not None:
        _submit_conversion(result.task)
    return result


def _submit_conversion(task: TaskRecord) -> None:
    logger.info(f'User {task.user_id} uploaded a file to convert: task {task.task_id}')
    _publish_queued(task)
    try:
        orch.submit_from_thread(build_conversion_spec(task))
    except OrchestratorNotRunningError:
        logger.warning('Orchestrator not running; conversion left queued for startup recovery')


def _publish_queued(task: TaskRecord) -> None:
    publish_status_change(
        task.task_id, task.status.value, task.status_message, user_id=task.user_id
    )


def _submit_transcript(task: TaskRecord, media: MediaDetails) -> None:
    _publish_queued(task)
    payload = serialize_media_details(media_details_to_dto(media))
    try:
        orch.submit_from_thread(build_transcript_spec(task, payload))
    except OrchestratorNotRunningError:
        logger.warning('Orchestrator not running; transcript left queued for startup recovery')


def store_converted(
    task: TaskRecord, converted_path: str, *, original: str, probe: MediaProbe
) -> StoreResult | None:
    """Make the item of a conversion out of its finished file, as if that had been uploaded.

    `probe` is that of the `original`, which has the picture. None if the conversion was
    cancelled meanwhile; nothing is in the library then.
    """
    converted = probe_media(converted_path)
    extension = extension_if_kept(converted) if converted else None
    if extension is None:
        msg = f'{converted_path} does not play everywhere: {converted}'
        raise ValueError(msg)
    item = UploadedItem(
        user_id=task.user_id,
        url=task.download_job_url,
        media_type=task.media_type,
        title=task.title,
        channel=task.channel,
    )
    upload = NewUpload(
        **vars(item),
        file_path=_library_path(item, extension),
        file_size_bytes=os.path.getsize(converted_path),
        duration=converted.duration,
    )
    store = partial(uploads_repo.sync_finish_conversion, task.task_id)
    result = _move_into_library(converted_path, upload, store, original=original, probe=probe)
    if result is not None:
        _welcome(result)
    return result


async def stop_conversion(media: MediaDetails) -> None:
    """End the conversion of an item that is being deleted.

    A conversion that came to nothing is unlinked too, or the upload would be reported as
    failed or cancelled rather than deleted.
    """
    task_id = media.download_task_record_id
    task = await tr_repo.get_task_by_id(task_id) if task_id else None
    if task is None or task.task_type != TaskType.MEDIA_CONVERSION:
        return
    await orch.cancel(task.task_id)
    await asyncio.to_thread(
        uploads_repo.sync_end_conversion,
        task.task_id,
        TaskStatus.CANCELLED,
        uploads_repo.CANCELLED_MESSAGE,
    )
    await asyncio.to_thread(uploads_repo.sync_unlink_unsuccessful_conversion, media.id)


def _clean(text: str | None) -> str | None:
    return (text or '').replace('\0', '').strip() or None


def _title_and_channel(request: UploadRequest, known: KnownUpload | None) -> tuple[str, str | None]:
    """As sent. An item that stayed in the library without its file keeps what wasn't sent."""
    title, channel = _clean(request.title), _clean(request.channel)
    if known is not None and known.is_kept_without_file:
        title = title or known.media.title
        channel = channel or known.media.channel
    name = _clean(request.filename) or ''
    return title or _clean(_FILE_ENDING.sub('', name)) or UNTITLED, channel


def _library_path(item: UploadedItem, extension: str) -> str:
    """Where a download of this channel and title would lie."""
    storage = settings.storage
    root = storage.video_path if item.media_type == MediaType.VIDEO else storage.audio_path
    folder = os.path.join(root, sanitize_folder_name(item.channel) if item.channel else 'Unknown')
    outtmpl = clean_outtmpl(
        title=item.title[:MAX_TITLE_LENGTH_IN_FILE_NAME],
        save_path=folder,
        url_hash=get_url_hash(item.url),
    )
    return f'{outtmpl.removesuffix(_OUTTMPL_ENDING)}.{extension}'


def _move_into_library(
    staged_path: str,
    upload: NewUpload,
    store: Callable[..., StoreResult | None],
    *,
    original: str,
    probe: MediaProbe,
) -> StoreResult | None:
    """Copy beside the destination first: the folders can be different mounts, and the row's
    transaction must only wait for a rename."""
    folder = os.path.dirname(upload.file_path)
    arriving = os.path.join(folder, f'.{os.path.basename(staged_path)}.part')
    staged_thumbnail = f'{staged_path}.thumb.jpg'
    placed = False

    def place_file() -> str | None:
        nonlocal placed
        os.replace(arriving, upload.file_path)
        placed = True
        sidecar = f'{os.path.splitext(upload.file_path)[0]}.thumb.jpg'
        return move_thumbnail(thumbnail, sidecar) if thumbnail else None

    try:
        thumbnail = extract_thumbnail(original, probe, staged_thumbnail)
        os.makedirs(folder, exist_ok=True)
        shutil.move(staged_path, arriving, copy_function=shutil.copyfile)
        return store(upload, place_file=place_file)
    except Exception:
        if placed:
            delete_file(upload.file_path, cleanup_sidecars=True)
        raise
    finally:
        _discard(arriving)
        _discard(staged_thumbnail)


def _welcome(result: StoreResult) -> None:
    if result.replaced_thumbnail:
        delete_thumbnail(result.replaced_thumbnail)
    _announce(result)
    _submit_sprites(result)


def _announce(result: StoreResult) -> None:
    media = result.media
    logger.info(f'User {media.owner_id} uploaded media {media.id}: {media.file_path}')
    publish_status_change(
        result.task_id,
        TaskStatus.COMPLETE.value,
        uploads_repo.UPLOADED_MESSAGE,
        user_id=media.owner_id,
        fields={'title': media.title, 'channel': media.channel, 'percent_complete': 100},
    )


def _submit_sprites(result: StoreResult) -> None:
    if not result.media.duration:
        return
    try:
        sync_submit_sprites_job(
            result.media,
            user_id=result.media.owner_id,
            priority=DIRECT_DOWNLOAD_PRIORITY,
            revive_cancelled=True,
        )
    except Exception:
        logger.exception(f'Could not submit the preview sprites of media {result.media.id}')
