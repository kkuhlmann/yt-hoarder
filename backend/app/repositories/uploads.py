"""Uploaded files as media rows: what a user has sent before, and storing what is new.

An upload is one row per user and content, under the address upload_urls.upload_url makes.
"""

import uuid
from collections.abc import Callable
from dataclasses import dataclass, replace
from enum import Enum
from typing import Literal

from sqlalchemy import and_, exists, or_, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session
from sqlmodel import select

from database import db
from models import (
    NO_FILE_MEDIA_TYPES,
    TASK_QUEUE_SEQUENCE,
    MediaAccess,
    MediaDetails,
    MediaType,
    TaskRecord,
    TaskStatus,
    TaskType,
    TranscriptBlock,
    utc_now,
)
from repositories.media_access import sync_add_access_bulk
from repositories.media_details import has_playable_file
from repositories.task_records.statements import mark_downstream_stmt
from upload_urls import upload_url
from ytdlp.files import delete_conversion_staging

UPLOADED_MESSAGE = 'Uploaded'
CONVERSION_QUEUED_MESSAGE = 'Waiting to be converted'
TRANSCRIPT_QUEUED_MESSAGE = 'Waiting for transcript generation...'
CONVERTING_MESSAGE = 'Converting...'
CANCELLED_MESSAGE = 'Cancelled by user'
UPLOAD_GONE_MESSAGE = 'The uploaded file is gone. Send the file again.'
CONVERSION_BROKE_OFF_MESSAGE = 'The conversion stopped unexpectedly. Send the file again.'

_UNSUCCESSFUL_STATUSES = (TaskStatus.FAILED, TaskStatus.CANCELLED)
_CONVERTING_STATUSES = (TaskStatus.QUEUED, TaskStatus.IN_PROGRESS)

TranscriptStatus = Literal['queued', 'running', 'complete', 'failed', 'cancelled']


class SkipReason(str, Enum):
    IN_LIBRARY = 'in_library'
    DELETED = 'deleted'
    IN_PROGRESS = 'in_progress'


@dataclass(frozen=True)
class KnownUpload:
    """A row of this user's upload, and whether they can still see it."""

    media: MediaDetails
    has_access: bool
    task: TaskRecord | None = None

    @property
    def message(self) -> str | None:
        return self.task.status_message if self.task else None

    @property
    def reason(self) -> SkipReason | None:
        """Why the same file is not stored again; None if nothing came of the earlier one."""
        if self.task is not None and self.task.status in _CONVERTING_STATUSES:
            return SkipReason.IN_PROGRESS
        if self.media.status in _UNSUCCESSFUL_STATUSES:
            return None
        if self.media.status == TaskStatus.DELETED:
            return SkipReason.DELETED
        if self.media.status != TaskStatus.COMPLETE:
            return None if self.unsuccessful_status else SkipReason.IN_PROGRESS
        if self.media.media_type in NO_FILE_MEDIA_TYPES or not self.has_access:
            return SkipReason.DELETED
        return SkipReason.IN_LIBRARY

    @property
    def unsuccessful_status(self) -> TaskStatus | None:
        """How the last upload of the file ended, if it came to nothing.

        The task is asked first: an item that was there before keeps its own status.
        """
        for status in (self.task.status if self.task else None, self.media.status):
            if status in _UNSUCCESSFUL_STATUSES:
                return status
        return None

    def is_skipped(self, again: bool) -> bool:
        return self.reason is not None and not (again and self.reason == SkipReason.DELETED)

    @property
    def is_kept_without_file(self) -> bool:
        return _is_kept_without_file(self.media)


def _is_kept_without_file(media: MediaDetails) -> bool:
    return media.status == TaskStatus.COMPLETE and media.media_type in NO_FILE_MEDIA_TYPES


@dataclass(frozen=True)
class UploadedItem:
    user_id: int
    url: str
    media_type: MediaType
    title: str
    channel: str | None


@dataclass(frozen=True)
class NewUpload(UploadedItem):
    file_path: str
    file_size_bytes: int
    duration: float | None


@dataclass(frozen=True)
class StoreResult:
    media: MediaDetails
    task: TaskRecord | None = None
    skip_reason: SkipReason | None = None
    replaced_thumbnail: str | None = None
    transcript: TaskRecord | None = None

    @property
    def task_id(self) -> str | None:
        return self.task.task_id if self.task else None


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
    return select(MediaDetails, has_access, TaskRecord).outerjoin(
        TaskRecord, TaskRecord.id == MediaDetails.download_task_record_id
    )


def _known_upload(row) -> KnownUpload | None:
    if row is None:
        return None
    media, has_access, task = row
    return KnownUpload(media=media, has_access=bool(has_access), task=task)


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


def _transcript_state_stmt(media_details_id: int):
    has_blocks = exists().where(TranscriptBlock.media_details_id == media_details_id)
    return (
        select(TaskRecord.status, has_blocks)
        .select_from(MediaDetails)
        .outerjoin(TaskRecord, TaskRecord.id == MediaDetails.transcript_task_record_id)
        .where(MediaDetails.id == media_details_id)
    )


def _transcript_status(task_status: TaskStatus | None, has_blocks: bool) -> TranscriptStatus | None:
    if task_status in (TaskStatus.QUEUED, TaskStatus.RETRY):
        return 'queued'
    if task_status in (TaskStatus.IN_PROGRESS, TaskStatus.POSTPROCESSING):
        return 'running'
    if has_blocks or task_status == TaskStatus.COMPLETE:
        return 'complete'
    if task_status in (TaskStatus.FAILED, TaskStatus.UPSTREAM_FAILED):
        return 'failed'
    if task_status == TaskStatus.CANCELLED:
        return 'cancelled'
    return None


async def get_transcript_status(media_details_id: int) -> TranscriptStatus | None:
    async with db.get_async_session() as session:
        row = (await session.execute(_transcript_state_stmt(media_details_id))).one()
        return _transcript_status(*row)


def _queue_transcript(
    session: Session,
    media: MediaDetails,
    user_id: int,
    priority: int,
    upstream_task_ids: list[str] | None = None,
) -> TaskRecord | None:
    row = session.execute(_transcript_state_stmt(media.id)).one()
    if _transcript_status(*row) in ('queued', 'running', 'complete'):
        return None
    record = TaskRecord(
        task_id=str(uuid.uuid4()),
        task_type=TaskType.TRANSCRIPT_GENERATION,
        status=TaskStatus.QUEUED,
        status_message=TRANSCRIPT_QUEUED_MESSAGE,
        title=media.title or '',
        channel=media.channel,
        media_type=media.media_type,
        user_id=user_id,
        priority=priority,
        queue_sequence=session.scalar(select(TASK_QUEUE_SEQUENCE.next_value())),
        upstream_task_ids=upstream_task_ids,
    )
    session.add(record)
    session.flush()
    media.transcript_task_record_id = record.id
    return record


def sync_store_upload(
    upload: NewUpload,
    *,
    again: bool,
    place_file: Callable[[], str | None],
    transcript_priority: int | None = None,
) -> StoreResult:
    """Make the uploaded file an item, or say why the user's earlier one stands.

    `place_file` puts the file at `upload.file_path` and returns its thumbnail's path. It is
    called once the row is this call's alone and before the commit, so of two identical
    uploads only one touches the file, and a file that can't be placed leaves no row.
    """
    try:
        return _store_once(upload, again, place_file, transcript_priority)
    except IntegrityError:
        return _store_once(upload, again, place_file, transcript_priority)


def _store_once(
    upload: NewUpload,
    again: bool,
    place_file: Callable[[], str | None],
    transcript_priority: int | None,
) -> StoreResult:
    with db.sync_session() as session:
        known, standing = _lock_known_upload(session, upload, again)
        if standing is not None:
            return standing
        record = _new_record(upload)
        media = known.media if known else MediaDetails(url=upload.url, media_type=upload.media_type)
        session.add_all([record, media])
        session.flush()
        result = _make_item(session, media, record, upload, place_file)
        if transcript_priority is None:
            return result
        transcript = _queue_transcript(session, media, upload.user_id, transcript_priority)
        return replace(result, transcript=transcript)


def _lock_known_upload(
    session: Session, upload: UploadedItem, again: bool
) -> tuple[KnownUpload | None, StoreResult | None]:
    """The user's earlier upload of the file, and the result if it stands as it is."""
    session.execute(select(MediaDetails.id).where(MediaDetails.url == upload.url).with_for_update())
    known = _known_upload(
        session.execute(
            _known_upload_stmt(upload.user_id).where(MediaDetails.url == upload.url)
        ).first()
    )
    if known is None:
        return None, None
    if known.is_skipped(again):
        return known, StoreResult(media=known.media, skip_reason=known.reason)
    if has_playable_file(known.media):
        sync_add_access_bulk([upload.user_id], [known.media.id], session=session)
        return known, StoreResult(media=known.media, skip_reason=SkipReason.IN_LIBRARY)
    return known, None


def _new_record(upload: UploadedItem, **fields) -> TaskRecord:
    return TaskRecord(
        task_id=str(uuid.uuid4()),
        task_type=TaskType.MEDIA_CONVERSION,
        title=upload.title,
        channel=upload.channel,
        media_type=upload.media_type,
        download_job_url=upload.url,
        user_id=upload.user_id,
        **fields,
    )


def _make_item(
    session: Session,
    media: MediaDetails,
    record: TaskRecord,
    upload: NewUpload,
    place_file: Callable[[], str | None],
) -> StoreResult:
    visible_to = {upload.user_id}
    if _is_kept_without_file(media) and media.owner_id is not None:
        visible_to.add(media.owner_id)
    old_thumbnail = media.thumbnail_path

    record.status = TaskStatus.COMPLETE
    record.status_message = UPLOADED_MESSAGE
    record.percent_complete = 100
    record.updated_at = utc_now()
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
    return StoreResult(media=media, task=record, replaced_thumbnail=replaced)


def sync_queue_conversion(
    upload: UploadedItem,
    *,
    again: bool,
    priority: int,
    keep_source: Callable[[str], None],
    transcript: bool = False,
) -> StoreResult:
    """Make a row and a QUEUED task for a file that has to be converted first, or say why the
    user's earlier upload of it stands.

    `keep_source` gets the task_id and puts the file where the conversion finds it. It is
    called before the commit, so there is never a task without its file.

    An item that is there already (deleted, or kept without its file) only gets the links to
    the tasks until the conversion has succeeded.
    """
    try:
        return _queue_once(upload, again, priority, keep_source, transcript)
    except IntegrityError:
        return _queue_once(upload, again, priority, keep_source, transcript)


def _queue_once(
    upload: UploadedItem,
    again: bool,
    priority: int,
    keep_source: Callable[[str], None],
    transcript: bool,
) -> StoreResult:
    with db.sync_session() as session:
        known, standing = _lock_known_upload(session, upload, again)
        if standing is not None:
            return standing
        _release_cancelled_slot(session, upload)
        record = _new_record(
            upload,
            status=TaskStatus.QUEUED,
            status_message=CONVERSION_QUEUED_MESSAGE,
            priority=priority,
            queue_sequence=session.scalar(select(TASK_QUEUE_SEQUENCE.next_value())),
        )
        media = known.media if known else MediaDetails(url=upload.url, media_type=upload.media_type)
        session.add_all([record, media])
        session.flush()

        if media.status not in (TaskStatus.COMPLETE, TaskStatus.DELETED):
            media.status = TaskStatus.QUEUED
            media.media_type = upload.media_type
            media.title = upload.title
            media.channel = upload.channel
            media.owner_id = upload.user_id
            sync_add_access_bulk([upload.user_id], [media.id], session=session)
        media.download_task_record_id = record.id
        session.flush()
        transcript_record = (
            _queue_transcript(session, media, upload.user_id, priority, [record.task_id])
            if transcript
            else None
        )
        keep_source(record.task_id)
        return StoreResult(media=media, task=record, transcript=transcript_record)


def _release_cancelled_slot(session: Session, upload: UploadedItem) -> None:
    """ix_task_records_active_unique counts CANCELLED as active, so a cancelled conversion
    would refuse the next one of the same file."""
    session.execute(
        update(TaskRecord)
        .where(
            and_(
                TaskRecord.task_type == TaskType.MEDIA_CONVERSION,
                TaskRecord.download_job_url == upload.url,
                TaskRecord.status == TaskStatus.CANCELLED,
            )
        )
        .values(status=TaskStatus.DELETED, deleted_at=utc_now(), updated_at=utc_now())
    )


def _lock_conversion(
    session: Session, task_id: str
) -> tuple[MediaDetails | None, TaskRecord | None]:
    """The item and the task of a conversion; the task is None once it has ended.

    Locked in the order in which an upload locks them, so the two can't deadlock.
    """
    media = session.execute(
        select(MediaDetails)
        .join(TaskRecord, TaskRecord.id == MediaDetails.download_task_record_id)
        .where(TaskRecord.task_id == task_id)
        .with_for_update(of=MediaDetails)
    ).scalar_one_or_none()
    record = session.execute(
        select(TaskRecord).where(TaskRecord.task_id == task_id).with_for_update()
    ).scalar_one_or_none()
    running = record is not None and record.status in _CONVERTING_STATUSES
    return media, record if running else None


def sync_start_conversion(task_id: str) -> bool:
    """Mark a conversion as running; False if it was cancelled before."""
    with db.sync_session() as session:
        media, record = _lock_conversion(session, task_id)
        if record is None:
            return False
        record.status = TaskStatus.IN_PROGRESS
        record.status_message = CONVERTING_MESSAGE
        record.percent_complete = 0
        record.updated_at = utc_now()
        if media is not None and media.status == TaskStatus.QUEUED:
            media.status = TaskStatus.IN_PROGRESS
        return True


def sync_get_conversion(task_id: str) -> TaskRecord | None:
    """The task of a conversion, as long as it has not ended and its item still exists."""
    with db.sync_session() as session:
        stmt = (
            select(TaskRecord)
            .join(MediaDetails, MediaDetails.download_task_record_id == TaskRecord.id)
            .where(and_(TaskRecord.task_id == task_id, TaskRecord.status.in_(_CONVERTING_STATUSES)))
        )
        return session.execute(stmt).scalar_one_or_none()


def sync_get_running_conversion_ids() -> set[str]:
    with db.sync_session() as session:
        stmt = select(TaskRecord.task_id).where(
            and_(
                TaskRecord.task_type == TaskType.MEDIA_CONVERSION,
                TaskRecord.status.in_(_CONVERTING_STATUSES),
            )
        )
        return set(session.execute(stmt).scalars())


def sync_finish_conversion(
    task_id: str, upload: NewUpload, *, place_file: Callable[[], str | None]
) -> StoreResult | None:
    """Make the converted file an item, as sync_store_upload does with one that needs no
    conversion. None, and nothing is placed, if the conversion was cancelled or its item is gone.
    """
    with db.sync_session() as session:
        media, record = _lock_conversion(session, task_id)
        if media is None or record is None:
            return None
        return _make_item(session, media, record, upload, place_file)


def _end_downstream_stmt(conversion_status: TaskStatus):
    if conversion_status == TaskStatus.CANCELLED:
        return mark_downstream_stmt(
            TaskStatus.CANCELLED, 'Cancelled due to upstream task cancellation'
        )
    return mark_downstream_stmt(TaskStatus.UPSTREAM_FAILED)


def sync_end_conversion(
    task_id: str, status: TaskStatus, message: str, error_code: str | None = None
) -> bool:
    """End a conversion that came to nothing, and delete what it staged.

    An item made for it ends with the same status; one that was there before stays as it is.
    One that has ended already keeps its end.

    Returns:
        Whether this call ended it.
    """
    with db.sync_session() as session:
        media, record = _lock_conversion(session, task_id)
        if record is not None:
            record.status = status
            record.status_message = message
            record.error_code = error_code
            record.updated_at = utc_now()
            if media is not None and media.status in _CONVERTING_STATUSES:
                media.status = status
            session.execute(_end_downstream_stmt(status), {'upstream_tid': task_id})
    delete_conversion_staging(task_id)
    return record is not None


def sync_unlink_unsuccessful_conversion(media_details_id: int) -> None:
    with db.sync_session() as session:
        unsuccessful = select(TaskRecord.id).where(TaskRecord.status.in_(_UNSUCCESSFUL_STATUSES))
        session.execute(
            update(MediaDetails)
            .where(
                and_(
                    MediaDetails.id == media_details_id,
                    MediaDetails.download_task_record_id.in_(unsuccessful),
                )
            )
            .values(download_task_record_id=None)
        )
