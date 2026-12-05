from sqlalchemy import and_, delete, func, text
from sqlmodel import select

from database import db
from logger import logger
from models import MediaDetails, MediaType, TranscriptBlock

# --- Async functions for FastAPI ---


async def delete_transcript_block_by_media_details_id(media_details_id: int) -> int:
    """Delete all transcript blocks for a given media_details_id."""
    async with db.get_async_session() as session:
        stmt = delete(TranscriptBlock).where(TranscriptBlock.media_details_id == media_details_id)
        result = await session.execute(stmt)
        deleted_count = result.rowcount
        await session.commit()
        logger.debug(
            f'Deleted {deleted_count} transcript blocks for media_details.id: {media_details_id}'
        )
        return deleted_count


async def has_transcript_blocks(media_details_id: int) -> bool:
    async with db.get_async_session() as session:
        stmt = (
            select(TranscriptBlock.id)
            .where(TranscriptBlock.media_details_id == media_details_id)
            .limit(1)
        )
        result = await session.execute(stmt)
        return result.scalar_one_or_none() is not None


async def get_blocks_in_window(
    media_details_id: int, start: float, end: float | None, limit: int
) -> list[TranscriptBlock]:
    """Blocks of one media from the moment `start` up to `end`, in playback order.

    The window opens on the latest block that starts by `start` and still covers it,
    or on the first block after `start` when none does. Only start times place it:
    rows written before the aggregator partitioned the timeline overrun their
    successor by a cue or more, so matching `end_time > start` would also return the
    block before a cursor sitting on a block's start, and paging by those starts
    would repeat that block on every page.

    `end=None` reads to the end of the transcript. Access is the caller's to check.
    """
    anchor = (
        select(func.max(TranscriptBlock.start_time))
        .where(
            TranscriptBlock.media_details_id == media_details_id,
            TranscriptBlock.start_time <= start,
            TranscriptBlock.end_time > start,
        )
        .scalar_subquery()
    )
    conditions = [
        TranscriptBlock.media_details_id == media_details_id,
        TranscriptBlock.start_time >= func.coalesce(anchor, start),
    ]
    if end is not None:
        conditions.append(TranscriptBlock.start_time < end)
    async with db.get_async_session() as session:
        stmt = (
            select(TranscriptBlock)
            .where(and_(*conditions))
            .order_by(TranscriptBlock.start_time, TranscriptBlock.id)
            .limit(limit)
        )
        result = await session.execute(stmt)
        return list(result.scalars().all())


async def get_next_block_start(media_details_id: int, after: float) -> float | None:
    """When the first block starting after `after` begins, or None at the end."""
    async with db.get_async_session() as session:
        stmt = select(func.min(TranscriptBlock.start_time)).where(
            TranscriptBlock.media_details_id == media_details_id,
            TranscriptBlock.start_time > after,
        )
        result = await session.execute(stmt)
        return result.scalar_one_or_none()


async def get_all_blocks(media_details_id: int) -> list[TranscriptBlock]:
    """Every block of one media, in playback order. Access is the caller's to check."""
    async with db.get_async_session() as session:
        stmt = (
            select(TranscriptBlock)
            .where(TranscriptBlock.media_details_id == media_details_id)
            .order_by(TranscriptBlock.start_time, TranscriptBlock.id)
        )
        result = await session.execute(stmt)
        return list(result.scalars().all())


# --- Sync functions (job bodies run in lane threads / the ML child) ---


def sync_delete_transcript_block_by_media_details_id(media_details_id: int) -> int:
    """Sync version: Delete all transcript blocks for a given media_details_id.

    Embeddings are cleaned up automatically via ON DELETE CASCADE on the
    transcript_embeddings foreign key.
    """
    with db.sync_session() as session:
        del_stmt = delete(TranscriptBlock).where(
            TranscriptBlock.media_details_id == media_details_id
        )
        result = session.execute(del_stmt)
        deleted_count = result.rowcount
        logger.debug(
            f'Deleted {deleted_count} transcript blocks (+ cascaded embeddings) '
            f'for media_details.id: {media_details_id}'
        )
        return deleted_count


def sync_has_transcript_blocks(media_details_id: int) -> bool:
    """Check if any transcript blocks exist for this media.

    More efficient than fetching all blocks - uses LIMIT 1 query.
    """
    if not media_details_id:
        return False
    with db.sync_session() as session:
        stmt = (
            select(TranscriptBlock.id)
            .where(TranscriptBlock.media_details_id == media_details_id)
            .limit(1)
        )
        result = session.execute(stmt)
        return result.scalar_one_or_none() is not None


def sync_replace_transcript_blocks_with_embeddings(
    media_details_id: int,
    blocks: list[TranscriptBlock],
    embeddings_data: list[dict],
) -> list[int]:
    """Atomically replace transcript blocks and embeddings for a media item.

    Performs delete-old → insert-blocks → insert-embeddings in a single
    session/transaction so the operation either fully succeeds or fully rolls back.

    Args:
        media_details_id: The media_details ID whose blocks are being replaced.
        blocks: New TranscriptBlock instances to insert (without IDs yet).
        embeddings_data: List of dicts with 'embedding' key (pgvector string).
            Must be same length and order as blocks.

    Returns:
        List of inserted block IDs.
    """
    with db.sync_session() as session:
        # 1. Delete existing blocks (embeddings cascade automatically)
        del_stmt = delete(TranscriptBlock).where(
            TranscriptBlock.media_details_id == media_details_id
        )
        result = session.execute(del_stmt)
        deleted_count = result.rowcount
        logger.debug(
            f'Deleted {deleted_count} old transcript blocks for media_details.id: {media_details_id}'
        )

        if not blocks:
            return []

        # 2. Insert new blocks and flush to populate IDs
        session.add_all(blocks)
        session.flush()
        inserted_ids = [block.id for block in blocks]

        # 3. Batch-insert embeddings via executemany
        if embeddings_data:
            embedding_rows = [
                {'id': block_id, 'emb': emb_data['embedding']}
                for block_id, emb_data in zip(inserted_ids, embeddings_data, strict=False)
            ]
            session.execute(
                text(
                    'INSERT INTO transcript_embeddings (transcript_block_id, embedding) '
                    'VALUES (:id, :emb)'
                ),
                embedding_rows,
            )

        logger.info(
            f'Inserted {len(inserted_ids)} transcript blocks and embeddings '
            f'for media_details.id: {media_details_id}'
        )
        return inserted_ids


def sync_adopt_transcript_only_blocks(media_details_id: int, url: str) -> int:
    """Copy the transcript of the URL's transcript-only row onto a downloaded row.

    Downloading a transcript-only item must not transcribe it again, yet the transcript-only
    row only steps aside once the downloaded row has blocks of its own (`_supersedes`), so
    they are copied, embeddings included. A row that already has blocks is left alone.

    Returns:
        Number of blocks copied (0 when there was nothing to copy or no need)
    """
    if not media_details_id or sync_has_transcript_blocks(media_details_id):
        return 0
    with db.sync_session() as session:
        source_id = session.execute(
            select(MediaDetails.id)
            .where(
                MediaDetails.url == url,
                MediaDetails.media_type == MediaType.TRANSCRIPT,
                MediaDetails.id != media_details_id,
                select(TranscriptBlock.id)
                .where(TranscriptBlock.media_details_id == MediaDetails.id)
                .exists(),
            )
            .limit(1)
        ).scalar_one_or_none()
        if source_id is None:
            return 0
        # New ids are drawn up front so each embedding can follow its block; all three
        # steps are one statement, so the foreign key is checked once both rows exist.
        copied = session.execute(
            text("""
                WITH src AS (
                    SELECT id AS old_id,
                           nextval(pg_get_serial_sequence('transcript_blocks', 'id')) AS new_id,
                           start_time, end_time, text, transcript_model, embedding_model
                    FROM transcript_blocks
                    WHERE media_details_id = :source_id
                ),
                blocks AS (
                    INSERT INTO transcript_blocks (
                        id, start_time, end_time, text, transcript_model, embedding_model,
                        media_details_id
                    )
                    SELECT new_id, start_time, end_time, text, transcript_model,
                           embedding_model, :target_id
                    FROM src
                    RETURNING id
                ),
                embeddings AS (
                    INSERT INTO transcript_embeddings (transcript_block_id, embedding)
                    SELECT src.new_id, e.embedding
                    FROM src JOIN transcript_embeddings e ON e.transcript_block_id = src.old_id
                )
                SELECT count(*) FROM blocks
            """),
            {'source_id': source_id, 'target_id': media_details_id},
        ).scalar_one()
    logger.info(
        f'Copied {copied} transcript blocks from transcript-only media_details.id {source_id} '
        f'to media_details.id {media_details_id}'
    )
    return copied
