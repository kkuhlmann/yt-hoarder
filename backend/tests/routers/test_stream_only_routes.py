"""The API surface of stream-only media: requests, re-requests, subscriptions, the All and
Stream-only views, and the paths that must refuse to treat it as downloaded media.
"""

import os

import pytest
from sqlmodel import select

from config import settings
from database import db
from models import (
    MediaAccess,
    MediaDetails,
    MediaType,
    Subscription,
    TaskRecord,
    TaskStatus,
    TaskType,
    User,
)
from ytdlp.files import kept_thumbnail_path

URL = 'https://www.youtube.com/watch?v=routeStream'


def _user_id(client) -> int:
    return client.get('/auth/me').json()['id']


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


def _media(owner_id: int, *, media_type=MediaType.STREAM, url=URL, **kw) -> MediaDetails:
    (md,) = _add(
        MediaDetails(
            url=url,
            media_type=media_type,
            title='A Talk',
            channel='Lectures',
            status=kw.pop('status', TaskStatus.COMPLETE),
            owner_id=owner_id,
            **kw,
        )
    )
    _add(MediaAccess(user_id=owner_id, media_details_id=md.id))
    return md


@pytest.fixture
def submitted(monkeypatch):
    calls = []

    async def record(spec):
        calls.append(spec.args[0])
        return 'job-id'

    monkeypatch.setattr('routers.ytdl_router.orch.submit', record)
    monkeypatch.setattr('routers.subscriptions.orch.submit', record)
    return calls


def _request(client, **overrides):
    body = {
        'url': URL,
        'media_type': 'STREAM',
        'audio_only': True,
        'generate_transcript': True,
        **overrides,
    }
    return client.post('/ytdl/', json=body)


# ------------------------------------------------------------------------ POST /ytdl/


def test_a_stream_only_request_downloads_and_indexes_nothing(authenticated_client, submitted):
    response = _request(authenticated_client)

    assert response.status_code == 201
    (jobs,) = submitted
    assert jobs[0]['media_type'] == 'STREAM'
    assert jobs[0]['audio_only'] is False
    assert jobs[0]['generate_transcript'] is False


@pytest.mark.parametrize('media_type', [MediaType.VIDEO, MediaType.AUDIO, MediaType.TRANSCRIPT])
def test_requesting_what_the_library_already_has_is_refused(
    authenticated_client, submitted, media_type
):
    _media(_user_id(authenticated_client), media_type=media_type)

    response = _request(authenticated_client)

    assert response.status_code == 409
    assert 'already have this video' in response.json()['detail']['message']
    assert submitted == []


def test_a_download_still_in_flight_does_not_block_it(authenticated_client, submitted):
    _media(_user_id(authenticated_client), media_type=MediaType.VIDEO, status=TaskStatus.QUEUED)

    assert _request(authenticated_client).status_code == 201


def test_the_storage_limit_does_not_apply(authenticated_client, submitted):
    session = db.get_sync_session()
    try:
        user = session.get(User, _user_id(authenticated_client))
        user.storage_limit_bytes = 0
        session.commit()
    finally:
        session.close()

    assert _request(authenticated_client, media_type='VIDEO').status_code == 403
    assert _request(authenticated_client).status_code == 201


def test_requesting_a_stream_already_kept_says_so(authenticated_client, submitted):
    _media(_user_id(authenticated_client))

    response = _request(authenticated_client)

    assert response.status_code == 409
    assert response.json()['detail']['message'] == 'You already have this video in your library.'


def test_a_deleted_stream_is_re_added_without_asking_for_overwrite(authenticated_client, submitted):
    _media(_user_id(authenticated_client), status=TaskStatus.DELETED)

    response = _request(authenticated_client)

    assert response.status_code == 201
    (jobs,) = submitted
    assert jobs[0]['overwrite'] is True
    session = db.get_sync_session()
    try:
        failed = session.execute(
            select(TaskRecord).where(
                TaskRecord.download_job_url == URL, TaskRecord.status == TaskStatus.FAILED
            )
        ).all()
    finally:
        session.close()
    assert failed == []


# ---------------------------------------------------------------------- subscriptions


def test_stream_only_subscriptions_are_normalized(authenticated_client, submitted):
    response = authenticated_client.post(
        '/subscriptions',
        json={
            'url': 'https://www.youtube.com/@SomeChannel',
            'media_type': 'STREAM',
            'audio_only': True,
            'generate_transcript': True,
            'overwrite': False,
        },
    )

    assert response.json()['task'] == 'job-id'
    (sub,) = submitted
    assert sub['media_type'] == 'STREAM'
    assert sub['audio_only'] is False
    assert sub['generate_transcript'] is False


def test_a_stream_only_subscription_keeps_its_mode_when_edited(authenticated_client):
    (sub,) = _add(
        Subscription(
            url='https://www.youtube.com/@SomeChannel',
            media_type=MediaType.STREAM,
            audio_only=False,
            generate_transcript=False,
            user_id=_user_id(authenticated_client),
        )
    )

    authenticated_client.put(
        f'/subscriptions/{sub.id}', json={'audio_only': True, 'generate_transcript': True}
    )

    edited = _get(Subscription, sub.id)
    assert (edited.audio_only, edited.generate_transcript) == (False, False)
    assert edited.media_type == MediaType.STREAM


# ------------------------------------------------------------------------ the views


@pytest.fixture
def mixed(authenticated_client):
    user_id = _user_id(authenticated_client)
    return {
        'stream': _media(user_id).id,
        'video': _media(
            user_id,
            media_type=MediaType.VIDEO,
            url='https://www.youtube.com/watch?v=otherVideo1',
        ).id,
    }


def _ids(client, query: str) -> set[int]:
    body = client.get(f'/media-details?page_size=100&{query}').json()
    return {r['id'] for r in body['records']}


def test_the_downloads_view_leaves_streams_out(authenticated_client, mixed):
    listed = _ids(authenticated_client, '')

    assert mixed['video'] in listed
    assert mixed['stream'] not in listed


def test_the_all_view_lists_them(authenticated_client, mixed):
    listed = _ids(authenticated_client, 'all_types=true')

    assert {mixed['video'], mixed['stream']} <= listed


def test_the_stream_view_lists_only_them(authenticated_client, mixed):
    assert _ids(authenticated_client, 'media_type=STREAM') == {mixed['stream']}


def test_stats_and_groups_follow_all_types(authenticated_client, mixed):
    downloads = authenticated_client.get('/media-details/stats?status=COMPLETE').json()
    everything = authenticated_client.get(
        '/media-details/stats?status=COMPLETE&all_types=true'
    ).json()
    groups = authenticated_client.get(
        '/media-details/groups?group_by=channel&all_types=true'
    ).json()['groups']

    assert everything['total_downloads'] == downloads['total_downloads'] + 1
    assert sum(g['stream_count'] for g in groups) == 1


# -------------------------------------------------------- what a stream can't do


def test_generate_transcript_indexes_it_in_place(authenticated_client, monkeypatch):
    """Nothing to transcribe, so the item becomes transcript-only through its own chain."""
    chains = []
    monkeypatch.setattr(
        'repositories.task_records.dispatch_download_chain', lambda **kw: chains.append(kw)
    )
    md = _media(_user_id(authenticated_client))

    response = authenticated_client.post(f'/media-details/transcripts/{md.id}/create')

    assert response.status_code == 200
    (chain,) = chains
    assert response.json() == {'task': chain['transcript_task_id'], 'status': 'QUEUED'}
    assert chain['download_data']['media_type'] == 'TRANSCRIPT'
    assert chain['download_data']['media_details']['id'] == md.id
    row = _get(MediaDetails, md.id)
    assert (row.media_type, row.status) == (MediaType.STREAM, TaskStatus.COMPLETE)


def test_it_is_not_playable_but_embeds(authenticated_client):
    md = _media(_user_id(authenticated_client), file_path='/somewhere/stray.mp4')

    body = authenticated_client.get(f'/media-details/{md.id}/transcript').json()

    assert body['media']['playable'] is False
    assert body['youtube_id'] == 'routeStream'
    assert body['blocks'] == []


def test_deleting_it_deletes_its_thumbnail(authenticated_client, monkeypatch, tmp_path):
    monkeypatch.setattr(settings.storage, 'audio_path', str(tmp_path))
    thumb = kept_thumbnail_path(URL, MediaType.STREAM)
    os.makedirs(os.path.dirname(thumb), exist_ok=True)
    with open(thumb, 'wb') as f:
        f.write(b'x')
    md = _media(_user_id(authenticated_client), thumbnail_path=thumb)

    response = authenticated_client.delete(f'/media-details/{md.id}')

    assert response.status_code == 204, response.text
    assert _get(MediaDetails, md.id).status == TaskStatus.DELETED
    assert not os.path.exists(thumb)


def test_its_task_cannot_be_retried(authenticated_client):
    (record,) = _add(
        TaskRecord(
            task_id='stream-cancelled',
            task_type=TaskType.DOWNLOAD,
            status=TaskStatus.CANCELLED,
            download_job_url=URL,
            media_type=MediaType.STREAM,
            user_id=_user_id(authenticated_client),
        )
    )

    response = authenticated_client.post(
        f'/tasks/{record.id}/retry', json={'retry_downstream': False, 'overwrite': False}
    )

    assert response.status_code == 400
    assert 'nothing to retry' in response.json()['detail']
