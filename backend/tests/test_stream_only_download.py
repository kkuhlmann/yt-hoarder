"""A stream-only item ends inside populate: no download job, a COMPLETE record and row,
a kept thumbnail when one can be fetched, and the cooperative cancel still respected.
"""

import os
from datetime import UTC, datetime

import pytest
from sqlmodel import select

from config import settings
from database import db
from models import (
    DownloadJob,
    MediaDetails,
    MediaType,
    TaskRecord,
    TaskStatus,
    TaskType,
    User,
)
from orchestrator import JobContext, SkipJob
from repositories import task_records as tr_repo
from schemas import DownloadJobDTO
from serializers import media_details_to_dto, serialize_download_job
from tasks import downloads
from tasks import media as media_tasks
from ytdlp.files import kept_thumbnail_path

URL = 'https://www.youtube.com/watch?v=streamOnly1'
PLACEHOLDER = 'placeholder-task'


@pytest.fixture
def thumbnails(monkeypatch, tmp_path):
    """Records each fetch; writes a file unless `fail` is set."""
    monkeypatch.setattr(settings.storage, 'audio_path', str(tmp_path))
    state = {'fetched': [], 'fail': False}

    def fake_save_thumbnail(image_url, dest):
        state['fetched'].append(image_url)
        if state['fail']:
            return None
        os.makedirs(os.path.dirname(dest), exist_ok=True)
        with open(dest, 'wb') as f:
            f.write(b'jpg')
        return dest

    monkeypatch.setattr(media_tasks, 'save_thumbnail', fake_save_thumbnail)
    return state


@pytest.fixture
def published(monkeypatch):
    events = []
    monkeypatch.setattr(
        media_tasks,
        'publish_status_change',
        lambda task_id, status, message='', **kw: events.append((task_id, status, message)),
    )
    return events


@pytest.fixture
def row(clean_database) -> MediaDetails:
    session = db.get_sync_session()
    try:
        user = User(username='streamer', password_hash='x', is_approved=True)
        session.add(user)
        session.commit()
        md = MediaDetails(
            url=URL,
            media_type=MediaType.STREAM,
            title='A Talk',
            channel='Lectures',
            release_timestamp=datetime(2025, 5, 6, tzinfo=UTC).replace(tzinfo=None),
            owner_id=user.id,
        )
        session.add(md)
        session.commit()
        session.refresh(md)
        return md
    finally:
        session.close()


def _placeholder(row: MediaDetails, status: TaskStatus = TaskStatus.RESOLVING) -> None:
    tr_repo.sync_insert_many_tasks(
        [
            TaskRecord(
                task_id=PLACEHOLDER,
                task_type=TaskType.DOWNLOAD,
                status=status,
                title=URL,
                media_type=MediaType.STREAM,
                download_job_url=URL,
                user_id=row.owner_id,
            )
        ]
    )


def _job(row: MediaDetails, **overrides) -> dict:
    return serialize_download_job(
        DownloadJobDTO(
            url=URL,
            media_type=MediaType.STREAM,
            user_id=row.owner_id,
            media_details=media_details_to_dto(row),
            **overrides,
        )
    )


def _state() -> tuple[MediaDetails, list[TaskRecord], list[DownloadJob]]:
    session = db.get_sync_session()
    try:
        md = session.execute(select(MediaDetails).where(MediaDetails.url == URL)).scalar_one()
        records = list(session.execute(select(TaskRecord)).scalars())
        jobs = list(session.execute(select(DownloadJob)).scalars())
        return md, records, jobs
    finally:
        session.close()


def test_a_direct_request_completes_in_populate(row, thumbnails, published):
    _placeholder(row)

    result = media_tasks.create_download_and_transcript_chains_impl(
        _job(row, placeholder_task_id=PLACEHOLDER)
    )

    md, records, jobs = _state()
    [record] = records
    assert result['stream_added']
    assert md.status == TaskStatus.COMPLETE
    assert md.downloaded_at is not None
    assert md.file_path is None
    assert md.thumbnail_path == kept_thumbnail_path(URL, MediaType.STREAM)
    assert os.path.isfile(md.thumbnail_path)
    assert md.download_task_record_id == record.id
    # The adopted placeholder, never a queued job behind it.
    assert record.task_id == PLACEHOLDER
    assert record.status == TaskStatus.COMPLETE
    assert record.status_message == media_tasks.STREAM_ADDED_MESSAGE
    assert record.title == 'A Talk'
    assert [job.media_details_id for job in jobs] == [md.id]
    assert published == [(PLACEHOLDER, 'COMPLETE', media_tasks.STREAM_ADDED_MESSAGE)]
    assert thumbnails['fetched'] == ['https://i.ytimg.com/vi/streamOnly1/hqdefault.jpg']


def test_a_subscription_job_inserts_its_own_complete_record(row, thumbnails, published):
    media_tasks.create_download_and_transcript_chains_impl(_job(row, subscription_id=None))

    md, [record], jobs = _state()
    assert md.status == TaskStatus.COMPLETE
    assert record.status == TaskStatus.COMPLETE
    assert record.task_type == TaskType.DOWNLOAD
    assert record.media_type == MediaType.STREAM
    assert md.download_task_record_id == record.id
    assert len(jobs) == 1


def test_a_failed_thumbnail_fetch_does_not_fail_the_item(row, thumbnails, published):
    thumbnails['fail'] = True
    _placeholder(row)

    media_tasks.create_download_and_transcript_chains_impl(
        _job(row, placeholder_task_id=PLACEHOLDER)
    )

    md, [record], _ = _state()
    assert md.status == TaskStatus.COMPLETE
    assert md.thumbnail_path is None
    assert record.status == TaskStatus.COMPLETE


def test_a_cancel_during_resolution_wins(row, thumbnails, published):
    _placeholder(row, status=TaskStatus.CANCELLED)

    result = media_tasks.create_download_and_transcript_chains_impl(
        _job(row, placeholder_task_id=PLACEHOLDER)
    )

    md, [record], jobs = _state()
    assert result['skipped']
    assert record.status == TaskStatus.CANCELLED
    assert md.status != TaskStatus.COMPLETE
    assert jobs == []
    assert published == []
    assert not os.path.exists(kept_thumbnail_path(URL, MediaType.STREAM))


def test_the_storage_limit_does_not_apply(row, thumbnails, published, monkeypatch):
    monkeypatch.setattr(media_tasks, '_check_storage_quota', lambda *_a: True)

    media_tasks.create_download_and_transcript_chains_impl(_job(row))

    md, _, _ = _state()
    assert md.status == TaskStatus.COMPLETE


def test_finishing_again_reuses_the_kept_thumbnail(row, thumbnails, published):
    """Startup recovery re-runs populate on a crash, so finishing twice must be harmless."""
    media_tasks.create_download_and_transcript_chains_impl(_job(row))
    first, _, _ = _state()

    media_tasks.create_download_and_transcript_chains_impl(_job(row))

    md, _, _ = _state()
    assert md.status == TaskStatus.COMPLETE
    assert md.downloaded_at == first.downloaded_at
    assert len(thumbnails['fetched']) == 1


def test_a_stray_download_job_never_runs_yt_dlp(row, monkeypatch):
    _placeholder(row, status=TaskStatus.QUEUED)
    monkeypatch.setattr(downloads, 'publish_status_change', lambda *a, **k: None)
    monkeypatch.setattr(downloads, 'YoutubeDL', lambda *a, **k: pytest.fail('yt-dlp must not run'))
    ctx = JobContext(task_id=PLACEHOLDER)

    with pytest.raises(SkipJob):
        downloads.run_download_job(ctx, _job(row))

    _, [record], _ = _state()
    assert record.status == TaskStatus.SKIPPED
    assert ctx.skip_downstream
