"""Changing an item's type in place, for the routes that act on the item itself.

Downloads and subscriptions decide on an upgrade in populate (see
tasks.media._take_in_place_row). These are the item's own controls: indexing a stream-only
item, cancelling that, and the downgrades the delete choices make.
"""

import asyncio

from fastapi import HTTPException, status

from logger import logger
from models import MediaDetails, MediaType, TaskStatus, utc_now
from orchestrator import orch
from repositories import media_access as ma_repo
from repositories import media_details as md_repo
from repositories import task_records as tr_repo
from repositories import transcript_blocks as tb_repo
from tasks.media import IN_PLACE_BUSY_MESSAGE, start_in_place_chain
from upload_urls import is_upload_url

ALREADY_INDEXED_MESSAGE = 'Already indexed: the transcript is in your Transcripts view'
BEING_INDEXED_MESSAGE = 'Someone else is indexing this video; it replaces this entry when done'
NOT_IN_LIBRARY_MESSAGE = 'This item is still being added, or was deleted; it has nothing to index'
TRANSCRIPT_SLOT_HELD_MESSAGE = (
    "Another task holds this video's transcript. Retry or delete it in the Tasks tab."
)


async def _linked_transcript_records(media: MediaDetails) -> list:
    """The item's linked records that belong to indexing it in place."""
    records = []
    for record_id in (media.download_task_record_id, media.transcript_task_record_id):
        record = await tr_repo.get_task_by_id(record_id) if record_id else None
        if record is not None and record.media_type == MediaType.TRANSCRIPT:
            records.append(record)
    return records


async def index_stream_in_place(media: MediaDetails, user_id: int) -> dict:
    """Generate transcript on a stream-only item: it becomes transcript-only in place.

    A transcript-only row of the URL that is done or on its way already is the transcript,
    so the item's owner is given that instead. A previous attempt that was cancelled still
    holds the URL's slot; this request is its owner asking again, so it is let go.
    """
    if media.status != TaskStatus.COMPLETE:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={'message': NOT_IN_LIBRARY_MESSAGE},
        )
    existing = await md_repo.get_media_details_by_url_and_media_type(
        media.url, MediaType.TRANSCRIPT.value
    )
    if existing is not None and (
        existing.status == TaskStatus.COMPLETE or await md_repo.is_busy(existing.id)
    ):
        if media.owner_id is not None:
            await ma_repo.add_access(media.owner_id, existing.id)
        done = existing.status == TaskStatus.COMPLETE
        return {
            'status': None,
            'media_details_id': existing.id,
            'message': ALREADY_INDEXED_MESSAGE if done else BEING_INDEXED_MESSAGE,
        }

    if await md_repo.is_busy(media.id):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT, detail={'message': IN_PLACE_BUSY_MESSAGE}
        )

    for record in await _linked_transcript_records(media):
        if record.status == TaskStatus.CANCELLED:
            await tr_repo.update_one(
                record.task_id, {'status': TaskStatus.DELETED, 'deleted_at': utc_now()}
            )

    result = await asyncio.to_thread(start_in_place_chain, media, MediaType.TRANSCRIPT, user_id)
    transcript_task_id = result.get('transcript_task_id')
    if not result.get('download_queued') or not transcript_task_id:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT, detail={'message': TRANSCRIPT_SLOT_HELD_MESSAGE}
        )
    return {'task': transcript_task_id, 'status': TaskStatus.QUEUED.value}


async def cancel_stream_indexing(media: MediaDetails) -> dict:
    """Stop the transcript work linked to a stream-only item. The item stays as it was.

    That is its in-place indexing, both halves of it, or the transcript chained after a
    download changing it into audio or video, whose download carries on. The links to the
    cancelled records stay, so its transcript cell shows the cancel and the next Generate
    starts over.
    """
    linked = []
    if media.download_task_record_id:
        download = await tr_repo.get_task_by_id(media.download_task_record_id)
        if download is not None and download.media_type == MediaType.TRANSCRIPT:
            linked.append(download)
    if media.transcript_task_record_id:
        transcript = await tr_repo.get_task_by_id(media.transcript_task_record_id)
        if transcript is not None:
            linked.append(transcript)
    running = [record for record in linked if record.status in md_repo.IN_PLACE_RUNNING_STATUSES]
    for record in running:
        await orch.cancel(record.task_id)
    downstream_cancelled = 0
    if running:
        result = await tr_repo.bulk_cancel_tasks([record.task_id for record in running])
        downstream_cancelled = result['downstream_cancelled']
    blocks_deleted = await tb_repo.delete_transcript_block_by_media_details_id(media.id)
    logger.info(
        f'Cancelled indexing stream-only media {media.id}: {len(running)} task(s), '
        f'{blocks_deleted} partial block(s)'
    )
    return {
        'blocks_deleted': blocks_deleted,
        'task_cancelled': bool(running),
        'downstream_tasks_cancelled': downstream_cancelled,
    }


_DOWNGRADES = {
    MediaType.AUDIO: (MediaType.TRANSCRIPT, MediaType.STREAM),
    MediaType.VIDEO: (MediaType.TRANSCRIPT, MediaType.STREAM),
    MediaType.TRANSCRIPT: (MediaType.STREAM,),
}
BUSY_DOWNGRADE_MESSAGE = (
    'A task is still working on this item. Wait for it, or cancel it in the Tasks tab.'
)


async def downgrade_target(media: MediaDetails, keep: MediaType) -> MediaType | None:
    """The type `media` becomes when its owner deletes it keeping `keep`, or None when that
    keeps all it is. Keeping the transcript of an item that has none keeps it for streaming,
    except for an upload, which has nothing to stream."""
    target = keep
    if target == MediaType.TRANSCRIPT and not await tb_repo.has_transcript_blocks(media.id):
        target = MediaType.STREAM
    if target == MediaType.STREAM and is_upload_url(media.url):
        return None
    return target if target in _DOWNGRADES.get(media.media_type, ()) else None


async def downgrade(media: MediaDetails, target: MediaType) -> int:
    """Turn the item into `target` in place for everyone who has it; returns its id after.

    That id is another row's when one of `target` already existed and the item merged
    into it. Refused while a task is still running on the item, whose next write would land
    on a row that is no longer what it downloaded or transcribed.
    """
    if await md_repo.is_busy(media.id):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT, detail={'message': BUSY_DOWNGRADE_MESSAGE}
        )
    try:
        survivor = await asyncio.to_thread(md_repo.sync_downgrade_media, media.id, target)
    except md_repo.DowngradeBlocked as e:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT, detail={'message': BUSY_DOWNGRADE_MESSAGE}
        ) from e
    logger.info(
        f'Downgraded media {media.id} from {media.media_type.value} to {target.value} '
        f'(now media {survivor})'
    )
    return survivor if survivor is not None else media.id
