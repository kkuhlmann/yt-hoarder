"""The rules around changing an item's type in place: who may, what a subscription may undo,
what a request meets while a change runs, and what the list and the hooks report meanwhile.

The end-to-end guarantee that an item stays one row is in test_in_place_identity.
"""

from datetime import datetime

import pytest
from sqlmodel import select

from database import db
from models import (
    DownloadJob,
    JobType,
    MediaAccess,
    MediaDetails,
    MediaType,
    SourceType,
    Subscription,
    TaskRecord,
    TaskStatus,
    TaskType,
    User,
    is_in_place,
)
from orchestrator.hooks import DownloadHooks
from repositories import media_details as md_repo
from repositories.download_jobs import pick_download_job
from schemas import SubscriptionDTO
from serializers import media_details_to_dto, serialize_media_details
from tasks.media import filter_completed_downloads_impl

URL = 'https://www.youtube.com/watch?v=inPlaceRule'


def _add(*rows):
    session = db.get_sync_session()
    try:
        for row in rows:
            session.add(row)
            session.commit()
            session.refresh(row)
        return rows
    finally:
        session.close()


def _get(model, row_id):
    session = db.get_sync_session()
    try:
        return session.get(model, row_id)
    finally:
        session.close()


def _users(*names):
    return _add(*(User(username=name, password_hash='x', is_approved=True) for name in names))


def _item(owner_id, media_type=MediaType.STREAM, **kw) -> MediaDetails:
    (row,) = _add(
        MediaDetails(
            url=URL,
            media_type=media_type,
            title='A Talk',
            channel='Lectures',
            status=kw.pop('status', TaskStatus.COMPLETE),
            owner_id=owner_id,
            **kw,
        )
    )
    _add(MediaAccess(user_id=owner_id, media_details_id=row.id))
    return row


def _changing(row: MediaDetails, target: MediaType, status=TaskStatus.IN_PROGRESS) -> TaskRecord:
    """Link a running in-place download of `target` to the row."""
    (record,) = _add(
        TaskRecord(
            task_id=f'change-{target.value}',
            task_type=TaskType.DOWNLOAD,
            status=status,
            media_type=target,
            download_job_url=URL,
            percent_complete=40,
        )
    )
    session = db.get_sync_session()
    try:
        live = session.get(MediaDetails, row.id)
        live.download_task_record_id = record.id
        session.commit()
    finally:
        session.close()
    return record


def _subscription(user_id: int, media_type=MediaType.VIDEO, **kw) -> Subscription:
    (sub,) = _add(
        Subscription(
            url='https://www.youtube.com/@Lectures',
            channel='Lectures',
            media_type=media_type,
            audio_only=media_type == MediaType.AUDIO,
            job_type=JobType.CHANNEL_SUBSCRIPTION,
            user_id=user_id,
            **kw,
        )
    )
    return sub


def _sub_job(sub: Subscription, media_type=None) -> dict:
    return {
        'url': URL,
        'media_type': (media_type or sub.media_type).value,
        'user_id': sub.user_id,
        'subscription_id': sub.id,
        'subscription': SubscriptionDTO.model_validate(sub).model_dump(mode='json'),
    }


# ------------------------------------------------------------------ is_in_place


@pytest.mark.parametrize(
    ('job', 'row', 'expected'),
    [
        (MediaType.TRANSCRIPT, MediaType.STREAM, True),
        (MediaType.VIDEO, MediaType.STREAM, True),
        (MediaType.AUDIO, MediaType.TRANSCRIPT, True),
        (MediaType.VIDEO, MediaType.VIDEO, False),
        (MediaType.STREAM, MediaType.TRANSCRIPT, False),
        (MediaType.AUDIO, MediaType.VIDEO, False),
        (None, MediaType.STREAM, False),
        ('VIDEO', 'STREAM', True),
    ],
)
def test_a_chain_is_in_place_only_going_up_from_a_no_file_row(job, row, expected):
    assert is_in_place(job, row) is expected


# ------------------------------------------------------------------ the subscription filter


def test_a_subscription_never_brings_back_a_type_the_owner_dropped(clean_database):
    (owner,) = _users('owner')
    _item(owner.id, dismissed_media_types=['VIDEO'])
    sub = _subscription(owner.id)

    assert filter_completed_downloads_impl([_sub_job(sub)]) == []


def test_asking_for_it_directly_still_does(clean_database):
    (owner,) = _users('owner')
    _item(owner.id, dismissed_media_types=['VIDEO'])

    (job,) = filter_completed_downloads_impl(
        [{'url': URL, 'media_type': 'VIDEO', 'user_id': owner.id}]
    )
    assert job['url'] == URL


def test_a_drop_only_stops_subscribers_who_can_see_the_item(clean_database):
    owner, stranger = _users('owner', 'stranger')
    _item(owner.id, dismissed_media_types=['VIDEO'])
    sub = _subscription(stranger.id)

    (job,) = filter_completed_downloads_impl([_sub_job(sub)])
    assert job['user_id'] == stranger.id


def test_a_type_being_made_in_place_is_shared_rather_than_made_again(clean_database):
    owner, subscriber = _users('owner', 'subscriber')
    row = _item(owner.id)
    _changing(row, MediaType.VIDEO)
    sub = _subscription(subscriber.id)

    assert filter_completed_downloads_impl([_sub_job(sub)]) == []
    session = db.get_sync_session()
    try:
        grant = session.execute(
            select(MediaAccess).where(
                MediaAccess.media_details_id == row.id, MediaAccess.user_id == subscriber.id
            )
        ).scalar_one()
        assert (grant.source_type, grant.source_id) == (SourceType.SUBSCRIPTION, sub.id)
    finally:
        session.close()


def test_a_subscription_its_filters_exclude_is_dropped_before_populate(clean_database):
    """An item changed in place persists no SKIPPED row, so the filter must stop it."""
    (owner,) = _users('owner')
    _item(owner.id, release_timestamp=datetime(2020, 1, 1))
    sub = _subscription(owner.id, date_filter=datetime(2024, 1, 1))

    assert filter_completed_downloads_impl([_sub_job(sub)]) == []


def test_a_subscription_its_filters_admit_goes_on_to_change_it(clean_database):
    (owner,) = _users('owner')
    _item(owner.id, release_timestamp=datetime(2025, 1, 1), duration=600)
    sub = _subscription(owner.id, date_filter=datetime(2024, 1, 1), min_duration_seconds=60)

    assert len(filter_completed_downloads_impl([_sub_job(sub)])) == 1


# ------------------------------------------------------------------ POST /ytdl/


def _user_id(client) -> int:
    return client.get('/auth/me').json()['id']


@pytest.fixture
def submitted(monkeypatch):
    calls = []

    async def record(spec):
        calls.append(spec)
        return 'job-id'

    monkeypatch.setattr('routers.ytdl_router.orch.submit', record)
    return calls


def test_a_request_while_the_item_is_already_changing_is_refused(authenticated_client, submitted):
    row = _item(_user_id(authenticated_client))
    _changing(row, MediaType.AUDIO)

    response = authenticated_client.post('/ytdl/', json={'url': URL, 'media_type': 'VIDEO'})

    assert response.status_code == 409
    assert 'already changing' in response.json()['detail']['message']
    assert submitted == []


def _being_indexed(row: MediaDetails) -> None:
    """A stream row past its promote's staging: the download record done, transcript queued."""
    (download, transcript) = _add(
        TaskRecord(
            task_id='index-download',
            task_type=TaskType.DOWNLOAD,
            status=TaskStatus.COMPLETE,
            media_type=MediaType.TRANSCRIPT,
            download_job_url=URL,
        ),
        TaskRecord(
            task_id='index-transcript',
            task_type=TaskType.TRANSCRIPT_GENERATION,
            status=TaskStatus.QUEUED,
            media_type=MediaType.TRANSCRIPT,
            download_job_url=URL,
        ),
    )
    session = db.get_sync_session()
    try:
        live = session.get(MediaDetails, row.id)
        live.download_task_record_id = download.id
        live.transcript_task_record_id = transcript.id
        session.commit()
    finally:
        session.close()


def test_indexing_it_again_while_its_transcript_runs_is_refused(authenticated_client, submitted):
    row = _item(_user_id(authenticated_client))
    _being_indexed(row)

    response = authenticated_client.post('/ytdl/', json={'url': URL, 'media_type': 'TRANSCRIPT'})

    assert response.status_code == 409
    assert submitted == []


def test_someone_else_asking_for_its_transcript_meanwhile_is_given_the_item(
    authenticated_client, submitted
):
    (owner,) = _users('owner')
    row = _item(owner.id)
    _being_indexed(row)

    response = authenticated_client.post('/ytdl/', json={'url': URL, 'media_type': 'TRANSCRIPT'})

    assert response.status_code == 201
    assert response.json()['media_details_id'] == row.id
    session = db.get_sync_session()
    try:
        holders = session.execute(
            select(MediaAccess.user_id).where(MediaAccess.media_details_id == row.id)
        ).scalars()
        assert _user_id(authenticated_client) in set(holders)
    finally:
        session.close()
    assert submitted == []


def test_a_request_with_no_item_to_change_says_so(authenticated_client, submitted):
    response = authenticated_client.post('/ytdl/', json={'url': URL, 'media_type': 'VIDEO'})

    assert response.status_code == 201
    assert response.json()['in_place_media_details_id'] is None


def test_a_downgrade_waits_for_running_work(authenticated_client):
    row = _item(_user_id(authenticated_client), media_type=MediaType.TRANSCRIPT)
    _being_indexed(row)

    response = authenticated_client.delete(f'/media-details/{row.id}/transcripts')

    assert response.status_code == 409
    assert _get(MediaDetails, row.id).media_type == MediaType.TRANSCRIPT


def test_generate_on_someone_elses_stream_is_refused(authenticated_client):
    from fastapi.testclient import TestClient

    from main import app

    row = _item(_user_id(authenticated_client))
    user2_id = authenticated_client.post(
        '/auth/register', json={'username': 'user2', 'password': 'pass123'}
    ).json()['id']
    authenticated_client.post(f'/auth/users/{user2_id}/approve')
    _add(MediaAccess(user_id=user2_id, media_details_id=row.id))
    client2 = TestClient(app)
    client2.post('/auth/login', json={'username': 'user2', 'password': 'pass123'})

    response = client2.post(f'/media-details/transcripts/{row.id}/create')

    assert response.status_code in (403, 404)
    assert _get(MediaDetails, row.id).transcript_task_record_id is None


# ------------------------------------------------------------------ what the list shows


def _listed(client) -> dict:
    (record,) = client.get('/media-details?all_types=true&search=A Talk').json()['records']
    return record


def test_list_rows_carry_the_youtube_id_and_transcript_count(authenticated_client):
    _item(_user_id(authenticated_client))

    record = _listed(authenticated_client)

    assert record['youtube_id'] == 'inPlaceRule'
    assert record['transcript_block_count'] == 0
    assert record['upgrade_task'] is None


def test_a_running_upgrade_shows_on_the_item_it_changes(authenticated_client):
    row = _item(_user_id(authenticated_client))
    record = _changing(row, MediaType.VIDEO)

    upgrade = _listed(authenticated_client)['upgrade_task']

    assert upgrade == {
        'status': 'IN_PROGRESS',
        'progress': 40,
        'media_type': 'VIDEO',
        'task_id': record.task_id,
        'record_id': record.id,
    }
    detail = authenticated_client.get(f'/media-details/{row.id}/transcript').json()
    assert detail['media']['upgrade_task'] == upgrade


@pytest.mark.parametrize('status', [TaskStatus.COMPLETE, TaskStatus.SKIPPED])
def test_a_settled_upgrade_shows_nothing(authenticated_client, status):
    row = _item(_user_id(authenticated_client))
    _changing(row, MediaType.VIDEO, status=status)

    assert _listed(authenticated_client)['upgrade_task'] is None


# ------------------------------------------------------------------ hooks and housekeeping


def test_an_in_place_download_never_writes_the_items_status(clean_database, monkeypatch):
    monkeypatch.setattr('orchestrator.hooks.publish_status_change', lambda *a, **k: None)
    (owner,) = _users('owner')
    row = _item(owner.id)
    record = _changing(row, MediaType.VIDEO, status=TaskStatus.QUEUED)
    job = {
        'url': URL,
        'media_type': 'VIDEO',
        'user_id': owner.id,
        'media_details': serialize_media_details(media_details_to_dto(row)),
    }

    hooks = DownloadHooks()
    hooks.before_start(record.task_id, [job], {})
    hooks.on_retry(RuntimeError('403'), record.task_id, [job], {})
    hooks.on_failure(RuntimeError('403'), record.task_id, [job], {})
    hooks.on_cancel(record.task_id, [job])

    assert _get(MediaDetails, row.id).status == TaskStatus.COMPLETE


def test_the_staging_sweep_spares_a_stream_being_indexed(clean_database):
    (owner,) = _users('owner')
    row = _item(owner.id)
    _being_indexed(row)

    assert URL in md_repo.sync_get_in_flight_transcript_only_urls()


def test_recovery_and_retry_repeat_the_job_of_the_records_type(clean_database):
    jobs = [
        DownloadJob(id=1, url=URL, media_type=MediaType.STREAM),
        DownloadJob(id=2, url=URL, media_type=MediaType.VIDEO),
        DownloadJob(id=3, url=URL, media_type=MediaType.TRANSCRIPT),
    ]

    assert pick_download_job(jobs, MediaType.VIDEO).id == 2
    assert pick_download_job(jobs, MediaType.AUDIO).id == 3, 'none of its type: the newest'
    assert pick_download_job([], MediaType.VIDEO) is None


def test_an_index_that_finds_no_passages_leaves_a_plain_stream(
    clean_database, monkeypatch, tmp_path
):
    from config import settings
    from orchestrator.hooks import TranscriptHooks

    monkeypatch.setattr(settings.storage, 'audio_path', str(tmp_path))
    monkeypatch.setattr('orchestrator.hooks.publish_status_change', lambda *a, **k: None)
    (owner,) = _users('owner')
    row = _item(owner.id)
    _being_indexed(row)
    md = serialize_media_details(media_details_to_dto(_get(MediaDetails, row.id)))

    TranscriptHooks().on_success(None, 'index-transcript', [md], {})

    live = _get(MediaDetails, row.id)
    assert (live.media_type, live.status) == (MediaType.STREAM, TaskStatus.COMPLETE)
    assert live.transcript_task_record_id is None, 'a COMPLETE job would read as its transcript'


# ------------------------------------------------------------------ review fixes


def _video(owner_id, tmp_path, **kw) -> MediaDetails:
    """A downloaded video with its file on disk."""
    path = tmp_path / 'A Talk [abc].mp4'
    path.write_bytes(b'media')
    return _item(owner_id, media_type=MediaType.VIDEO, file_path=str(path), **kw)


@pytest.mark.parametrize('status', [TaskStatus.SKIPPED, TaskStatus.FAILED, TaskStatus.CANCELLED])
def test_a_downgrade_clears_a_dead_row_of_its_type_rather_than_folding_into_it(
    authenticated_client, tmp_path, status
):
    owner_id = _user_id(authenticated_client)
    video = _video(owner_id, tmp_path)
    (dead,) = _add(
        MediaDetails(url=URL, media_type=MediaType.STREAM, status=status, owner_id=owner_id)
    )

    response = authenticated_client.delete(f'/media-details/{video.id}?keep=STREAM')

    assert response.status_code == 204
    row = _get(MediaDetails, video.id)
    assert (row.media_type, row.status) == (MediaType.STREAM, TaskStatus.COMPLETE)
    assert _get(MediaDetails, dead.id) is None


def test_a_refused_downgrade_leaves_the_items_playlists_alone(authenticated_client, tmp_path):
    from models import Playlist, PlaylistMedia

    owner_id = _user_id(authenticated_client)
    video = _video(owner_id, tmp_path)
    (stranger,) = _users('stranger')
    busy = _item(stranger.id)  # someone's stream row of the URL, mid-change
    _changing(busy, MediaType.AUDIO)
    (playlist,) = _add(Playlist(name='Talks', user_id=owner_id))
    _add(PlaylistMedia(playlist_id=playlist.id, media_details_id=video.id, position=1))

    response = authenticated_client.delete(f'/media-details/{video.id}?keep=STREAM')

    assert response.status_code == 409
    assert _get(MediaDetails, video.id).media_type == MediaType.VIDEO
    session = db.get_sync_session()
    try:
        assert session.execute(select(PlaylistMedia)).scalar_one().media_details_id == video.id
    finally:
        session.close()


def test_a_downgrade_closes_up_the_playlists_it_leaves(authenticated_client, tmp_path):
    from models import Playlist, PlaylistMedia

    owner_id = _user_id(authenticated_client)
    video = _video(owner_id, tmp_path)
    (other,) = _add(
        MediaDetails(
            url='https://www.youtube.com/watch?v=otherVideo',
            media_type=MediaType.VIDEO,
            status=TaskStatus.COMPLETE,
            owner_id=owner_id,
        )
    )
    (playlist,) = _add(Playlist(name='Talks', user_id=owner_id))
    _add(
        PlaylistMedia(playlist_id=playlist.id, media_details_id=video.id, position=1),
        PlaylistMedia(playlist_id=playlist.id, media_details_id=other.id, position=2),
    )

    authenticated_client.delete(f'/media-details/{video.id}?keep=STREAM')

    session = db.get_sync_session()
    try:
        (entry,) = session.execute(select(PlaylistMedia)).scalars().all()
        assert (entry.media_details_id, entry.position) == (other.id, 1)
    finally:
        session.close()


@pytest.mark.parametrize(
    ('status', 'granted'),
    [(TaskStatus.SKIPPED, False), (TaskStatus.DELETED, False), (TaskStatus.FAILED, True)],
)
def test_a_landed_change_shares_only_with_those_who_wanted_the_type(
    clean_database, status, granted
):
    owner, other = _users('owner', 'other')
    row = _item(owner.id)
    (leftover,) = _add(
        MediaDetails(url=URL, media_type=MediaType.VIDEO, status=status, owner_id=other.id)
    )

    outcome = md_repo.sync_finish_in_place(
        row.id, MediaType.STREAM, MediaType.VIDEO, file_path='/v/a.mp4', file_size=1
    )

    assert outcome == md_repo.InPlaceOutcome.FLIPPED
    assert _get(MediaDetails, leftover.id) is None
    session = db.get_sync_session()
    try:
        holders = set(
            session.execute(
                select(MediaAccess.user_id).where(MediaAccess.media_details_id == row.id)
            ).scalars()
        )
    finally:
        session.close()
    assert (other.id in holders) is granted


def test_the_stream_rows_x_cancels_a_transcript_chained_after_its_download(
    authenticated_client, monkeypatch
):
    """Downloading your stream-only item with a transcript links that transcript to the row
    until the download lands; its X must stop it, and leave the download running."""
    cancelled = []

    async def cancel(task_id):
        cancelled.append(task_id)

    monkeypatch.setattr('services.in_place.orch.cancel', cancel)
    row = _item(_user_id(authenticated_client))
    download = _changing(row, MediaType.VIDEO, status=TaskStatus.QUEUED)
    (transcript,) = _add(
        TaskRecord(
            task_id='chained-transcript',
            task_type=TaskType.TRANSCRIPT_GENERATION,
            status=TaskStatus.QUEUED,
            media_type=MediaType.VIDEO,
            download_job_url=URL,
            upstream_task_ids=[download.task_id],
        )
    )
    session = db.get_sync_session()
    try:
        session.get(MediaDetails, row.id).transcript_task_record_id = transcript.id
        session.commit()
    finally:
        session.close()

    response = authenticated_client.delete(f'/media-details/{row.id}/transcripts')

    assert response.status_code == 200
    assert response.json()['task_cancelled'] is True
    assert cancelled == ['chained-transcript']
    assert _get(TaskRecord, transcript.id).status == TaskStatus.CANCELLED
    assert _get(TaskRecord, download.id).status == TaskStatus.QUEUED


@pytest.mark.parametrize('status', [TaskStatus.NONE, TaskStatus.DELETED])
def test_generate_on_a_stream_not_in_the_library_says_why(authenticated_client, status):
    row = _item(_user_id(authenticated_client), status=status)

    response = authenticated_client.post(f'/media-details/transcripts/{row.id}/create')

    assert response.status_code == 409
    assert 'nothing to index' in response.json()['detail']['message']
