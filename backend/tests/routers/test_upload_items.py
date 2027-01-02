"""Uploaded items have no web page behind them: nothing may leave one with only a link to
watch, and the list marks those still without a channel.
"""

import os

import pytest
from sqlmodel import select

from config import settings
from database import db
from models import MediaAccess, MediaDetails, MediaType, TaskStatus, TranscriptBlock
from upload_urls import upload_url

DOWNLOAD_URL = 'https://www.youtube.com/watch?v=uploadPeer1'
SHA = 'a' * 64


@pytest.fixture(autouse=True)
def media_dir(monkeypatch, tmp_path):
    monkeypatch.setattr(settings.storage, 'audio_path', str(tmp_path))
    return tmp_path


@pytest.fixture
def user_id(authenticated_client) -> int:
    return authenticated_client.get('/auth/me').json()['id']


def _add(row):
    session = db.get_sync_session()
    try:
        session.add(row)
        session.commit()
        session.refresh(row)
        return row
    finally:
        session.close()


def _media(owner_id: int, *, url: str | None = None, blocks: tuple = (), **fields) -> MediaDetails:
    fields = {
        'media_type': MediaType.VIDEO,
        'title': 'Holiday',
        'channel': None,
        'status': TaskStatus.COMPLETE,
        **fields,
    }
    md = _add(MediaDetails(url=url or upload_url(owner_id, SHA), owner_id=owner_id, **fields))
    _add(MediaAccess(user_id=owner_id, media_details_id=md.id))
    for index, text in enumerate(blocks):
        _add(
            TranscriptBlock(
                media_details_id=md.id, start_time=index * 10, end_time=index * 10 + 10, text=text
            )
        )
    return md


def _file(media_dir, name: str) -> str:
    path = media_dir / name
    path.write_bytes(b'x')
    return str(path)


def _row(media_id: int) -> MediaDetails:
    session = db.get_sync_session()
    try:
        return session.get(MediaDetails, media_id)
    finally:
        session.close()


def _block_texts(media_id: int) -> list[str]:
    session = db.get_sync_session()
    try:
        return list(
            session.execute(
                select(TranscriptBlock.text).where(TranscriptBlock.media_details_id == media_id)
            ).scalars()
        )
    finally:
        session.close()


def test_keeping_an_upload_for_streaming_changes_nothing(authenticated_client, user_id, media_dir):
    path = _file(media_dir, 'holiday.mp4')
    md = _media(user_id, file_path=path, blocks=('hello',))

    response = authenticated_client.delete(f'/media-details/{md.id}?keep=STREAM')

    assert response.status_code == 204
    row = _row(md.id)
    assert (row.media_type, row.status, row.file_path) == (
        MediaType.VIDEO,
        TaskStatus.COMPLETE,
        path,
    )
    assert os.path.isfile(path)
    assert _block_texts(md.id) == ['hello']


def test_keeping_the_transcript_of_an_upload_deletes_only_the_file(
    authenticated_client, user_id, media_dir
):
    path = _file(media_dir, 'holiday.mp4')
    md = _media(user_id, file_path=path, blocks=('hello',))

    response = authenticated_client.delete(f'/media-details/{md.id}?keep=TRANSCRIPT')

    assert response.status_code == 204
    row = _row(md.id)
    assert (row.media_type, row.status, row.file_path) == (
        MediaType.TRANSCRIPT,
        TaskStatus.COMPLETE,
        None,
    )
    assert not os.path.exists(path)
    assert _block_texts(md.id) == ['hello']


def test_keeping_the_transcript_an_upload_does_not_have_changes_nothing(
    authenticated_client, user_id, media_dir
):
    path = _file(media_dir, 'holiday.mp4')
    md = _media(user_id, file_path=path)

    response = authenticated_client.delete(f'/media-details/{md.id}?keep=TRANSCRIPT')

    assert response.status_code == 204
    row = _row(md.id)
    assert (row.media_type, row.status, row.file_path) == (
        MediaType.VIDEO,
        TaskStatus.COMPLETE,
        path,
    )
    assert os.path.isfile(path)


def test_a_plain_delete_deletes_an_upload(authenticated_client, user_id, media_dir):
    path = _file(media_dir, 'holiday.mp4')
    md = _media(user_id, file_path=path, blocks=('hello',))

    response = authenticated_client.delete(f'/media-details/{md.id}')

    assert response.status_code == 204
    assert _row(md.id).status == TaskStatus.DELETED
    assert not os.path.exists(path)
    assert _block_texts(md.id) == []


def test_the_transcript_of_a_transcript_only_upload_cannot_be_deleted(
    authenticated_client, user_id
):
    md = _media(user_id, media_type=MediaType.TRANSCRIPT, blocks=('hello',))

    response = authenticated_client.delete(f'/media-details/{md.id}/transcripts')

    assert response.status_code == 409
    assert response.json()['detail'] == {
        'message': 'The transcript is all that is left of this upload. Delete the item instead.'
    }
    row = _row(md.id)
    assert (row.media_type, row.status) == (MediaType.TRANSCRIPT, TaskStatus.COMPLETE)
    assert _block_texts(md.id) == ['hello']


def test_a_new_transcript_of_a_transcript_only_upload_needs_the_file_again(
    authenticated_client, user_id
):
    md = _media(user_id, media_type=MediaType.TRANSCRIPT, blocks=('hello',))

    response = authenticated_client.post(f'/media-details/transcripts/{md.id}/create')

    assert response.status_code == 409
    assert response.json()['detail'] == (
        'The file of this upload was deleted. Send the file again to make a new transcript.'
    )


def test_a_bulk_delete_keeps_the_upload_it_cannot_keep_for_streaming(
    authenticated_client, user_id, media_dir
):
    upload = _media(user_id, file_path=_file(media_dir, 'holiday.mp4'))
    download = _media(user_id, url=DOWNLOAD_URL, file_path=_file(media_dir, 'talk.mp4'))

    response = authenticated_client.request(
        'DELETE',
        '/media-details/bulk-delete',
        json={'media_details_ids': [upload.id, download.id], 'keep': 'STREAM'},
    )

    assert response.status_code == 200
    counts = response.json()
    assert (counts['kept'], counts['downgraded'], counts['errors']) == (1, 1, [])
    assert _row(upload.id).media_type == MediaType.VIDEO
    assert os.path.isfile(upload.file_path)
    assert _row(download.id).media_type == MediaType.STREAM


@pytest.mark.parametrize(
    ('url', 'channel', 'expected'),
    [
        pytest.param(None, None, True, id='upload-without-channel'),
        pytest.param(None, '', True, id='upload-with-empty-channel'),
        pytest.param(None, 'Family', False, id='upload-with-channel'),
        pytest.param(DOWNLOAD_URL, None, False, id='download-without-channel'),
    ],
)
def test_the_list_marks_uploads_that_need_a_channel(
    authenticated_client, user_id, url, channel, expected
):
    md = _media(user_id, url=url, channel=channel)

    response = authenticated_client.get('/media-details?page_size=100')

    rows = {row['id']: row for row in response.json()['records']}
    assert rows[md.id]['needs_details'] is expected
