"""Receiving a file from a script and turning it into an item of the library."""

import asyncio
import contextlib
import errno
import hashlib
import os
import re
import shutil
import uuid
from collections.abc import AsyncIterator, Iterator
from contextlib import asynccontextmanager, contextmanager
from dataclasses import dataclass

import aiofiles
from fastapi import HTTPException, status

from config import settings
from logger import logger
from models import MediaType, TaskStatus
from progress_publisher import publish_status_change
from repositories import uploads as uploads_repo
from repositories.task_records import DIRECT_DOWNLOAD_PRIORITY
from repositories.uploads import KnownUpload, NewUpload, StoreResult
from services.cleanup import delete_file
from services.media_probe import MediaProbe, extension_if_kept, extract_thumbnail, probe_media
from services.storage_quota import StorageAllowance, get_storage_allowance
from tasks.sprites import sync_submit_sprites_job
from upload_urls import upload_url
from utils import sanitize_folder_name
from ytdlp.files import delete_thumbnail, move_thumbnail, upload_staging_dir
from ytdlp.options import clean_outtmpl
from ytdlp.urls import get_url_hash

UNTITLED = 'Untitled'
EMPTY_MESSAGE = 'The uploaded file is empty.'
DISK_FULL_MESSAGE = "The server's disk is full, so the file was not stored."
NOT_MEDIA_MESSAGE = 'This is not an audio or video file.'
NOT_YET_MESSAGE = (
    "This format can't be stored yet. What can: MP3, AAC in M4A, FLAC, WAV (PCM), and MP4 "
    'with H.264 or HEVC video and AAC sound.'
)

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
    """Put the staged file into the library, or say why it is skipped.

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
    extension = extension_if_kept(probe)
    if extension is None:
        raise HTTPException(
            status_code=status.HTTP_415_UNSUPPORTED_MEDIA_TYPE, detail=NOT_YET_MESSAGE
        )
    (await get_storage_allowance(request.user_id)).check(staged.size)

    return await asyncio.to_thread(_store, staged, request, probe, extension, known)


def _store(
    staged: StagedFile,
    request: UploadRequest,
    probe: MediaProbe,
    extension: str,
    known: KnownUpload | None,
) -> StoreResult:
    title, channel = _title_and_channel(request, known)
    base_path = _library_base_path(
        probe.media_type, title, channel, upload_url(request.user_id, staged.sha256)
    )
    upload = NewUpload(
        user_id=request.user_id,
        sha256=staged.sha256,
        media_type=probe.media_type,
        title=title,
        channel=channel,
        file_path=f'{base_path}.{extension}',
        file_size_bytes=staged.size,
        duration=probe.duration,
    )
    with _full_disk_is_507():
        result = _move_into_library(staged.path, probe, upload, base_path, request.again)

    if result.replaced_thumbnail:
        delete_thumbnail(result.replaced_thumbnail)
    if result.task_id:
        _announce(result)
        _submit_sprites(result)
    return result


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


def _library_base_path(media_type: MediaType, title: str, channel: str | None, url: str) -> str:
    """Where a download of this channel and title would lie, without the file ending."""
    storage = settings.storage
    root = storage.video_path if media_type == MediaType.VIDEO else storage.audio_path
    folder = os.path.join(root, sanitize_folder_name(channel) if channel else 'Unknown')
    outtmpl = clean_outtmpl(
        title=title[:MAX_TITLE_LENGTH_IN_FILE_NAME], save_path=folder, url_hash=get_url_hash(url)
    )
    return outtmpl.removesuffix(_OUTTMPL_ENDING)


def _move_into_library(
    staged_path: str, probe: MediaProbe, upload: NewUpload, base_path: str, again: bool
) -> StoreResult:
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
        return move_thumbnail(thumbnail, f'{base_path}.thumb.jpg') if thumbnail else None

    try:
        thumbnail = extract_thumbnail(staged_path, probe, staged_thumbnail)
        os.makedirs(folder, exist_ok=True)
        shutil.move(staged_path, arriving, copy_function=shutil.copyfile)
        return uploads_repo.sync_store_upload(upload, again=again, place_file=place_file)
    except Exception:
        if placed:
            delete_file(upload.file_path, cleanup_sidecars=True)
        raise
    finally:
        _discard(arriving)
        _discard(staged_thumbnail)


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
