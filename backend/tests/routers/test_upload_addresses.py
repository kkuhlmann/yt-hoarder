"""The made-up address of an uploaded file is no way to reach it."""

import pytest
from sqlalchemy import select

from database import db
from models import MediaAccess, MediaDetails, MediaType, TaskStatus, User
from upload_urls import is_upload_url, upload_url
from ytdlp.info import extract_entries_from_info
from ytdlp.playlists import populate_playlist_jobs


@pytest.mark.parametrize(
    ('url', 'expected'),
    [
        (upload_url(1, 'a' * 64), True),
        (f' {upload_url(1, "a" * 64)}\n', True),
        (upload_url(1, 'a' * 64).upper(), True),
        ('https://www.youtube.com/watch?v=abc', False),
        ('ytsearch:upload:1', False),
        ('https://example.com/upload:1:a', False),
        ('example.com/video', False),
        ('', False),
    ],
)
def test_is_upload_url(url, expected):
    assert is_upload_url(url) is expected


@pytest.fixture
def jobs(monkeypatch):
    submitted = []

    async def record(spec):
        submitted.append(spec)
        return 'task'

    monkeypatch.setattr('routers.ytdl_router.orch.submit', record)
    monkeypatch.setattr('routers.subscriptions.orch.submit', record)
    return submitted


def _disguises(url):
    return [url, f'  {url} ', url.upper()]


@pytest.mark.parametrize('playlist', [False, True])
def test_downloading_an_uploads_address_gives_no_access(authenticated_client, jobs, playlist):
    with db.sync_session() as session:
        uploader = User(username='uploader', password_hash='x', is_approved=True)
        session.add(uploader)
        session.flush()
        url = upload_url(uploader.id, 'a' * 64)
        upload = MediaDetails(
            url=url,
            media_type=MediaType.AUDIO,
            status=TaskStatus.COMPLETE,
            owner_id=uploader.id,
        )
        session.add(upload)

    for disguised in _disguises(url):
        response = authenticated_client.post(
            '/ytdl/', json={'url': disguised, 'media_type': 'AUDIO', 'download_playlist': playlist}
        )
        assert response.status_code == 422, response.text

    with db.sync_session() as session:
        given = select(MediaAccess).where(MediaAccess.media_details_id == upload.id)
        assert session.execute(given).first() is None
    assert jobs == []


def test_an_address_without_http_can_still_be_downloaded(authenticated_client, jobs):
    response = authenticated_client.post(
        '/ytdl/', json={'url': 'ytsearch:podcast', 'media_type': 'AUDIO'}
    )

    assert response.status_code == 201
    assert len(jobs) == 1


def test_an_uploads_address_can_not_be_subscribed_to(authenticated_client, jobs):
    for url in _disguises(upload_url(2, 'a' * 64)):
        created = authenticated_client.post(
            '/subscriptions', json={'url': url, 'media_type': 'AUDIO'}
        )
        changed = authenticated_client.put('/subscriptions/1', json={'url': url})
        assert (created.status_code, changed.status_code) == (422, 422)

    assert jobs == []
    assert authenticated_client.put('/subscriptions/1', json={'enabled': False}).status_code == 201


@pytest.mark.parametrize('key', ['url', 'webpage_url'])
def test_an_uploads_address_inside_a_playlist_is_left_out(monkeypatch, key):
    good = {'url': 'https://www.youtube.com/watch?v=abc', 'title': 'good'}
    bad = [{key: url, 'title': 'bad'} for url in _disguises(upload_url(1, 'a' * 64))]
    info = {'title': 'List', 'entries': [good, *bad]}
    nested = {'entries': [{'entries': [*bad, good]}]}
    monkeypatch.setattr('ytdlp.playlists.get_url_info', lambda url: info)
    job = {
        'audio_only': True,
        'media_type': 'AUDIO',
        'job_type': 'PLAYLIST_DOWNLOAD',
        'overwrite': False,
        'generate_transcript': False,
    }

    assert [entry['title'] for entry in extract_entries_from_info(info)] == ['good']
    assert [entry['title'] for entry in extract_entries_from_info(nested)] == ['good']
    expanded = populate_playlist_jobs(job, 'https://www.youtube.com/playlist?list=x')
    assert [entry['title'] for entry in expanded] == ['good']
