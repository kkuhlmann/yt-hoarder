"""Uploaded files as media rows: what a user has sent before, and storing what is new.

An upload is one row per user and content, under the address upload_urls.upload_url makes.
"""

import uuid
from collections.abc import Callable
from dataclasses import dataclass
from enum import Enum

from sqlalchemy import and_, exists, or_
from sqlalchemy.exc import IntegrityError
from sqlmodel import select

from database import db
from models import (
    NO_FILE_MEDIA_TYPES,
    MediaAccess,
    MediaDetails,
    MediaType,
    TaskRecord,
    TaskStatus,
    TaskType,
    utc_now,
)
from repositories.media_access import sync_add_access_bulk
from repositories.media_details import has_playable_file
from upload_urls import upload_url

UPLOADED_MESSAGE = 'Uploaded'

_UNSUCCESSFUL_STATUSES = (TaskStatus.FAILED, TaskStatus.CANCELLED)


class SkipReason(str, Enum):
    IN_LIBRARY = 'in_library'
    DELETED = 'deleted'
    IN_PROGRESS = 'in_progress'


@dataclass(frozen=True)
class KnownUpload:
    """A row of this user's upload, and whether they can still see it."""

    media: MediaDetails
    has_access: bool
    message: str | None = None

    @property
    def reason(self) -> SkipReason | None:
        """Why the same file is not stored again; None if nothing came of the earlier one."""
        if self.media.status in _UNSUCCESSFUL_STATUSES:
            return None
        if self.media.status == TaskStatus.DELETED:
            return SkipReason.DELETED
        if self.media.status != TaskStatus.COMPLETE:
            return SkipReason.IN_PROGRESS
        if self.media.media_type in NO_FILE_MEDIA_TYPES or not self.has_access:
            return SkipReason.DELETED
        return SkipReason.IN_LIBRARY

    def is_skipped(self, again: bool) -> bool:
        return self.reason is not None and not (again and self.reason == SkipReason.DELETED)

    @property
    def is_kept_without_file(self) -> bool:
        return (
            self.media.status == TaskStatus.COMPLETE
            and self.media.media_type in NO_FILE_MEDIA_TYPES
        )


@dataclass(frozen=True)
class NewUpload:
    user_id: int
    sha256: str
    media_type: MediaType
    title: str
    channel: str | None
    file_path: str
    file_size_bytes: int
    duration: float | None


@dataclass(frozen=True)
class StoreResult:
    media: MediaDetails
    task_id: str | None = None
    skip_reason: SkipReason | None = None
    replaced_thumbnail: str | None = None


def _known_upload_stmt(user_id: int):
    has_access = or_(
        MediaDetails.owner_id == user_id,
        exists().where(
            and_(
                MediaAccess.media_details_id == MediaDetails.id,
                MediaAccess.user_id == user_id,
            )
        ),
    )
    return select(MediaDetails, has_access, TaskRecord.status_message).outerjoin(
        TaskRecord, TaskRecord.id == MediaDetails.download_task_record_id
    )


def _known_upload(row) -> KnownUpload | None:
    if row is None:
        return None
    media, has_access, message = row
    return KnownUpload(media=media, has_access=bool(has_access), message=message)


async def find_upload(user_id: int, sha256: str) -> KnownUpload | None:
    async with db.get_async_session() as session:
        stmt = _known_upload_stmt(user_id).where(MediaDetails.url == upload_url(user_id, sha256))
        return _known_upload((await session.execute(stmt)).first())


async def get_upload_by_id(user_id: int, media_details_id: int) -> KnownUpload | None:
    """The item with this id if this user uploaded it, whoever owns it now."""
    async with db.get_async_session() as session:
        stmt = _known_upload_stmt(user_id).where(
            and_(
                MediaDetails.id == media_details_id,
                MediaDetails.url.startswith(upload_url(user_id, '')),
            )
        )
        return _known_upload((await session.execute(stmt)).first())


def sync_store_upload(
    upload: NewUpload, *, again: bool, place_file: Callable[[], str | None]
) -> StoreResult:
    """Make the uploaded file an item, or say why the user's earlier one stands.

    `place_file` puts the file at `upload.file_path` and returns its thumbnail's path. It is
    called once the row is this call's alone and before the commit, so of two identical
    uploads only one touches the file, and a file that can't be placed leaves no row.
    """
    try:
        return _store_once(upload, again, place_file)
    except IntegrityError:
        return _store_once(upload, again, place_file)


def _store_once(
    upload: NewUpload, again: bool, place_file: Callable[[], str | None]
) -> StoreResult:
    url = upload_url(upload.user_id, upload.sha256)
    with db.sync_session() as session:
        session.execute(select(MediaDetails.id).where(MediaDetails.url == url).with_for_update())
        known = _known_upload(
            session.execute(
                _known_upload_stmt(upload.user_id).where(MediaDetails.url == url)
            ).first()
        )
        if known is not None:
            if known.is_skipped(again):
                return StoreResult(media=known.media, skip_reason=known.reason)
            if has_playable_file(known.media):
                sync_add_access_bulk([upload.user_id], [known.media.id], session=session)
                return StoreResult(media=known.media, skip_reason=SkipReason.IN_LIBRARY)

        record = TaskRecord(
            task_id=str(uuid.uuid4()),
            task_type=TaskType.MEDIA_CONVERSION,
            status=TaskStatus.COMPLETE,
            status_message=UPLOADED_MESSAGE,
            percent_complete=100,
            title=upload.title,
            channel=upload.channel,
            media_type=upload.media_type,
            download_job_url=url,
            user_id=upload.user_id,
        )
        media = known.media if known else MediaDetails(url=url, media_type=upload.media_type)
        visible_to = {upload.user_id}
        if known and known.is_kept_without_file and media.owner_id is not None:
            visible_to.add(media.owner_id)
        old_thumbnail = media.thumbnail_path
        session.add_all([record, media])
        session.flush()

        media.media_type = upload.media_type
        media.title = upload.title
        media.channel = upload.channel
        media.file_path = upload.file_path
        media.file_size_bytes = upload.file_size_bytes
        media.duration = upload.duration
        media.status = TaskStatus.COMPLETE
        media.downloaded_at = utc_now()
        media.owner_id = upload.user_id
        media.download_task_record_id = record.id
        media.dismissed_media_types = [
            value for value in media.dismissed_media_types if value != upload.media_type.value
        ]
        session.flush()
        sync_add_access_bulk(list(visible_to), [media.id], session=session)

        media.thumbnail_path = place_file() or old_thumbnail
        replaced = old_thumbnail if old_thumbnail != media.thumbnail_path else None
        return StoreResult(media=media, task_id=record.task_id, replaced_thumbnail=replaced)
