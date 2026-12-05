"""Downloading a transcript-only item reuses its transcript instead of transcribing again.

The transcript-only row only steps aside once the downloaded row has blocks of its own
(`_supersedes`), so the download job copies them over, embeddings included, and ends the
chained transcript job rather than letting it redo the work.
"""

import contextlib
from unittest.mock import MagicMock, patch

import pytest
from sqlalchemy import text

from database import db
from models import MediaDetails, MediaType, TaskRecord, TaskStatus, TaskType, TranscriptBlock
from orchestrator import JobContext
from repositories import task_records
from repositories import transcript_blocks as tb_repo
from schemas import DownloadJobDTO, MediaDetailsDTO

URL = 'https://www.youtube.com/watch?v=adoptTr0001'
DOWNLOAD_TASK_ID = 'adopt-download'
VECTOR = '[' + ','.join(['0.5'] * 384) + ']'


@pytest.fixture
def rows(clean_database, pgvector_schema):
    """A transcript-only row with three blocks (two embedded) and a fresh VIDEO row."""
    session = db.get_sync_session()
    try:
        transcript_only = MediaDetails(url=URL, media_type=MediaType.TRANSCRIPT, title='T')
        video = MediaDetails(url=URL, media_type=MediaType.VIDEO, title='T')
        session.add_all([transcript_only, video])
        session.flush()
        blocks = [
            TranscriptBlock(
                media_details_id=transcript_only.id,
                start_time=float(i),
                end_time=float(i + 1),
                text=f'passage {i}',
                transcript_model='captions',
            )
            for i in range(3)
        ]
        session.add_all(blocks)
        session.flush()
        for block in blocks[:2]:
            session.execute(
                text(
                    'INSERT INTO transcript_embeddings (transcript_block_id, embedding) '
                    'VALUES (:id, :emb)'
                ),
                {'id': block.id, 'emb': VECTOR},
            )
        session.commit()
        return transcript_only.id, video.id
    finally:
        session.close()


def _blocks(media_details_id: int) -> list[tuple]:
    with db.sync_session() as session:
        return session.execute(
            text(
                'SELECT b.start_time, b.text, e.embedding IS NOT NULL '
                'FROM transcript_blocks b '
                'LEFT JOIN transcript_embeddings e ON e.transcript_block_id = b.id '
                'WHERE b.media_details_id = :id ORDER BY b.start_time'
            ),
            {'id': media_details_id},
        ).all()


def test_copies_blocks_and_embeddings_onto_the_download(rows):
    source_id, video_id = rows

    assert tb_repo.sync_adopt_transcript_only_blocks(video_id, URL) == 3

    assert _blocks(video_id) == _blocks(source_id)
    assert [embedded for *_, embedded in _blocks(video_id)] == [True, True, False]


def test_leaves_a_row_that_has_a_transcript_alone(rows):
    _, video_id = rows
    tb_repo.sync_adopt_transcript_only_blocks(video_id, URL)

    assert tb_repo.sync_adopt_transcript_only_blocks(video_id, URL) == 0
    assert len(_blocks(video_id)) == 3


def test_nothing_to_copy_without_a_transcript_only_row(clean_database, pgvector_schema):
    session = db.get_sync_session()
    try:
        video = MediaDetails(url=URL, media_type=MediaType.VIDEO, title='T')
        session.add(video)
        session.commit()
        video_id = video.id
    finally:
        session.close()

    assert tb_repo.sync_adopt_transcript_only_blocks(video_id, URL) == 0


# ---------------------------------------------------------------- the download job


@pytest.fixture
def chain(rows):
    for task_id, task_type in (
        (f'{DOWNLOAD_TASK_ID}-tr', TaskType.TRANSCRIPT_GENERATION),
        (f'{DOWNLOAD_TASK_ID}-spr', TaskType.SPRITE_GENERATION),
    ):
        task_records.sync_insert_task(
            TaskRecord(
                task_id=task_id,
                task_type=task_type,
                status=TaskStatus.QUEUED,
                upstream_task_ids=[DOWNLOAD_TASK_ID],
                download_job_url=URL,
                media_type=MediaType.VIDEO,
            )
        )
    return rows


def _run(video_id: int, **patches) -> JobContext:
    from tasks.downloads import run_download_job

    md = MediaDetailsDTO(id=video_id, url=URL, media_type=MediaType.VIDEO, title='T')
    dto = DownloadJobDTO(
        url=URL, media_type=MediaType.VIDEO, media_details=md, generate_transcript=True
    )
    ydl = MagicMock()
    ydl.__enter__.return_value.extract_info.return_value = {}
    defaults = {
        '_resolve_live_media_details': lambda d: d,
        '_check_repeat_download': lambda d: False,
        '_determine_download_subdirectory': lambda d: ('', False),
        '_build_download_options': MagicMock(return_value={'outtmpl': 'x'}),
        '_check_file_exists_on_disk': lambda d, o: (None, False),
        '_check_storage_quota': lambda d: None,
        '_rate_limit_sleep': lambda *a: None,
        'cookie_session': lambda **k: contextlib.nullcontext(None),
        'YoutubeDL': MagicMock(return_value=ydl),
        'is_video_ready_for_download': lambda info: (True, None),
        '_download_with_fallback': lambda *a, **k: None,
        '_post_download_update': lambda d, i: {},
        **patches,
    }
    ctx = JobContext(task_id=DOWNLOAD_TASK_ID, user_id=1)
    with contextlib.ExitStack() as stack:
        for name, value in defaults.items():
            stack.enter_context(patch(f'tasks.downloads.{name}', value))
        run_download_job(ctx, dto.model_dump(mode='json'))
    return ctx


def _statuses() -> dict[str, TaskRecord]:
    return {
        suffix: task_records.sync_get_task_by_task_id(f'{DOWNLOAD_TASK_ID}-{suffix}')
        for suffix in ('tr', 'spr')
    }


def test_a_download_adopts_the_transcript_and_skips_its_transcript_job(chain):
    _, video_id = chain

    ctx = _run(video_id)

    assert len(_blocks(video_id)) == 3
    assert ctx.skip_downstream
    records = _statuses()
    assert records['tr'].status == TaskStatus.SKIPPED
    assert records['tr'].status_message == 'Skipped - transcript already exists'
    assert records['spr'].status == TaskStatus.QUEUED


def test_a_file_already_on_disk_adopts_it_too(chain):
    _, video_id = chain

    _run(
        video_id,
        _check_file_exists_on_disk=lambda d, o: ('/tmp/x.mp4', False),
        _handle_file_already_exists=lambda *a: {},
    )

    assert len(_blocks(video_id)) == 3
    assert _statuses()['tr'].status == TaskStatus.SKIPPED


def test_a_failed_copy_never_fails_the_download(chain):
    _, video_id = chain

    with patch.object(tb_repo, 'sync_adopt_transcript_only_blocks', side_effect=RuntimeError):
        ctx = _run(video_id)

    assert not ctx.skip_downstream, 'the transcript job must still run'
    assert _statuses()['tr'].status == TaskStatus.QUEUED
