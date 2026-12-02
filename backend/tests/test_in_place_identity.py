"""One item is one row: every change of its type keeps the row's id, and with it everything
users hung off the item (tags, ratings, resume positions, play history, clips, shares).

These run the real entry points (the routes, filter → populate → chain, the download body
and its hooks under the job wrapper); only yt-dlp and Whisper are stood in for.
"""

import contextlib
import os
import threading
import uuid
from types import SimpleNamespace

import pytest
from sqlmodel import select

from config import settings
from database import db
from models import (
    Clip,
    MediaAccess,
    MediaDetails,
    MediaRating,
    MediaTag,
    MediaType,
    PlaybackState,
    PlaylistMedia,
    PlaySession,
    SourceType,
    Subscription,
    Tag,
    TaskRecord,
    TaskStatus,
    TranscriptBlock,
    User,
    utc_now,
)
from orchestrator import DOWNLOAD_JOB, TRANSCRIPT_JOB, JobCancelled, wrapper
from orchestrator.hooks import DownloadHooks, TranscriptHooks
from orchestrator.jobs import JobDefinition, JobSpec
from repositories import task_records as tr_repo
from schemas import SubscriptionDTO
from tasks import downloads
from tasks import media as media_tasks
from ytdlp.files import find_staged_audio, transcript_staging_base

URL = 'https://www.youtube.com/watch?v=inPlaceItem'


# ------------------------------------------------------------------ the stand-ins


class _Fakes:
    """What the stand-in yt-dlp and Whisper do; tests flip these to make a stage fail."""

    def __init__(self):
        self.download_error: BaseException | None = None
        self.transcribe_error: BaseException | None = None
        self.captions = True


class FakeYoutubeDL:
    """yt-dlp, writing what a download or a captions pass would and nothing else."""

    state: _Fakes

    def __init__(self, opts):
        self.opts = opts
        self.post_processors = []

    def __enter__(self):
        return self

    def __exit__(self, *_exc):
        return False

    def add_post_processor(self, pp):
        self.post_processors.append(pp)

    def extract_info(self, _url, download=False):
        return {'id': 'inPlaceItem', 'title': 'A Talk', 'duration': 60}

    def _write(self, ext):
        if self.state.download_error is not None:
            raise self.state.download_error
        path = self.opts['outtmpl'].replace('%(ext)s', ext)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, 'wb') as f:
            f.write(b'media')
        for pp in self.post_processors:
            pp.run({'filepath': path})

    def process_ie_result(self, _info, download=True):
        if self.opts.get('skip_download'):
            if self.state.download_error is not None:
                raise self.state.download_error
            if self.state.captions:
                base = self.opts['outtmpl'].replace('.%(ext)s', '')
                with open(f'{base}.en.vtt', 'w', encoding='utf-8') as f:
                    f.write('WEBVTT\n\n00:00:00.000 --> 00:00:02.000\nhello there\n')
            return
        self._write('m4a' if self.opts.get('save_path', '').endswith('.transcript-only') else 'mp4')

    def download(self, _urls):
        self._write('m4a')


@pytest.fixture
def fakes(monkeypatch, tmp_path):
    monkeypatch.setattr(settings.storage, 'audio_path', str(tmp_path / 'audio'))
    monkeypatch.setattr(settings.storage, 'video_path', str(tmp_path / 'video'))
    os.makedirs(tmp_path / 'audio', exist_ok=True)
    os.makedirs(tmp_path / 'video', exist_ok=True)
    state = _Fakes()

    def fake_save_thumbnail(_image_url, dest):
        os.makedirs(os.path.dirname(dest), exist_ok=True)
        with open(dest, 'wb') as f:
            f.write(b'jpeg')
        return dest

    monkeypatch.setattr(FakeYoutubeDL, 'state', state, raising=False)
    monkeypatch.setattr(downloads, 'YoutubeDL', FakeYoutubeDL)
    monkeypatch.setattr(downloads, 'cookie_session', lambda **_k: contextlib.nullcontext(None))
    monkeypatch.setattr(downloads, 'save_thumbnail', fake_save_thumbnail)
    monkeypatch.setattr('ytdlp.files.save_thumbnail', fake_save_thumbnail)
    monkeypatch.setattr(
        downloads,
        'download_thumbnail',
        lambda _u, path: fake_save_thumbnail(None, os.path.splitext(path)[0] + '.thumb.jpg'),
    )
    return state


@pytest.fixture
def dispatched(monkeypatch):
    """Chains the code dispatches, kept to be run here instead of on the lanes."""
    chains: list[dict] = []
    monkeypatch.setattr(tr_repo, 'dispatch_download_chain', lambda **kw: chains.append(kw))
    return chains


@pytest.fixture
def submitted(monkeypatch):
    """Pipeline jobs POST /ytdl/ hands the orchestrator."""
    jobs: list[dict] = []

    async def record(spec):
        jobs.extend(spec.args[0])
        return 'job-id'

    monkeypatch.setattr('routers.ytdl_router.orch.submit', record)
    return jobs


def _handle():
    return SimpleNamespace(cancel_event=threading.Event(), child_process=None, shutdown=False)


def _transcribe_body(state: _Fakes):
    def body(ctx, md: dict):
        if state.transcribe_error is not None:
            raise state.transcribe_error
        staged = os.path.isfile(f'{transcript_staging_base(md["url"])}.en.vtt')
        audio = md.get('file_path') or find_staged_audio(md['url'])
        assert staged or audio, 'the transcript job must find what its download staged'
        with db.sync_session() as session:
            session.add(
                TranscriptBlock(media_details_id=md['id'], start_time=0, end_time=2, text='hello')
            )

    return body


def _run_chains(chains: list[dict], state: _Fakes) -> list:
    """Run each dispatched chain as the lanes would: download, then its transcript."""
    outcomes = []
    while chains:
        chain = chains.pop(0)
        download = JobDefinition(
            name=DOWNLOAD_JOB, fn=downloads.run_download_job, hooks_factory=DownloadHooks
        )
        outcome = wrapper.run_job_sync(
            download,
            JobSpec(
                job_name=DOWNLOAD_JOB,
                args=(chain['download_data'],),
                task_id=chain['download_task_id'],
                user_id=chain.get('user_id'),
            ),
            _handle(),
        )
        outcomes.append(outcome)
        transcript_task_id = chain.get('transcript_task_id')
        if transcript_task_id and outcome.kind == wrapper.SUCCESS and not outcome.skip_downstream:
            transcript = JobDefinition(
                name=TRANSCRIPT_JOB, fn=_transcribe_body(state), hooks_factory=TranscriptHooks
            )
            outcomes.append(
                wrapper.run_job_sync(
                    transcript,
                    JobSpec(
                        job_name=TRANSCRIPT_JOB,
                        args=(outcome.retval,),
                        task_id=transcript_task_id,
                        user_id=chain.get('user_id'),
                    ),
                    _handle(),
                )
            )
    return outcomes


def _pipeline(jobs: list[dict]) -> None:
    """The direct and subscription pipelines' own steps: filter, then populate each job."""
    for job in media_tasks.filter_completed_downloads_impl(jobs):
        result = media_tasks.populate_media_details_impl(job)
        if result:
            media_tasks.create_download_and_transcript_chains_impl(result)


# ------------------------------------------------------------------ the item and its users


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


def _user_id(client) -> int:
    return client.get('/auth/me').json()['id']


def _seed_item(owner_id: int, other_id: int, media_type=MediaType.STREAM, **kw) -> MediaDetails:
    """A COMPLETE item with something of everything users hang off one."""
    (item,) = _add(
        MediaDetails(
            url=URL,
            media_type=media_type,
            title='A Talk',
            channel='Lectures',
            duration=60,
            status=TaskStatus.COMPLETE,
            owner_id=owner_id,
            **kw,
        )
    )
    (owner_tag, other_tag) = _add(
        Tag(user_id=owner_id, name='keep'), Tag(user_id=other_id, name='later')
    )
    now = utc_now()
    _add(
        MediaAccess(user_id=owner_id, media_details_id=item.id),
        MediaAccess(
            user_id=other_id,
            media_details_id=item.id,
            source_type=SourceType.SUBSCRIPTION,
            source_id=0,
        ),
        MediaTag(user_id=owner_id, media_details_id=item.id, tag_id=owner_tag.id),
        MediaTag(user_id=other_id, media_details_id=item.id, tag_id=other_tag.id),
        MediaRating(user_id=owner_id, media_details_id=item.id, rating=4),
        MediaRating(user_id=other_id, media_details_id=item.id, rating=2),
        PlaybackState(
            user_id=owner_id, media_details_id=item.id, playback_position=12.5, last_accessed=now
        ),
        PlaySession(
            session_uuid=uuid.uuid4(),
            user_id=other_id,
            media_details_id=item.id,
            media_type=media_type,
            started_at=now,
            ended_at=now,
            source='embed',
        ),
        Clip(
            media_details_id=item.id,
            title='The good bit',
            start_time=1,
            end_time=5,
            media_type=MediaType.VIDEO,
            status=TaskStatus.COMPLETE,
            user_id=owner_id,
        ),
    )
    return item


def _snapshot(media_id: int) -> dict:
    """What users hang off an item, by user, without the row ids that hold it."""
    with db.sync_session() as session:

        def rows(stmt):
            return sorted(session.execute(stmt).all())

        return {
            'access': rows(
                select(MediaAccess.user_id, MediaAccess.source_type, MediaAccess.source_id).where(
                    MediaAccess.media_details_id == media_id
                )
            ),
            'tags': rows(
                select(MediaTag.user_id, MediaTag.tag_id).where(
                    MediaTag.media_details_id == media_id
                )
            ),
            'ratings': rows(
                select(MediaRating.user_id, MediaRating.rating).where(
                    MediaRating.media_details_id == media_id
                )
            ),
            'playback': rows(
                select(PlaybackState.user_id, PlaybackState.playback_position).where(
                    PlaybackState.media_details_id == media_id
                )
            ),
            'plays': rows(
                select(PlaySession.user_id, PlaySession.session_uuid).where(
                    PlaySession.media_details_id == media_id
                )
            ),
            'clips': rows(select(Clip.title).where(Clip.media_details_id == media_id)),
        }


def _rows_for_url() -> list[MediaDetails]:
    with db.sync_session() as session:
        rows = session.execute(select(MediaDetails).where(MediaDetails.url == URL)).scalars().all()
        for row in rows:
            session.expunge(row)
        return list(rows)


def _block_count(media_id: int) -> int:
    with db.sync_session() as session:
        return len(
            session.execute(
                select(TranscriptBlock.id).where(TranscriptBlock.media_details_id == media_id)
            ).all()
        )


def assert_same_item(expected_id: int, snapshot: dict) -> MediaDetails:
    """One row for the URL, the item's own, with every user's things still on it."""
    rows = _rows_for_url()
    assert [row.id for row in rows] == [expected_id], 'the item must stay one row'
    assert _snapshot(expected_id) == snapshot
    return rows[0]


# ------------------------------------------------------------------ the requests


def _generate(client, media_id: int):
    return client.post(f'/media-details/transcripts/{media_id}/create')


def _request(client, submitted, media_type: str, **overrides):
    response = client.post(
        '/ytdl/',
        json={
            'url': URL,
            'media_type': media_type,
            'audio_only': media_type == 'AUDIO',
            'generate_transcript': False,
            **overrides,
        },
    )
    jobs = list(submitted)
    submitted.clear()
    return response, jobs


# ------------------------------------------------------------------ round trip


def test_an_item_keeps_its_row_through_every_change(
    authenticated_client, fakes, dispatched, submitted
):
    owner_id = _user_id(authenticated_client)
    (other,) = _add(User(username='sharer', password_hash='x', is_approved=True))
    item = _seed_item(owner_id, other.id)
    snapshot = _snapshot(item.id)

    # Stream → transcript: the row's own Generate transcript.
    assert _generate(authenticated_client, item.id).status_code == 200
    _run_chains(dispatched, fakes)
    row = assert_same_item(item.id, snapshot)
    assert row.media_type == MediaType.TRANSCRIPT
    assert row.status == TaskStatus.COMPLETE
    assert row.file_path is None
    assert _block_count(item.id) == 1

    # Transcript → video: an ordinary download request for the URL.
    response, jobs = _request(authenticated_client, submitted, 'VIDEO')
    assert response.status_code == 201
    assert response.json()['in_place_media_details_id'] == item.id
    _pipeline(jobs)
    _run_chains(dispatched, fakes)
    row = assert_same_item(item.id, snapshot)
    assert row.media_type == MediaType.VIDEO
    assert row.file_path and os.path.isfile(row.file_path)
    assert _block_count(item.id) == 1, 'the transcript it had stays, untranscribed'
    video_file = row.file_path

    # Video → transcript: delete, keeping the transcript.
    response = authenticated_client.delete(f'/media-details/{item.id}?keep=TRANSCRIPT')
    assert response.status_code == 204
    row = assert_same_item(item.id, snapshot)
    assert row.media_type == MediaType.TRANSCRIPT
    assert row.file_path is None
    assert not os.path.exists(video_file)
    assert _block_count(item.id) == 1
    assert row.dismissed_media_types == ['VIDEO']

    # Transcript → stream: the transcript cell's X.
    response = authenticated_client.delete(f'/media-details/{item.id}/transcripts')
    assert response.status_code == 200
    assert response.json()['demoted'] is True
    row = assert_same_item(item.id, snapshot)
    assert row.media_type == MediaType.STREAM
    assert _block_count(item.id) == 0
    assert row.dismissed_media_types == ['TRANSCRIPT', 'VIDEO']


# ------------------------------------------------------------------ each entry point


@pytest.fixture
def item(authenticated_client):
    owner_id = _user_id(authenticated_client)
    (other,) = _add(User(username='sharer', password_hash='x', is_approved=True))
    return _seed_item(owner_id, other.id)


def test_generate_transcript_on_a_stream_indexes_it_in_place(
    authenticated_client, fakes, dispatched, item
):
    snapshot = _snapshot(item.id)

    response = _generate(authenticated_client, item.id)

    assert response.status_code == 200
    assert response.json()['status'] == 'QUEUED'
    # While it runs, the item is the stream it was.
    row = assert_same_item(item.id, snapshot)
    assert (row.media_type, row.status) == (MediaType.STREAM, TaskStatus.COMPLETE)
    _run_chains(dispatched, fakes)
    assert assert_same_item(item.id, snapshot).media_type == MediaType.TRANSCRIPT


@pytest.mark.parametrize('media_type', ['VIDEO', 'AUDIO', 'TRANSCRIPT'])
def test_a_download_request_changes_the_owners_item(
    authenticated_client, fakes, dispatched, submitted, item, media_type
):
    snapshot = _snapshot(item.id)

    response, jobs = _request(authenticated_client, submitted, media_type)
    assert response.status_code == 201
    _pipeline(jobs)
    # The placeholder the user watches is the chain's own download record.
    assert dispatched[0]['download_task_id'] == response.json()['task_id']
    _run_chains(dispatched, fakes)

    assert assert_same_item(item.id, snapshot).media_type == MediaType(media_type)


def test_the_browser_extension_changes_it_too(
    authenticated_client, fakes, dispatched, submitted, item
):
    snapshot = _snapshot(item.id)
    token = authenticated_client.post(
        '/auth/tokens', json={'name': 'browser', 'scope': 'extension'}
    ).json()['token']
    from fastapi.testclient import TestClient

    from main import app

    extension = TestClient(app)
    response = extension.post(
        '/ytdl/',
        json={'url': URL, 'media_type': 'VIDEO', 'audio_only': False},
        headers={'Authorization': f'Bearer {token}'},
    )
    assert response.status_code == 201
    _pipeline(list(submitted))
    _run_chains(dispatched, fakes)

    assert assert_same_item(item.id, snapshot).media_type == MediaType.VIDEO


def test_a_playlist_video_changes_it_and_joins_the_playlist_once_it_has_a_file(
    authenticated_client, fakes, dispatched, item
):
    snapshot = _snapshot(item.id)
    job = {
        'url': URL,
        'media_type': 'VIDEO',
        'user_id': item.owner_id,
        'playlist_name': 'Talks',
        'source_playlist_url': 'https://www.youtube.com/playlist?list=PLtalks',
    }

    _pipeline([job])
    with db.sync_session() as session:
        assert session.execute(select(PlaylistMedia)).first() is None, 'no file to play yet'
    _run_chains(dispatched, fakes)

    assert assert_same_item(item.id, snapshot).media_type == MediaType.VIDEO
    with db.sync_session() as session:
        (entry,) = session.execute(select(PlaylistMedia)).scalars().all()
        assert entry.media_details_id == item.id


def test_a_subscription_tick_changes_the_subscribers_item(
    authenticated_client, fakes, dispatched, item
):
    snapshot = _snapshot(item.id)
    (sub,) = _add(
        Subscription(
            url='https://www.youtube.com/@lectures',
            channel='Lectures',
            media_type=MediaType.AUDIO,
            audio_only=True,
            user_id=item.owner_id,
        )
    )
    job = {
        'url': URL,
        'media_type': 'AUDIO',
        'audio_only': True,
        'user_id': item.owner_id,
        'subscription_id': sub.id,
        'subscription': SubscriptionDTO.model_validate(sub).model_dump(mode='json'),
    }

    _pipeline([job])
    _run_chains(dispatched, fakes)

    assert assert_same_item(item.id, snapshot).media_type == MediaType.AUDIO


def test_startup_recovery_of_a_resolving_request_still_changes_it(
    authenticated_client, fakes, dispatched, submitted, item
):
    from orchestrator import recovery

    snapshot = _snapshot(item.id)
    response, _jobs = _request(authenticated_client, submitted, 'VIDEO')
    placeholder = response.json()['task_id']

    # A restart before populate ran: recovery resumes from the placeholder alone.
    record = tr_repo.sync_get_task_by_task_id(placeholder)
    spec = recovery.build_populate_spec(record)
    media_tasks.run_populate_media_details(None, *spec.args)
    _run_chains(dispatched, fakes)

    assert assert_same_item(item.id, snapshot).media_type == MediaType.VIDEO


# ------------------------------------------------------------------ failure and cancel


@pytest.mark.parametrize(
    'stage', ['staging', 'transcription'], ids=['download-fails', 'transcription-fails']
)
def test_indexing_that_fails_leaves_the_stream_as_it_was(
    authenticated_client, fakes, dispatched, item, stage
):
    snapshot = _snapshot(item.id)
    if stage == 'staging':
        fakes.download_error = RuntimeError('YouTube said no')
    else:
        fakes.transcribe_error = RuntimeError('Whisper fell over')

    _generate(authenticated_client, item.id)
    _run_chains(dispatched, fakes)

    row = assert_same_item(item.id, snapshot)
    assert (row.media_type, row.status) == (MediaType.STREAM, TaskStatus.COMPLETE)
    assert _block_count(item.id) == 0
    staging = os.path.dirname(transcript_staging_base(URL))
    assert not os.path.isdir(staging) or not os.listdir(staging)


@pytest.mark.parametrize('media_type', ['VIDEO', 'AUDIO'])
def test_a_download_that_fails_or_is_cancelled_leaves_the_item_as_it_was(
    authenticated_client, fakes, dispatched, submitted, item, media_type
):
    snapshot = _snapshot(item.id)
    for error in (RuntimeError('403'), JobCancelled('cancelled by user')):
        fakes.download_error = error
        _response, jobs = _request(authenticated_client, submitted, media_type)
        _pipeline(jobs)
        _run_chains(dispatched, fakes)

        row = assert_same_item(item.id, snapshot)
        assert (row.media_type, row.status, row.file_path) == (
            MediaType.STREAM,
            TaskStatus.COMPLETE,
            None,
        )
        # Let the next request through: a cancelled or failed download's record is
        # the user's to retry or delete.
        with db.sync_session() as session:
            for record in session.execute(select(TaskRecord)).scalars():
                record.status = TaskStatus.DELETED


def test_cancelling_indexing_from_the_item_leaves_the_stream(
    authenticated_client, fakes, dispatched, item
):
    snapshot = _snapshot(item.id)
    _generate(authenticated_client, item.id)

    response = authenticated_client.delete(f'/media-details/{item.id}/transcripts')

    assert response.status_code == 200
    assert response.json()['task_cancelled'] is True
    row = assert_same_item(item.id, snapshot)
    assert (row.media_type, row.status) == (MediaType.STREAM, TaskStatus.COMPLETE)

    # Generate again starts over rather than meeting its own cancelled slot.
    dispatched.clear()
    assert _generate(authenticated_client, item.id).status_code == 200
    _run_chains(dispatched, fakes)
    assert assert_same_item(item.id, snapshot).media_type == MediaType.TRANSCRIPT


# ------------------------------------------------------------------ separate rows


def test_a_non_owners_request_makes_their_own_row(authenticated_client, fakes, dispatched, item):
    (stranger,) = _add(User(username='stranger', password_hash='x', is_approved=True))
    snapshot = _snapshot(item.id)

    _pipeline([{'url': URL, 'media_type': 'VIDEO', 'user_id': stranger.id}])
    _run_chains(dispatched, fakes)

    rows = {row.id: row for row in _rows_for_url()}
    assert len(rows) == 2
    assert rows[item.id].media_type == MediaType.STREAM
    assert _snapshot(item.id) == snapshot
    (theirs,) = (row for row in rows.values() if row.id != item.id)
    assert (theirs.media_type, theirs.owner_id) == (MediaType.VIDEO, stranger.id)


def test_a_row_of_the_type_that_already_exists_is_shared_instead(
    authenticated_client, fakes, dispatched, item
):
    (stranger,) = _add(User(username='stranger', password_hash='x', is_approved=True))
    (theirs,) = _add(
        MediaDetails(
            url=URL,
            media_type=MediaType.TRANSCRIPT,
            status=TaskStatus.COMPLETE,
            owner_id=stranger.id,
        )
    )

    response = _generate(authenticated_client, item.id)

    assert response.status_code == 200
    assert response.json()['media_details_id'] == theirs.id
    assert dispatched == [], 'nothing to fetch: the transcript exists'
    rows = {row.id: row for row in _rows_for_url()}
    assert rows[item.id].media_type == MediaType.STREAM
    with db.sync_session() as session:
        owners = session.execute(
            select(MediaAccess.user_id).where(MediaAccess.media_details_id == theirs.id)
        ).scalars()
        assert item.owner_id in set(owners)


def test_a_downgrade_onto_an_existing_row_merges_into_it(authenticated_client, fakes, item):
    """A transcript row demoted where a stream row already exists: the stream row survives,
    with the demoted row's users' things moved onto it."""
    (stranger,) = _add(User(username='stranger', password_hash='x', is_approved=True))
    # The seeded item is the stream; this transcript row is the owner's too.
    (transcript,) = _add(
        MediaDetails(
            url=URL,
            media_type=MediaType.TRANSCRIPT,
            status=TaskStatus.COMPLETE,
            owner_id=item.owner_id,
        )
    )
    _add(
        MediaAccess(user_id=item.owner_id, media_details_id=transcript.id),
        MediaAccess(user_id=stranger.id, media_details_id=transcript.id),
        MediaRating(user_id=stranger.id, media_details_id=transcript.id, rating=5),
        TranscriptBlock(media_details_id=transcript.id, start_time=0, end_time=1, text='hi'),
    )
    before = _snapshot(item.id)

    response = authenticated_client.delete(f'/media-details/{transcript.id}/transcripts')

    assert response.status_code == 200
    assert response.json()['media_details_id'] == item.id
    (row,) = _rows_for_url()
    assert (row.id, row.media_type) == (item.id, MediaType.STREAM)
    after = _snapshot(item.id)
    assert (stranger.id, 'direct', 0) in after['access']
    assert (stranger.id, 5) in after['ratings']
    # What the surviving row already had is kept.
    assert set(before['ratings']) <= set(after['ratings'])
    assert row.dismissed_media_types == ['TRANSCRIPT']
