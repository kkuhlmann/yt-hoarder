"""Uploaded files: what is stored, what is skipped, what is refused, and who can reach it."""

import errno
import hashlib
import json
import os
import socket
import subprocess
import threading
import time

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select, update

from config import settings
from database import db
from main import app
from models import (
    MediaAccess,
    MediaDetails,
    MediaType,
    TaskRecord,
    TaskStatus,
    TaskType,
    TranscriptBlock,
    User,
)
from repositories import uploads as uploads_repo
from services import media_probe
from services import uploads as upload_service
from tests.test_peaks import requires_ffmpeg
from upload_urls import upload_url

SINE = ('-f', 'lavfi', '-i', 'sine=frequency=440:duration=2')
TEST_PICTURE = ('-f', 'lavfi', '-i', 'testsrc=duration=2:size=160x90:rate=10')
H264 = ('-c:v', 'libx264', '-pix_fmt', 'yuv420p')
NOT_MEDIA = 'not an audio or video file'


def _ffmpeg(*args) -> None:
    subprocess.run(['ffmpeg', '-v', 'error', '-nostdin', '-y', *args], check=True)


@pytest.fixture(scope='session')
def samples(tmp_path_factory):
    """One real file of each kind, made once for the whole run."""
    folder = tmp_path_factory.mktemp('samples')

    def make(name, *args):
        _ffmpeg(*args, str(folder / name))
        return folder / name

    cover = make('cover.png', '-f', 'lavfi', '-i', 'color=red:size=64x64', '-frames:v', '1')
    wav = make('tone.wav', *SINE)
    mp4 = make('clip.mp4', *TEST_PICTURE, *SINE, *H264, '-c:a', 'aac', '-shortest')
    with_cover = ('-i', str(cover), '-map', '0', '-map', '1', '-c:v', 'copy')
    attached = ('-disposition:v', 'attached_pic')
    return {
        'png': cover,
        'wav': wav,
        'mp3': make('tone.mp3', '-i', str(wav)),
        'm4a': make('tone.m4a', '-i', str(wav), '-c:a', 'aac'),
        'flac': make('tone.flac', '-i', str(wav)),
        'mp4': mp4,
        'hevc': make('hevc.mp4', *TEST_PICTURE, '-c:v', 'libx265', '-x265-params', 'log-level=0'),
        'cover_mp3': make('cover.mp3', '-i', str(wav), *with_cover, *attached),
        'cover_m4a': make('cover.m4a', '-i', str(wav), *with_cover, '-c:a', 'aac', *attached),
        'ogg': make('tone.ogg', '-i', str(wav), '-c:a', 'libopus'),
        'alac': make('alac.m4a', '-i', str(wav), '-c:a', 'alac'),
        'adpcm': make('adpcm.wav', '-i', str(wav), '-c:a', 'adpcm_ms'),
        'mkv': make('clip.mkv', '-i', str(mp4), '-c', 'copy'),
        'mov': make('clip.mov', '-i', str(mp4), '-c', 'copy'),
        'mp3_video': make('mp3.mp4', '-i', str(mp4), '-c:v', 'copy', '-c:a', 'libmp3lame'),
        'avif': make('photo.avif', '-i', str(cover), '-c:v', 'libaom-av1', '-still-picture', '1'),
    }


@pytest.fixture
def library(tmp_path, monkeypatch):
    """The two media folders, which start empty."""
    for kind in ('audio', 'video'):
        (tmp_path / kind).mkdir()
        monkeypatch.setattr(settings.storage, f'{kind}_path', str(tmp_path / kind))
    return tmp_path


@pytest.fixture
def owner(authenticated_client, library):
    return Uploader(authenticated_client)


@pytest.fixture
def other(owner):
    return Uploader(_second_user(owner.web))


def _second_user(client) -> TestClient:
    reg = client.post('/auth/register', json={'username': 'user2', 'password': 'pass1234'})
    client.post(f'/auth/users/{reg.json()["id"]}/approve')
    client2 = TestClient(app)
    client2.post('/auth/login', json={'username': 'user2', 'password': 'pass1234'})
    return client2


class Uploader:
    """A user with the web UI's cookie, and a script holding their upload token."""

    def __init__(self, web: TestClient):
        self.web = web
        self.id = web.get('/auth/me').json()['id']
        token = web.post('/auth/tokens', json={'name': 'script', 'scope': 'upload'}).json()['token']
        self.headers = {'Authorization': f'Bearer {token}'}
        self.script = TestClient(app, raise_server_exceptions=False)

    def put(self, content, name='show.mp3', headers=None, **params):
        if isinstance(content, os.PathLike):
            content = content.read_bytes()
        return self.script.put(
            f'/uploads/{name}',
            content=content,
            params=params,
            headers={**self.headers, **(headers or {})},
        )

    def check(self, path):
        response = self.script.get(
            '/uploads/check', params={'sha256': _sha256(path)}, headers=self.headers
        )
        assert response.status_code == 200, response.text
        return response.json()

    def status(self, media_id):
        return self.script.get(f'/uploads/{media_id}', headers=self.headers)

    def delete(self, media_id, **params):
        response = self.web.delete(f'/media-details/{media_id}', params=params)
        assert response.status_code == 204, response.text


def _sha256(path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _rows(statement):
    with db.sync_session() as session:
        return list(session.execute(statement).scalars())


def _uploaded_rows() -> list[MediaDetails]:
    return _rows(select(MediaDetails).where(MediaDetails.url.startswith('upload:')))


def _row(media_id) -> MediaDetails:
    return _rows(select(MediaDetails).where(MediaDetails.id == media_id))[0]


def _upload_tasks() -> list[TaskRecord]:
    return _rows(select(TaskRecord).where(TaskRecord.task_type == TaskType.MEDIA_CONVERSION))


def _access(media_id) -> set[int]:
    return set(_rows(select(MediaAccess.user_id).where(MediaAccess.media_details_id == media_id)))


def _set(model, condition, **values) -> None:
    with db.sync_session() as session:
        session.execute(update(model).where(condition).values(**values))


def _add(*rows) -> None:
    with db.sync_session() as session:
        session.add_all(rows)


def _limit(user, limit) -> None:
    _set(User, User.id == user.id, storage_limit_bytes=limit)


def _files(library) -> list[str]:
    return sorted(str(path.relative_to(library)) for path in library.rglob('*') if path.is_file())


def _stored(response) -> dict:
    assert response.status_code == 201, response.text
    body = response.json()
    assert (body['status'], body['reason']) == ('complete', None)
    return body


def _skipped(response, reason) -> dict:
    assert response.status_code == 200, response.text
    body = response.json()
    assert (body['status'], body['reason'], body['task_id']) == ('skipped', reason, None)
    return body


def _hand_over(owner, other, media_id) -> None:
    """The uploader deletes an item somebody else has too, so it becomes theirs."""
    _add(MediaAccess(user_id=other.id, media_details_id=media_id, source_type='direct'))
    owner.delete(media_id)
    assert _row(media_id).owner_id == other.id


@requires_ffmpeg
@pytest.mark.parametrize(
    ('sample', 'kind', 'extension', 'content_types'),
    [
        ('mp3', 'AUDIO', 'mp3', {'audio/mpeg'}),
        ('m4a', 'AUDIO', 'm4a', {'audio/mp4', 'video/mp4'}),
        ('flac', 'AUDIO', 'flac', {'audio/flac'}),
        ('wav', 'AUDIO', 'wav', {'audio/wav'}),
        ('mp4', 'VIDEO', 'mp4', {'video/mp4'}),
        ('hevc', 'VIDEO', 'mp4', {'video/mp4'}),
    ],
)
def test_a_file_that_plays_everywhere_is_stored_unchanged(
    owner, samples, sample, kind, extension, content_types
):
    sent = samples[sample].read_bytes()

    body = _stored(owner.put(sent, name='My show.bin', channel='Some Site'))

    assert body['media_type'] == kind
    row = _row(body['media_details_id'])
    assert row.url == upload_url(owner.id, hashlib.sha256(sent).hexdigest())
    assert (row.status, row.owner_id) == (TaskStatus.COMPLETE, owner.id)
    assert row.file_size_bytes == len(sent)
    assert row.duration == pytest.approx(2, abs=0.3)
    assert row.downloaded_at is not None
    assert _access(row.id) == {owner.id}
    folder = settings.storage.video_path if kind == 'VIDEO' else settings.storage.audio_path
    assert os.path.dirname(row.file_path) == os.path.join(folder, 'Some Site')
    assert os.path.basename(row.file_path).startswith('My show [')
    assert row.file_path.endswith(f'].{extension}')

    played = owner.web.get(f'/media/{row.id}')
    assert played.status_code == 200
    assert played.content == sent
    assert played.headers['content-type'] in content_types
    assert row.id in {item['id'] for item in owner.web.get('/media-details').json()['records']}


@requires_ffmpeg
def test_a_stored_upload_shows_in_the_tasks_tab(owner, samples):
    body = _stored(owner.put(samples['mp3'], channel='Some Site'))

    [task] = _upload_tasks()
    assert task.task_id == body['task_id']
    assert (task.status, task.status_message) == (TaskStatus.COMPLETE, 'Uploaded')
    assert (task.title, task.channel, task.user_id) == ('show', 'Some Site', owner.id)
    assert (task.percent_complete, task.media_type) == (100, MediaType.AUDIO)


@requires_ffmpeg
@pytest.mark.parametrize(
    ('name', 'params', 'title', 'channel'),
    [
        ('show.mp3', {}, 'show', None),
        ('show.mp3', {'title': ' My title ', 'channel': ' My site '}, 'My title', 'My site'),
        ('show.mp3', {'title': ' ', 'channel': ' '}, 'show', None),
        ('Dr. No part 1.5.mp3', {}, 'Dr. No part 1.5', None),
        ('Mr. Nobody', {}, 'Mr. Nobody', None),
        ('.mp3', {}, 'Untitled', None),
        ('%20.mp3', {}, 'Untitled', None),
        ('a%00b.mp3', {}, 'ab', None),
        ('%E3%83%A9%E3%82%B8%E3%82%AA.mp3', {}, 'ラジオ', None),
    ],
)
def test_title_and_channel(owner, samples, name, params, title, channel):
    body = _stored(owner.put(samples['cover_mp3'], name=name, **params))

    assert (body['title'], body['channel']) == (title, channel)
    row = _row(body['media_details_id'])
    assert (row.title, row.channel) == (title, channel)
    folder = channel or 'Unknown'
    assert os.path.dirname(row.file_path) == os.path.join(settings.storage.audio_path, folder)


@requires_ffmpeg
def test_names_never_lead_out_of_the_library(owner, samples, library):
    body = _stored(owner.put(samples['mp3'], title='../../%(ext)s', channel='../..'))

    path = _row(body['media_details_id']).file_path
    assert os.path.dirname(os.path.realpath(path)) == str(library / 'audio' / 'Unknown')
    assert path.endswith('].mp3')


@requires_ffmpeg
def test_a_title_longer_than_a_file_name_can_be(owner, samples):
    title = 'x' * 400

    body = _stored(owner.put(samples['cover_mp3'], title=title))

    row = _row(body['media_details_id'])
    assert row.title == title
    assert os.path.isfile(row.file_path)
    assert os.path.isfile(row.thumbnail_path)


@requires_ffmpeg
@pytest.mark.parametrize('sample', ['cover_mp3', 'cover_m4a', 'mp4'])
def test_the_cover_or_a_frame_becomes_the_thumbnail(owner, samples, sample):
    body = _stored(owner.put(samples[sample]))

    assert body['media_type'] == ('VIDEO' if sample == 'mp4' else 'AUDIO')
    thumbnail = owner.web.get(f'/media/{body["media_details_id"]}/thumbnail')
    assert thumbnail.status_code == 200
    assert thumbnail.content.startswith(b'\xff\xd8\xff')
    row = _row(body['media_details_id'])
    assert row.thumbnail_path == os.path.splitext(row.file_path)[0] + '.thumb.jpg'


@requires_ffmpeg
def test_a_failed_thumbnail_does_not_fail_the_upload(owner, samples, monkeypatch):
    def timeout(*args, **kwargs):
        raise subprocess.TimeoutExpired(args[0], 1)

    monkeypatch.setattr(upload_service, 'extract_thumbnail', media_probe.extract_thumbnail)
    probed = media_probe.probe_media(str(samples['mp4']))
    monkeypatch.setattr(upload_service, 'probe_media', lambda path: probed)
    monkeypatch.setattr(media_probe.subprocess, 'run', timeout)

    body = _stored(owner.put(samples['mp4']))

    assert _row(body['media_details_id']).thumbnail_path is None


@requires_ffmpeg
def test_a_video_gets_its_preview_sprites_and_audio_does_not(owner, samples):
    video = _stored(owner.put(samples['mp4']))
    _stored(owner.put(samples['mp3']))

    [sprites] = _rows(select(TaskRecord).where(TaskRecord.task_type == TaskType.SPRITE_GENERATION))
    assert sprites.download_job_url == _row(video['media_details_id']).url
    assert sprites.user_id == owner.id


@requires_ffmpeg
def test_a_failed_sprite_dispatch_does_not_fail_the_upload(owner, samples, monkeypatch):
    def broken(*args, **kwargs):
        raise RuntimeError

    monkeypatch.setattr(upload_service, 'sync_submit_sprites_job', broken)

    body = _stored(owner.put(samples['mp4']))

    assert os.path.isfile(_row(body['media_details_id']).file_path)


@requires_ffmpeg
def test_nothing_stays_in_staging_after_a_stored_or_skipped_upload(owner, samples, library):
    _stored(owner.put(samples['cover_mp3']))
    _skipped(owner.put(samples['cover_mp3']), 'in_library')

    names = _files(library)
    assert len(names) == 2
    assert all(name.startswith('audio/Unknown/show [') for name in names)


@requires_ffmpeg
def test_two_users_who_send_the_same_file_get_an_item_each(owner, other, samples):
    mine = _stored(owner.put(samples['mp3']))
    theirs = _stored(other.put(samples['mp3']))

    assert mine['media_details_id'] != theirs['media_details_id']
    assert other.web.get(f'/media/{mine["media_details_id"]}').status_code == 404
    assert _row(mine['media_details_id']).file_path != _row(theirs['media_details_id']).file_path


@requires_ffmpeg
@pytest.mark.parametrize('again', [False, True])
def test_a_file_in_the_library_is_skipped(owner, samples, again):
    assert owner.check(samples['mp3']) == {
        'known': False,
        'reason': None,
        'media_details_id': None,
        'title': None,
    }
    first = _stored(owner.put(samples['mp3'], channel='Site'))

    second = _skipped(owner.put(samples['mp3'], name='other.mp3', again=again), 'in_library')

    assert second['media_details_id'] == first['media_details_id']
    assert (second['title'], second['channel'], second['media_type']) == ('show', 'Site', 'AUDIO')
    assert len(_uploaded_rows()) == len(_upload_tasks()) == 1
    assert owner.check(samples['mp3']) == {
        'known': True,
        'reason': 'in_library',
        'media_details_id': first['media_details_id'],
        'title': 'show',
    }


@requires_ffmpeg
@pytest.mark.parametrize('again', [False, True])
def test_an_upload_still_being_worked_on_is_skipped(owner, samples, again):
    media_id = _stored(owner.put(samples['mp3']))['media_details_id']
    _set(MediaDetails, MediaDetails.id == media_id, status=TaskStatus.IN_PROGRESS)

    _skipped(owner.put(samples['mp3'], again=again), 'in_progress')

    assert owner.check(samples['mp3'])['reason'] == 'in_progress'


@requires_ffmpeg
@pytest.mark.parametrize('status', [TaskStatus.FAILED, TaskStatus.CANCELLED])
def test_a_failed_or_cancelled_upload_does_not_count(owner, samples, status):
    _add(
        MediaDetails(
            url=upload_url(owner.id, _sha256(samples['mp3'])),
            media_type=MediaType.VIDEO,
            title='old',
            status=status,
            owner_id=owner.id,
        )
    )
    [old] = _uploaded_rows()
    assert owner.check(samples['mp3'])['known'] is False

    body = _stored(owner.put(samples['mp3']))

    assert (body['media_details_id'], body['title']) == (old.id, 'show')
    assert _row(old.id).media_type == MediaType.AUDIO


@requires_ffmpeg
def test_a_deleted_upload_comes_back_only_when_asked_for_again(owner, samples, library):
    media_id = _stored(owner.put(samples['mp3']))['media_details_id']
    owner.delete(media_id)
    assert _files(library) == []

    _skipped(owner.put(samples['mp3']), 'deleted')
    assert owner.check(samples['mp3'])['reason'] == 'deleted'
    assert _files(library) == []

    body = _stored(owner.put(samples['mp3'], again=True))

    assert body['media_details_id'] == media_id
    assert len(_uploaded_rows()) == 1
    assert _access(media_id) == {owner.id}
    assert owner.web.get(f'/media/{media_id}').content == samples['mp3'].read_bytes()


@requires_ffmpeg
def test_a_transcript_only_upload_gets_its_file_back_and_keeps_its_transcript(
    owner, samples, library
):
    media_id = _stored(owner.put(samples['cover_mp3'], channel='Site'))['media_details_id']
    _add(TranscriptBlock(media_details_id=media_id, start_time=0, end_time=2, text='hello'))
    owner.delete(media_id, keep='TRANSCRIPT')
    assert _row(media_id).media_type == MediaType.TRANSCRIPT

    _skipped(owner.put(samples['cover_mp3']), 'deleted')
    body = _stored(owner.put(samples['cover_mp3'], name='renamed.mp3', again=True))

    assert body['media_details_id'] == media_id
    assert (body['title'], body['channel'], body['media_type']) == ('show', 'Site', 'AUDIO')
    row = _row(media_id)
    assert row.dismissed_media_types == []
    assert owner.web.get(f'/media/{media_id}').content == samples['cover_mp3'].read_bytes()
    blocks = _rows(select(TranscriptBlock).where(TranscriptBlock.media_details_id == media_id))
    assert [block.text for block in blocks] == ['hello']
    assert len(_files(library)) == 2
    assert os.path.isfile(row.thumbnail_path)


@requires_ffmpeg
def test_an_upload_without_a_transcript_stays_in_the_library_when_one_was_to_be_kept(
    owner, samples
):
    media_id = _stored(owner.put(samples['mp3']))['media_details_id']
    owner.delete(media_id, keep='TRANSCRIPT')
    assert _row(media_id).media_type == MediaType.AUDIO

    _skipped(owner.put(samples['mp3']), 'in_library')
    assert owner.web.get(f'/media/{media_id}').content == samples['mp3'].read_bytes()


@requires_ffmpeg
def test_an_upload_that_moved_to_another_owner(owner, other, samples, library):
    media_id = _stored(owner.put(samples['mp3']))['media_details_id']
    _hand_over(owner, other, media_id)
    path = _row(media_id).file_path

    _skipped(owner.put(samples['mp3']), 'deleted')
    assert _access(media_id) == {other.id}
    assert owner.status(media_id).json()['status'] == 'deleted'

    body = _skipped(owner.put(samples['mp3'], again=True), 'in_library')

    assert body['media_details_id'] == media_id
    assert _access(media_id) == {owner.id, other.id}
    assert _row(media_id).owner_id == other.id
    assert _files(library) == [os.path.relpath(path, library)]
    assert owner.web.get(f'/media/{media_id}').status_code == 200
    _skipped(owner.put(samples['mp3']), 'in_library')
    assert len(_upload_tasks()) == 1


@requires_ffmpeg
def test_an_upload_its_next_owner_deleted_belongs_to_whoever_sends_it_again(owner, other, samples):
    media_id = _stored(owner.put(samples['mp3']))['media_details_id']
    _hand_over(owner, other, media_id)
    other.delete(media_id)

    _stored(owner.put(samples['mp3'], again=True))

    assert _row(media_id).owner_id == owner.id
    assert _access(media_id) == {owner.id}


@requires_ffmpeg
def test_a_transcript_its_next_owner_kept_stays_visible_to_them(owner, other, samples):
    media_id = _stored(owner.put(samples['mp3']))['media_details_id']
    _hand_over(owner, other, media_id)
    _add(TranscriptBlock(media_details_id=media_id, start_time=0, end_time=2, text='hello'))
    other.delete(media_id, keep='TRANSCRIPT')

    _stored(owner.put(samples['mp3'], again=True))

    assert _row(media_id).owner_id == owner.id
    assert _access(media_id) == {owner.id, other.id}


@requires_ffmpeg
@pytest.mark.parametrize('deleted_before', [False, True])
def test_two_identical_uploads_at_once_make_one_item(
    owner, samples, library, monkeypatch, deleted_before
):
    if deleted_before:
        owner.delete(_stored(owner.put(samples['cover_mp3']))['media_details_id'])
    tasks_before = len(_upload_tasks())
    both_ready = threading.Barrier(2, timeout=20)
    store = uploads_repo.sync_store_upload

    def store_together(upload, *, place_file, **options):
        def place_once_the_other_has_looked():
            time.sleep(1)
            return place_file()

        both_ready.wait()
        return store(upload, place_file=place_once_the_other_has_looked, **options)

    monkeypatch.setattr(uploads_repo, 'sync_store_upload', store_together)
    responses = []
    threads = [
        threading.Thread(
            target=lambda: responses.append(owner.put(samples['cover_mp3'], again=deleted_before))
        )
        for _ in range(2)
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    won, lost = sorted(responses, key=lambda response: -response.status_code)
    won, lost = _stored(won), _skipped(lost, 'in_library')
    assert won['media_details_id'] == lost['media_details_id']
    [row] = _uploaded_rows()
    assert len(_upload_tasks()) == tasks_before + 1
    assert owner.web.get(f'/media/{row.id}').content == samples['cover_mp3'].read_bytes()
    assert len(_files(library)) == 2


@requires_ffmpeg
@pytest.mark.parametrize('sample', ['ogg', 'alac', 'adpcm', 'mkv', 'mov', 'mp3_video'])
def test_other_real_media_is_converted(owner, samples, library, sample):
    response = owner.put(samples[sample], name='show.mp3')

    assert response.status_code == 201, response.text
    body = response.json()
    assert (body['status'], body['reason'], body['title']) == ('converting', None, 'show')
    [task] = _upload_tasks()
    assert (task.task_id, task.status) == (body['task_id'], TaskStatus.QUEUED)
    assert _files(library) == [f'audio/.uploads/{task.task_id}']
    assert owner.status(body['media_details_id']).json()['status'] == 'converting'


@requires_ffmpeg
@pytest.mark.parametrize('sample', ['png', 'avif'])
def test_a_picture_is_not_media(owner, samples, library, sample):
    response = owner.put(samples[sample], name='show.mp4')

    assert response.status_code == 415
    assert NOT_MEDIA in response.json()['detail']
    assert _files(library) == []


@requires_ffmpeg
@pytest.mark.parametrize('content', [b'hello there', b'<html><body>Not found</body></html>'])
def test_a_file_that_is_no_media_is_refused(owner, library, content):
    response = owner.put(content, name='show.mp3')

    assert response.status_code == 415
    assert NOT_MEDIA in response.json()['detail']
    assert _files(library) == []


@requires_ffmpeg
@pytest.mark.parametrize(
    'playlist',
    [
        '#EXTM3U\n#EXT-X-TARGETDURATION:10\n#EXTINF:2,\n{target}\n#EXT-X-ENDLIST\n',
        "ffconcat version 1.0\nfile '{target}'\n",
    ],
)
@pytest.mark.parametrize('remote', [True, False])
def test_a_playlist_never_makes_the_app_open_what_it_names(
    owner, samples, library, playlist, remote
):
    with socket.create_server(('127.0.0.1', 0)) as server:
        server.setblocking(False)
        target = f'http://127.0.0.1:{server.getsockname()[1]}/a.mp3' if remote else samples['mp3']

        response = owner.put(playlist.format(target=target).encode(), name='show.mp3')

        with pytest.raises(BlockingIOError):
            server.accept()
    assert response.status_code == 415
    assert NOT_MEDIA in response.json()['detail']
    assert _files(library) == []
    assert _uploaded_rows() == []


def test_the_probe_opens_local_files_of_media_formats_only(monkeypatch):
    commands = []

    def record(command, **kwargs):
        commands.append(command)
        return subprocess.CompletedProcess(command, 1, b'', b'')

    monkeypatch.setattr(media_probe.subprocess, 'run', record)
    media_probe.probe_media('/x/a')
    probe = media_probe.MediaProbe(
        formats=frozenset({'mp3'}), brand='', duration=2, audio=('mp3',), video=(), cover=1
    )
    media_probe.extract_thumbnail('/x/a', probe, '/x/b')

    assert len(commands) == 2
    for command in commands:
        source = command.index('file:/x/a')
        assert command.index('-protocol_whitelist') < source
        assert command[command.index('-protocol_whitelist') + 1] == 'file'
        formats = command[command.index('-format_whitelist') + 1].split(',')
        assert command.index('-format_whitelist') < source
        assert not {'hls', 'concat', 'dash', 'image2', 'png_pipe', 'sdp', 'rtsp'} & set(formats)


@pytest.mark.parametrize('chunks', [b'', iter([b''])])
def test_an_empty_body_is_refused(owner, library, chunks):
    response = owner.put(chunks if isinstance(chunks, bytes) else (c for c in chunks))

    assert response.status_code == 400
    assert 'empty' in response.json()['detail']
    assert _files(library) == []


def _full_disk(*args, **kwargs):
    raise OSError(errno.ENOSPC, 'No space left on device')


@requires_ffmpeg
@pytest.mark.parametrize('place', ['aiofiles.open', 'shutil.move', 'os.makedirs'])
def test_a_full_disk_is_named(owner, samples, library, monkeypatch, place):
    (library / 'audio' / '.uploads').mkdir()
    real_makedirs = os.makedirs
    replacement = _full_disk
    if place == 'os.makedirs':

        def replacement(path, **kwargs):
            return real_makedirs(path, **kwargs) if '.uploads' in path else _full_disk()

    monkeypatch.setattr(f'services.uploads.{place}', replacement)

    response = owner.put(samples['mp3'])

    assert response.status_code == 507
    assert 'disk is full' in response.json()['detail']
    assert _files(library) == []
    assert _uploaded_rows() == []


@requires_ffmpeg
@pytest.mark.parametrize('step', ['os.replace', 'move_thumbnail'])
def test_a_failure_while_storing_leaves_neither_a_file_nor_a_row(
    owner, samples, library, monkeypatch, step
):
    def broken(*args, **kwargs):
        raise RuntimeError

    monkeypatch.setattr(f'services.uploads.{step}', broken)

    response = owner.put(samples['cover_mp3'])

    assert response.status_code == 500
    assert _files(library) == []
    assert _uploaded_rows() == []
    assert _upload_tasks() == []


async def _put_over_asgi(user, receive) -> tuple[int, dict]:
    """PUT with the messages of `receive`, which TestClient would read all at once."""
    sent = []

    async def send(message):
        sent.append(message)

    await app(
        {
            'type': 'http',
            'method': 'PUT',
            'path': '/uploads/show.mp3',
            'raw_path': b'/uploads/show.mp3',
            'query_string': b'',
            'headers': [(b'authorization', user.headers['Authorization'].encode())],
            'client': ('testclient', 1),
            'server': ('testserver', 80),
            'scheme': 'http',
            'http_version': '1.1',
        },
        receive,
        send,
    )
    body = b''.join(message.get('body', b'') for message in sent)
    return sent[0]['status'], json.loads(body)


async def test_a_client_that_hangs_up_leaves_nothing(owner, library):
    messages = [
        {'type': 'http.request', 'body': b'x' * 5000, 'more_body': True},
        {'type': 'http.disconnect'},
    ]
    staged = []

    async def receive():
        if len(messages) == 1:
            staged.extend(_files(library))
        return messages.pop(0) if messages else {'type': 'http.disconnect'}

    await _put_over_asgi(owner, receive)

    assert len(staged) == 1
    assert staged[0].startswith('audio/.uploads/')
    assert not staged[0].endswith('.part')
    assert _files(library) == []
    assert _uploaded_rows() == []


class Body:
    """A body that knows whether the app has asked for it."""

    def __init__(self, content):
        self.content = content
        self.was_read = False

    def stream(self):
        self.was_read = True
        yield self.content


def _assert_over_limit(response, limit, used) -> None:
    assert response.status_code == 403
    assert response.json()['detail'] == {
        'message': 'Storage limit reached',
        'storage_used_bytes': used,
        'storage_limit_bytes': limit,
    }


def test_a_user_at_the_limit_is_refused_before_the_body_is_read(owner, library):
    _limit(owner, 0)
    body = Body(b'x' * 10)

    _assert_over_limit(owner.put(body.stream()), 0, 0)

    assert not body.was_read


def test_a_file_announced_as_too_big_is_refused_before_the_body_is_read(owner, library):
    _limit(owner, 1000)
    body = Body(b'x' * 1001)

    response = owner.put(body.stream(), headers={'Content-Length': '1001'})

    _assert_over_limit(response, 1000, 0)
    assert not body.was_read


async def test_a_file_is_refused_as_soon_as_it_goes_over_the_limit(owner, library):
    _limit(owner, 1000)
    received = 0

    async def receive():
        nonlocal received
        received += 1
        return {'type': 'http.request', 'body': b'x' * 600, 'more_body': received < 10}

    status, body = await _put_over_asgi(owner, receive)

    assert (status, body['detail']['message']) == (403, 'Storage limit reached')
    assert received == 2
    assert _files(library) == []


@requires_ffmpeg
def test_uploads_count_towards_the_limit(owner, samples):
    size = samples['mp3'].stat().st_size
    _limit(owner, size)

    _stored(owner.put(samples['mp3']))

    _assert_over_limit(owner.put(samples['wav']), size, size)
    refused = owner.web.post('/ytdl/', json={'url': 'https://youtu.be/abc', 'media_type': 'AUDIO'})
    _assert_over_limit(refused, size, size)


@requires_ffmpeg
def test_room_used_up_during_the_upload_counts(owner, samples, library, monkeypatch):
    size = samples['mp3'].stat().st_size
    _limit(owner, size + 10)
    probe = upload_service.probe_media

    def meanwhile_another_lands(path):
        _add(
            MediaDetails(
                url='https://example.com/meanwhile',
                media_type=MediaType.AUDIO,
                status=TaskStatus.COMPLETE,
                file_size_bytes=size,
                owner_id=owner.id,
            )
        )
        return probe(path)

    monkeypatch.setattr(upload_service, 'probe_media', meanwhile_another_lands)

    _assert_over_limit(owner.put(samples['mp3']), size + 10, size)
    assert _files(library) == []


@pytest.mark.parametrize('sha256', ['', 'abc', 'g' * 64, 'a' * 65])
def test_check_wants_a_sha256(owner, sha256):
    response = owner.script.get('/uploads/check', params={'sha256': sha256}, headers=owner.headers)

    assert response.status_code == 422


@requires_ffmpeg
def test_check_takes_capitals(owner, samples):
    _stored(owner.put(samples['mp3']))

    response = owner.script.get(
        '/uploads/check', params={'sha256': _sha256(samples['mp3']).upper()}, headers=owner.headers
    )

    assert response.json()['known'] is True


@requires_ffmpeg
def test_check_knows_only_what_this_user_sent(owner, other, samples):
    _stored(owner.put(samples['mp3']))

    assert other.check(samples['mp3'])['known'] is False


@requires_ffmpeg
def test_the_status_of_an_upload(owner, samples):
    media_id = _stored(owner.put(samples['mp3'], channel='Site'))['media_details_id']

    assert owner.status(media_id).json() == {
        'media_details_id': media_id,
        'title': 'show',
        'channel': 'Site',
        'media_type': 'AUDIO',
        'status': 'complete',
        'message': 'Uploaded',
        'transcript': None,
    }


@requires_ffmpeg
@pytest.mark.parametrize(
    ('stored', 'shown'),
    [
        (TaskStatus.QUEUED, 'converting'),
        (TaskStatus.IN_PROGRESS, 'converting'),
        (TaskStatus.FAILED, 'failed'),
        (TaskStatus.CANCELLED, 'cancelled'),
        (TaskStatus.DELETED, 'deleted'),
    ],
)
def test_the_status_names(owner, samples, stored, shown):
    media_id = _stored(owner.put(samples['mp3']))['media_details_id']
    _set(MediaDetails, MediaDetails.id == media_id, status=stored)

    assert owner.status(media_id).json()['status'] == shown


@requires_ffmpeg
def test_the_status_route_answers_only_for_the_users_own_uploads(owner, other, samples):
    media_id = _stored(owner.put(samples['mp3']))['media_details_id']
    _add(MediaAccess(user_id=other.id, media_details_id=media_id, source_type='direct'))
    downloaded = 1
    assert owner.web.get(f'/media-details/{downloaded}').status_code == 200

    refused = [owner.status(downloaded), other.status(media_id), owner.status(999999)]

    assert [response.status_code for response in refused] == [404, 404, 404]
    assert len({response.text for response in refused}) == 1


@pytest.mark.parametrize(
    ('method', 'path'),
    [
        ('PUT', '/uploads/show.mp3'),
        ('GET', f'/uploads/check?sha256={"a" * 64}'),
        ('GET', '/uploads/1'),
    ],
)
def test_every_route_wants_an_upload_token(owner, method, path):
    assert owner.web.request(method, path).status_code == 401
