"""Uploaded files that don't play everywhere: how they are converted, and how that can end."""

import json
import os
import subprocess
import threading
import time
from datetime import timedelta
from types import SimpleNamespace

import pytest
from sqlalchemy import select

from config import settings
from models import (
    MediaAccess,
    MediaDetails,
    MediaType,
    TaskRecord,
    TaskStatus,
    TaskType,
    TranscriptBlock,
    utc_now,
)
from orchestrator import jobs as job_definitions
from orchestrator import orch, wrapper
from orchestrator.lanes import JobHandle
from orchestrator.recovery import reap_stranded_records, run_startup_recovery
from repositories import uploads as uploads_repo
from services import media_probe
from tasks import register_all_jobs
from tasks.scheduling import cleanup_temp_files_impl
from tests.routers.test_uploads import (
    H264,
    SINE,
    TEST_PICTURE,
    Uploader,
    _access,
    _add,
    _ffmpeg,
    _files,
    _limit,
    _row,
    _rows,
    _second_user,
    _set,
    _skipped,
    _upload_tasks,
    _uploaded_rows,
)
from tests.test_peaks import requires_ffmpeg

GONE = 'The uploaded file is gone. Send the file again.'
CONVERSION_JOB = 'convert_upload'
WEEK = 7 * 24 * 3600


@pytest.fixture(scope='session')
def samples(tmp_path_factory):
    """Small files that have to be converted, made once for the whole run."""
    folder = tmp_path_factory.mktemp('conversion-samples')

    def make(name, *args):
        _ffmpeg(*args, str(folder / name))
        return folder / name

    cover = make('cover.png', '-f', 'lavfi', '-i', 'color=red:size=64x64', '-frames:v', '1')
    mkv = make('h264.mkv', *TEST_PICTURE, *SINE, *H264, '-c:a', 'aac', '-shortest')
    webm = ('-c:v', 'libvpx', '-deadline', 'realtime', '-c:a', 'libopus', '-shortest')
    hevc = ('-c:v', 'libx265', '-pix_fmt', 'yuv420p', '-x265-params', 'log-level=0')
    odd = ('-f', 'lavfi', '-i', 'testsrc=duration=1:size=161x91:rate=10')
    return {
        'ogg': make('tone.ogg', *SINE, '-c:a', 'libopus'),
        'long_ogg': make(
            'long.ogg', '-f', 'lavfi', '-i', 'sine=duration=60', '-c:a', 'libopus', '-b:a', '16k'
        ),
        'webm': make('clip.webm', *TEST_PICTURE, *SINE, *webm),
        'odd_webm': make('odd.webm', *odd, '-c:v', 'libvpx', '-deadline', 'realtime'),
        'mkv': mkv,
        'mov': make('h264.mov', '-i', str(mkv), '-c', 'copy'),
        'avi': make('h264.avi', *TEST_PICTURE, *H264, '-bf', '2'),
        'hevc_mkv': make('hevc.mkv', *TEST_PICTURE, *hevc),
        'mp3_mp4': make('mp3.mp4', '-i', str(mkv), '-c:v', 'copy', '-c:a', 'libmp3lame'),
        'ten_bit_mkv': make(
            'deep.mkv', *TEST_PICTURE, '-c:v', 'libx264', '-pix_fmt', 'yuv420p10le'
        ),
        'aac_mka': make('tone.mka', *SINE, '-c:a', 'aac'),
        'cover_alac': make(
            'cover.m4a',
            *SINE,
            '-i',
            str(cover),
            *('-map', '0', '-map', '1', '-c:a', 'alac', '-c:v', 'copy'),
            *('-disposition:v', 'attached_pic'),
        ),
    }


@pytest.fixture
def library(tmp_path, monkeypatch):
    for kind in ('audio', 'video'):
        (tmp_path / kind).mkdir()
        monkeypatch.setattr(settings.storage, f'{kind}_path', str(tmp_path / kind))
    return tmp_path


@pytest.fixture
def owner(authenticated_client, library):
    return Uploader(authenticated_client)


class Jobs:
    """The orchestrator's queue, whose conversions run only when a test says so."""

    def __init__(self):
        self.waiting = []
        self.running = {}

    def submit(self, spec):
        self.waiting.append(spec)
        return spec.task_id

    async def cancel(self, task_id):
        for spec in self.waiting:
            if spec.task_id == task_id:
                self.waiting.remove(spec)
                return 'dequeued'
        if task_id not in self.running:
            return 'unknown'
        self.running[task_id].cancel_event.set()
        return 'signalled'

    @property
    def conversions(self):
        return [spec for spec in self.waiting if spec.job_name == CONVERSION_JOB]

    def run(self):
        """Run the next conversion to its end, as a lane thread does."""
        spec = self.conversions[0]
        self.waiting.remove(spec)
        definition = job_definitions.get_job_definition(spec.job_name)
        handle = JobHandle(
            task_id=spec.task_id,
            spec=spec,
            lane=definition.lane,
            state='RUNNING',
            cancel_event=threading.Event(),
        )
        self.running[spec.task_id] = handle
        try:
            return wrapper.run_job_sync(definition, spec, handle).kind
        finally:
            del self.running[spec.task_id]


@pytest.fixture
def jobs(monkeypatch):
    queue = Jobs()
    monkeypatch.setattr(orch, 'submit_from_thread', queue.submit)
    monkeypatch.setattr(orch, 'cancel', queue.cancel)
    saved = dict(job_definitions.JOB_REGISTRY)
    register_all_jobs()
    yield queue
    job_definitions.JOB_REGISTRY.clear()
    job_definitions.JOB_REGISTRY.update(saved)


@pytest.fixture
def slow_ffmpeg(monkeypatch):
    """ffmpeg reads the file only as fast as it would play."""
    from tasks.ffmpeg import run_ffmpeg_cancellable

    def run(cmd, *args, **kwargs):
        return run_ffmpeg_cancellable(['ffmpeg', '-re', *cmd[1:]], *args, **kwargs)

    monkeypatch.setattr('tasks.uploads.run_ffmpeg_cancellable', run)


def _break_ffmpeg(monkeypatch, stderr='Invalid data', partial=b'half a file'):
    def run(cmd, *args, **kwargs):
        with open(cmd[-1].removeprefix('file:'), 'wb') as f:
            f.write(partial)
        return subprocess.CompletedProcess(cmd, 1, '', stderr)

    monkeypatch.setattr('tasks.uploads.run_ffmpeg_cancellable', run)


def _converting(response) -> dict:
    assert response.status_code == 201, response.text
    body = response.json()
    assert (body['status'], body['reason']) == ('converting', None)
    return body


def _wait_until(condition) -> None:
    deadline = time.monotonic() + 20
    while not condition():
        assert time.monotonic() < deadline
        time.sleep(0.02)


def _task(task_id) -> TaskRecord:
    return _rows(select(TaskRecord).where(TaskRecord.task_id == task_id))[0]


def _state(user, media_id) -> tuple[str, str]:
    body = user.status(media_id).json()
    return body['status'], body['message']


def _streams(path) -> list[dict]:
    result = subprocess.run(
        [
            *('ffprobe', '-v', 'error', '-of', 'json', '-show_entries'),
            'stream=codec_type,codec_name,pix_fmt,width,height,codec_tag_string',
            str(path),
        ],
        capture_output=True,
        check=True,
    )
    return json.loads(result.stdout)['streams']


def _packets(path, stream) -> bytes:
    result = subprocess.run(
        [
            *('ffmpeg', '-v', 'error', '-i', str(path), '-map', f'0:{stream}:0'),
            *('-c', 'copy', '-f', 'md5', '-'),
        ],
        capture_output=True,
        check=True,
    )
    return result.stdout


def _staged(library, task_id):
    return library / 'audio' / '.uploads' / task_id


def _make_old(path) -> None:
    os.utime(path, (time.time() - WEEK, time.time() - WEEK))


@requires_ffmpeg
def test_a_file_that_does_not_play_everywhere_waits_for_its_conversion(
    owner, samples, library, jobs
):
    body = _converting(owner.put(samples['ogg'], name='My show.ogg', channel='Site'))

    assert (body['title'], body['channel'], body['media_type']) == ('My show', 'Site', 'AUDIO')
    task = _task(body['task_id'])
    assert (task.task_type, task.status) == (TaskType.MEDIA_CONVERSION, TaskStatus.QUEUED)
    assert (task.title, task.channel, task.user_id) == ('My show', 'Site', owner.id)
    assert (task.priority, task.queue_sequence is not None) == (1, True)
    [spec] = jobs.waiting
    assert (spec.task_id, spec.priority, spec.queue_sequence) == (
        task.task_id,
        1,
        task.queue_sequence,
    )
    assert job_definitions.get_job_definition(spec.job_name).lane == 'ml'
    assert _row(body['media_details_id']).status != TaskStatus.COMPLETE
    assert _state(owner, body['media_details_id'])[0] == 'converting'
    assert owner.check(samples['ogg'])['reason'] == 'in_progress'
    assert _files(library) == [f'audio/.uploads/{task.task_id}']
    queued = owner.web.get('/tasks', params={'statuses': 'QUEUED'}).json()['records']
    [listed] = [record for record in queued if record['task_id'] == task.task_id]
    assert listed['queue_position'] is not None

    _skipped(owner.put(samples['ogg']), 'in_progress')
    _skipped(owner.put(samples['ogg'], again=True), 'in_progress')
    assert len(jobs.waiting) == 1


@requires_ffmpeg
def test_ogg_becomes_m4a_and_an_ordinary_item(owner, samples, library, jobs):
    body = _converting(owner.put(samples['ogg'], name='My show.ogg', channel='Site'))

    assert jobs.run() == wrapper.SUCCESS

    row = _row(body['media_details_id'])
    assert (row.status, row.media_type, row.title) == (
        TaskStatus.COMPLETE,
        MediaType.AUDIO,
        'My show',
    )
    assert os.path.dirname(row.file_path) == str(library / 'audio' / 'Site')
    assert os.path.basename(row.file_path).startswith('My show [')
    assert row.file_path.endswith('].m4a')
    assert row.file_size_bytes == os.path.getsize(row.file_path)
    assert row.duration == pytest.approx(2, abs=0.3)
    assert row.downloaded_at is not None
    assert (row.owner_id, _access(row.id)) == (owner.id, {owner.id})
    assert [s['codec_name'] for s in _streams(row.file_path)] == ['aac']
    assert _files(library) == [os.path.relpath(row.file_path, library)]
    assert owner.web.get(f'/media/{row.id}').status_code == 200
    assert row.id in {item['id'] for item in owner.web.get('/media-details').json()['records']}
    task = _task(body['task_id'])
    assert (task.status, task.percent_complete) == (TaskStatus.COMPLETE, 100)
    assert _state(owner, row.id)[0] == 'complete'
    _skipped(owner.put(samples['ogg']), 'in_library')


@requires_ffmpeg
@pytest.mark.parametrize('sample', ['webm', 'odd_webm', 'ten_bit_mkv'])
def test_a_video_becomes_mp4_that_plays_everywhere(owner, samples, library, jobs, sample):
    body = _converting(owner.put(samples[sample]))
    assert body['media_type'] == 'VIDEO'

    assert jobs.run() == wrapper.SUCCESS

    row = _row(body['media_details_id'])
    assert row.file_path.startswith(str(library / 'video' / 'Unknown'))
    assert row.file_path.endswith('].mp4')
    video, *audio = _streams(row.file_path)
    assert (video['codec_name'], video['pix_fmt']) == ('h264', 'yuv420p')
    assert [s['codec_name'] for s in audio] == (['aac'] if sample == 'webm' else [])
    with open(row.file_path, 'rb') as f:
        content = f.read()
    assert content.index(b'moov') < content.index(b'mdat')
    assert media_probe.extension_if_kept(media_probe.probe_media(row.file_path)) == 'mp4'
    assert row.thumbnail_path == os.path.splitext(row.file_path)[0] + '.thumb.jpg'
    assert os.path.isfile(row.thumbnail_path)
    [sprites] = _rows(select(TaskRecord).where(TaskRecord.task_type == TaskType.SPRITE_GENERATION))
    assert (sprites.download_job_url, sprites.user_id) == (row.url, owner.id)
    assert len(_files(library)) == 2


@requires_ffmpeg
@pytest.mark.parametrize(
    ('sample', 'copied'),
    [
        ('mkv', 'va'),
        ('mov', 'va'),
        ('hevc_mkv', 'v'),
        ('mp3_mp4', 'v'),
        ('aac_mka', 'a'),
    ],
)
def test_streams_that_fit_are_copied_and_not_encoded_again(owner, samples, jobs, sample, copied):
    body = _converting(owner.put(samples[sample]))

    assert jobs.run() == wrapper.SUCCESS

    path = _row(body['media_details_id']).file_path
    for stream in copied:
        assert _packets(path, stream) == _packets(samples[sample], stream)
    streams = _streams(path)
    assert {s['codec_name'] for s in streams} <= {'h264', 'hevc', 'aac'}
    if sample == 'hevc_mkv':
        assert streams[0]['codec_tag_string'] == 'hvc1'


@requires_ffmpeg
def test_an_h264_avi_keeps_its_picture(owner, samples, jobs, monkeypatch):
    from tasks.ffmpeg import run_ffmpeg_cancellable

    commands = []

    def record(cmd, *args, **kwargs):
        commands.append(cmd)
        return run_ffmpeg_cancellable(cmd, *args, **kwargs)

    monkeypatch.setattr('tasks.uploads.run_ffmpeg_cancellable', record)
    _converting(owner.put(samples['avi']))

    jobs.run()

    [cmd] = commands
    assert cmd[cmd.index('-c:v') + 1] == 'copy'


@requires_ffmpeg
def test_audio_with_a_cover_stays_audio_and_gets_a_thumbnail(owner, samples, library, jobs):
    body = _converting(owner.put(samples['cover_alac']))
    assert body['media_type'] == 'AUDIO'

    assert jobs.run() == wrapper.SUCCESS

    row = _row(body['media_details_id'])
    assert row.file_path.startswith(str(library / 'audio'))
    assert [s['codec_name'] for s in _streams(row.file_path)] == ['aac']
    thumbnail = owner.web.get(f'/media/{row.id}/thumbnail')
    assert thumbnail.status_code == 200
    assert thumbnail.content.startswith(b'\xff\xd8\xff')
    assert len(_files(library)) == 2


@requires_ffmpeg
def test_ffmpeg_opens_only_the_uploaded_file(owner, samples, jobs, monkeypatch):
    commands = []

    def record(cmd, *args, **kwargs):
        commands.append(cmd)
        return subprocess.CompletedProcess(cmd, 1, '', '')

    monkeypatch.setattr('tasks.uploads.run_ffmpeg_cancellable', record)
    body = _converting(owner.put(samples['ogg']))

    jobs.run()

    [cmd] = commands
    source = next(i for i, arg in enumerate(cmd) if arg.endswith(f'/.uploads/{body["task_id"]}'))
    assert cmd[source].startswith('file:/')
    assert cmd[source - 1] == '-i'
    assert cmd[cmd.index('-protocol_whitelist') + 1] == 'file'
    assert cmd.index('-protocol_whitelist') < source
    formats = cmd[cmd.index('-format_whitelist') + 1].split(',')
    assert cmd.index('-format_whitelist') < source
    assert not {'hls', 'concat', 'dash', 'image2', 'sdp'} & set(formats)
    assert '-nostdin' in cmd


@requires_ffmpeg
def test_the_task_shows_how_far_the_conversion_is(owner, samples, jobs, slow_ffmpeg, monkeypatch):
    monkeypatch.setattr('tasks.uploads.PROGRESS_UPDATE_SECONDS', 0)
    body = _converting(owner.put(samples['long_ogg']))
    thread = threading.Thread(target=jobs.run)
    thread.start()

    _wait_until(lambda: _task(body['task_id']).percent_complete > 0)
    task = _task(body['task_id'])
    assert task.status == TaskStatus.IN_PROGRESS
    assert task.percent_complete < 100
    assert _state(owner, body['media_details_id'])[0] == 'converting'

    owner.web.delete(f'/tasks/{body["task_id"]}')
    thread.join()


@pytest.mark.parametrize(
    ('duration', 'shown'),
    [
        (200.0, {'percent_complete': 45}),
        (60.0, {'percent_complete': 99}),
        (None, {'status_message': 'Converting... 0:01:30 done'}),
    ],
)
def test_progress_of_a_file_with_and_without_a_known_duration(tmp_path, duration, shown):
    from tasks.uploads import _converted_seconds, _progress_fields

    progress = tmp_path / 'progress'
    assert _converted_seconds(str(progress)) == 0
    progress.write_text('out_time_us=5000000\nprogress=continue\nout_time_us=90500000\nspeed=2x\n')

    assert _progress_fields(_converted_seconds(str(progress)), duration) == shown


def _assert_gone_and_sendable(user, sample, library, body, status, jobs) -> None:
    media_id = body['media_details_id']
    assert _files(library) == []
    assert _row(media_id).status == status
    assert _task(body['task_id']).status == status
    assert _state(user, media_id)[0] == status.value.lower()
    assert user.check(sample)['known'] is False

    again = _converting(user.put(sample))
    assert again['media_details_id'] == media_id
    assert jobs.run() == wrapper.SUCCESS
    assert _state(user, media_id)[0] == 'complete'


@requires_ffmpeg
@pytest.mark.parametrize(
    ('stderr', 'words'),
    [('Invalid data', 'could not be converted'), ('No space left on device', 'disk is full')],
)
def test_a_failed_conversion_says_why_and_leaves_nothing(
    owner, samples, library, jobs, stderr, words
):
    body = _converting(owner.put(samples['ogg']))
    with pytest.MonkeyPatch.context() as broken:
        _break_ffmpeg(broken, stderr)
        assert jobs.run() == wrapper.FAILURE

    assert words in _task(body['task_id']).status_message
    assert words in _state(owner, body['media_details_id'])[1]
    _assert_gone_and_sendable(owner, samples['ogg'], library, body, TaskStatus.FAILED, jobs)


@requires_ffmpeg
def test_an_error_nobody_expected_is_not_shown_to_the_user(owner, samples, library, jobs):
    body = _converting(owner.put(samples['ogg']))

    def broken(*args, **kwargs):
        msg = 'psycopg: secret detail'
        raise RuntimeError(msg)

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr('services.uploads.os.replace', broken)
        assert jobs.run() == wrapper.FAILURE

    message = _task(body['task_id']).status_message
    assert 'secret' not in message
    assert 'Send the file again' in message
    _assert_gone_and_sendable(owner, samples['ogg'], library, body, TaskStatus.FAILED, jobs)


@requires_ffmpeg
def test_a_conversion_cancelled_while_it_waits(owner, samples, library, jobs):
    body = _converting(owner.put(samples['ogg']))

    response = owner.web.delete(f'/tasks/{body["task_id"]}')

    assert response.status_code == 200
    assert response.json()['status'] == 'cancelled'
    assert jobs.waiting == []
    assert _task(body['task_id']).status_message == 'Cancelled by user'
    _assert_gone_and_sendable(owner, samples['ogg'], library, body, TaskStatus.CANCELLED, jobs)


def _run_until_ffmpeg_writes(jobs, library, task_id) -> threading.Thread:
    thread = threading.Thread(target=jobs.run)
    thread.start()
    _wait_until(lambda: len(list(_staged(library, '').glob(f'{task_id}.*'))) > 0)
    return thread


@requires_ffmpeg
@pytest.mark.parametrize('way', ['single', 'bulk', 'task deleted'])
def test_a_conversion_cancelled_while_it_runs(owner, samples, library, jobs, slow_ffmpeg, way):
    body = _converting(owner.put(samples['long_ogg']))
    thread = _run_until_ffmpeg_writes(jobs, library, body['task_id'])

    if way == 'single':
        response = owner.web.delete(f'/tasks/{body["task_id"]}')
    elif way == 'bulk':
        response = owner.web.post('/tasks/bulk/cancel', json={'task_ids': [body['task_id']]})
    else:
        record_ids = [_task(body['task_id']).id]
        response = owner.web.request('DELETE', '/tasks/bulk', json={'record_ids': record_ids})
    assert response.status_code == 200
    thread.join(timeout=10)
    assert not thread.is_alive()

    assert _files(library) == []
    assert _row(body['media_details_id']).status == TaskStatus.CANCELLED
    assert _state(owner, body['media_details_id'])[0] == 'cancelled'
    _converting(owner.put(samples['long_ogg']))


@requires_ffmpeg
def test_a_file_sent_again_while_its_cancelled_conversion_still_stops(
    owner, samples, library, jobs, slow_ffmpeg
):
    body = _converting(owner.put(samples['long_ogg']))
    thread = _run_until_ffmpeg_writes(jobs, library, body['task_id'])

    owner.web.delete(f'/tasks/{body["task_id"]}')
    resent = _converting(owner.put(samples['long_ogg']))
    thread.join(timeout=10)

    assert _files(library) == [f'audio/.uploads/{resent["task_id"]}']
    assert _state(owner, body['media_details_id'])[0] == 'converting'


@requires_ffmpeg
def test_conversions_cancelled_in_bulk(owner, samples, library, jobs):
    bodies = {name: _converting(owner.put(samples[name])) for name in ('ogg', 'webm')}

    response = owner.web.post(
        '/tasks/bulk/cancel', json={'task_ids': [body['task_id'] for body in bodies.values()]}
    )

    assert response.status_code == 200
    assert response.json()['cancelled_count'] == 2
    assert jobs.waiting == []
    assert _files(library) == []
    for name, body in bodies.items():
        assert _row(body['media_details_id']).status == TaskStatus.CANCELLED
        assert _task(body['task_id']).status == TaskStatus.CANCELLED
        _converting(owner.put(samples[name]))


@requires_ffmpeg
def test_another_user_can_not_cancel_a_conversion(owner, samples, library, jobs):
    body = _converting(owner.put(samples['ogg']))
    other = _second_user(owner.web)

    assert other.delete(f'/tasks/{body["task_id"]}').status_code == 404
    other.post('/tasks/bulk/cancel', json={'task_ids': [body['task_id']]})

    assert len(jobs.waiting) == 1
    assert _state(owner, body['media_details_id'])[0] == 'converting'
    assert len(_files(library)) == 1


@requires_ffmpeg
@pytest.mark.parametrize('bulk', [False, True])
def test_a_cancel_that_comes_too_late_changes_nothing(owner, samples, library, jobs, bulk):
    body = _converting(owner.put(samples['ogg']))
    jobs.run()

    if bulk:
        owner.web.post('/tasks/bulk/cancel', json={'task_ids': [body['task_id']]})
    else:
        owner.web.delete(f'/tasks/{body["task_id"]}')

    assert _task(body['task_id']).status == TaskStatus.COMPLETE
    assert _state(owner, body['media_details_id'])[0] == 'complete'
    assert len(_files(library)) == 1


@requires_ffmpeg
def test_a_cancel_just_before_the_end_wins(owner, samples, library, jobs, monkeypatch):
    body = _converting(owner.put(samples['ogg']))
    finish = uploads_repo.sync_finish_conversion

    def cancel_first(*args, **kwargs):
        owner.web.delete(f'/tasks/{body["task_id"]}')
        return finish(*args, **kwargs)

    monkeypatch.setattr(uploads_repo, 'sync_finish_conversion', cancel_first)

    assert jobs.run() == wrapper.CANCELLED

    assert _files(library) == []
    assert _state(owner, body['media_details_id'])[0] == 'cancelled'


def _item_without_its_file(owner, samples, jobs, kept) -> int:
    media_id = _converting(owner.put(samples['cover_alac'], channel='Site'))['media_details_id']
    jobs.run()
    if kept == 'DELETED':
        owner.delete(media_id)
    else:
        _add(TranscriptBlock(media_details_id=media_id, start_time=0, end_time=2, text='hello'))
        owner.delete(media_id, keep='TRANSCRIPT')
        assert _row(media_id).media_type == MediaType.TRANSCRIPT
    return media_id


def _snapshot(library, media_id) -> tuple:
    row = _row(media_id).model_dump(exclude={'download_task_record_id'})
    blocks = _rows(select(TranscriptBlock.text).where(TranscriptBlock.media_details_id == media_id))
    return row, blocks, _access(media_id), _files(library)


@requires_ffmpeg
@pytest.mark.parametrize('kept', ['DELETED', 'TRANSCRIPT'])
@pytest.mark.parametrize('end', ['failed', 'cancelled'])
def test_a_conversion_that_brings_an_item_back_and_fails_leaves_it_as_it_was(
    owner, samples, library, jobs, kept, end
):
    media_id = _item_without_its_file(owner, samples, jobs, kept)
    before = _snapshot(library, media_id)
    sent = {'again': True, 'title': 'New title'}
    body = _converting(owner.put(samples['cover_alac'], **sent))
    assert body['media_details_id'] == media_id
    assert (body['title'], body['media_type']) == ('New title', 'AUDIO')
    assert _state(owner, media_id)[0] == 'converting'
    assert owner.check(samples['cover_alac'])['reason'] == 'in_progress'
    assert _snapshot(library, media_id)[:3] == before[:3]

    if end == 'failed':
        with pytest.MonkeyPatch.context() as broken:
            _break_ffmpeg(broken)
            jobs.run()
    else:
        owner.web.delete(f'/tasks/{body["task_id"]}')

    assert _snapshot(library, media_id) == before
    assert _state(owner, media_id)[0] == end
    assert owner.check(samples['cover_alac'])['reason'] == 'deleted'

    _converting(owner.put(samples['cover_alac'], **sent))
    assert jobs.run() == wrapper.SUCCESS
    row = _row(media_id)
    assert (row.status, row.media_type, row.title) == (
        TaskStatus.COMPLETE,
        MediaType.AUDIO,
        'New title',
    )
    assert _snapshot(library, media_id)[1] == before[1]
    assert os.path.isfile(row.thumbnail_path)
    assert len(_files(library)) == 2


@requires_ffmpeg
def test_an_item_keeps_its_names_when_its_file_comes_back(owner, samples, jobs):
    media_id = _item_without_its_file(owner, samples, jobs, 'TRANSCRIPT')

    _converting(owner.put(samples['cover_alac'], name='other.m4a', again=True))
    jobs.run()

    row = _row(media_id)
    assert (row.title, row.channel) == ('show', 'Site')


@requires_ffmpeg
@pytest.mark.parametrize('end', ['failed', 'cancelled', 'complete'])
def test_a_conversion_is_never_retried(owner, samples, library, jobs, end):
    body = _converting(owner.put(samples['ogg']))
    if end == 'cancelled':
        owner.web.delete(f'/tasks/{body["task_id"]}')
    else:
        with pytest.MonkeyPatch.context() as broken:
            if end == 'failed':
                _break_ffmpeg(broken)
            jobs.run()
    record_id = _task(body['task_id']).id

    single = owner.web.post(f'/tasks/{record_id}/retry')
    bulk = owner.web.post('/tasks/bulk/retry', json={'record_ids': [record_id]})

    assert (single.status_code, single.json()['detail']) == (400, GONE)
    assert bulk.json()['retried_count'] == 0
    assert bulk.json()['errors'] == [{'record_id': record_id, 'error': GONE}]
    assert _task(body['task_id']).status.value.lower() == end
    assert jobs.conversions == []


@requires_ffmpeg
@pytest.mark.parametrize('status', [TaskStatus.QUEUED, TaskStatus.IN_PROGRESS])
def test_a_restart_queues_a_conversion_again(owner, samples, jobs, status):
    body = _converting(owner.put(samples['ogg']))
    [before] = jobs.waiting
    jobs.waiting.clear()
    _set(TaskRecord, TaskRecord.task_id == body['task_id'], status=status, percent_complete=40)
    _set(MediaDetails, MediaDetails.id == body['media_details_id'], status=status)

    assert run_startup_recovery(orch)['resumed'] == 1

    [after] = jobs.waiting
    assert after == before
    task = _task(body['task_id'])
    assert task.status == TaskStatus.QUEUED
    assert jobs.run() == wrapper.SUCCESS
    assert _state(owner, body['media_details_id'])[0] == 'complete'


@requires_ffmpeg
@pytest.mark.parametrize('status', [TaskStatus.QUEUED, TaskStatus.IN_PROGRESS])
def test_a_restart_fails_a_conversion_whose_file_is_gone(owner, samples, library, jobs, status):
    body = _converting(owner.put(samples['ogg']))
    jobs.waiting.clear()
    _set(TaskRecord, TaskRecord.task_id == body['task_id'], status=status)
    _staged(library, body['task_id']).unlink()

    assert run_startup_recovery(orch)['resumed'] == 0

    assert jobs.waiting == []
    assert _state(owner, body['media_details_id']) == ('failed', GONE)
    _assert_gone_and_sendable(owner, samples['ogg'], library, body, TaskStatus.FAILED, jobs)


@requires_ffmpeg
def test_a_restart_that_clears_the_queue_cancels_conversions(owner, samples, library, jobs):
    body = _converting(owner.put(samples['ogg']))
    jobs.waiting.clear()

    run_startup_recovery(orch, purge=True)

    _assert_gone_and_sendable(owner, samples['ogg'], library, body, TaskStatus.CANCELLED, jobs)


@requires_ffmpeg
def test_a_shutdown_keeps_the_file_for_the_next_start(
    owner, samples, library, jobs, slow_ffmpeg, monkeypatch
):
    body = _converting(owner.put(samples['long_ogg']))
    thread = _run_until_ffmpeg_writes(jobs, library, body['task_id'])

    handle = jobs.running[body['task_id']]
    handle.shutdown = True
    handle.cancel_event.set()
    thread.join(timeout=10)

    assert _task(body['task_id']).status == TaskStatus.IN_PROGRESS
    assert _staged(library, body['task_id']).is_file()
    assert run_startup_recovery(orch)['resumed'] == 1


@requires_ffmpeg
def test_a_conversion_nobody_runs_any_more_is_ended(owner, samples, library, jobs):
    body = _converting(owner.put(samples['ogg']))
    jobs.waiting.clear()
    _set(
        TaskRecord,
        TaskRecord.task_id == body['task_id'],
        status=TaskStatus.IN_PROGRESS,
        updated_at=utc_now() - timedelta(hours=1),
    )

    assert reap_stranded_records(set()) == 1

    _assert_gone_and_sendable(owner, samples['ogg'], library, body, TaskStatus.FAILED, jobs)


@requires_ffmpeg
def test_an_ended_task_never_blocks_the_file_even_if_the_item_was_not_ended(owner, samples, jobs):
    body = _converting(owner.put(samples['ogg']))
    jobs.waiting.clear()
    _set(TaskRecord, TaskRecord.task_id == body['task_id'], status=TaskStatus.FAILED)

    assert _state(owner, body['media_details_id'])[0] == 'failed'
    assert owner.check(samples['ogg'])['known'] is False
    _converting(owner.put(samples['ogg']))


@requires_ffmpeg
@pytest.mark.parametrize('status', [TaskStatus.QUEUED, TaskStatus.IN_PROGRESS])
def test_the_cleanup_keeps_a_file_that_is_still_needed(owner, samples, library, jobs, status):
    body = _converting(owner.put(samples['ogg']))
    _set(TaskRecord, TaskRecord.task_id == body['task_id'], status=status)
    needed = _staged(library, body['task_id'])
    crashed = _staged(library, '00000000-crashed')
    crashed.write_bytes(b'x')
    for path in (needed, crashed):
        _make_old(path)

    assert cleanup_temp_files_impl()['upload_staging_deleted'] == 1

    assert needed.exists()
    assert not crashed.exists()


@requires_ffmpeg
def test_the_cleanup_removes_a_file_whose_conversion_has_ended(owner, samples, library, jobs):
    body = _converting(owner.put(samples['ogg']))
    _set(TaskRecord, TaskRecord.task_id == body['task_id'], status=TaskStatus.COMPLETE)
    _make_old(_staged(library, body['task_id']))

    assert cleanup_temp_files_impl()['upload_staging_deleted'] == 1

    assert _files(library) == []


def _delete_item(owner, media_id, bulk) -> None:
    if not bulk:
        owner.delete(media_id)
        return
    response = owner.web.request(
        'DELETE', '/media-details/bulk-delete', json={'media_details_ids': [media_id]}
    )
    assert response.json()['deleted'] == 1, response.text


@requires_ffmpeg
@pytest.mark.parametrize('bulk', [False, True])
def test_deleting_an_item_whose_conversion_waits(owner, samples, library, jobs, bulk):
    body = _converting(owner.put(samples['ogg']))

    _delete_item(owner, body['media_details_id'], bulk)

    assert jobs.waiting == []
    assert _files(library) == []
    assert _task(body['task_id']).status == TaskStatus.CANCELLED
    assert _row(body['media_details_id']).status == TaskStatus.DELETED
    assert _state(owner, body['media_details_id']) == ('deleted', None)
    _skipped(owner.put(samples['ogg']), 'deleted')
    _converting(owner.put(samples['ogg'], again=True))


@requires_ffmpeg
def test_deleting_an_item_that_is_being_converted(owner, samples, library, jobs, slow_ffmpeg):
    body = _converting(owner.put(samples['long_ogg']))
    thread = _run_until_ffmpeg_writes(jobs, library, body['task_id'])

    owner.delete(body['media_details_id'])
    thread.join(timeout=10)

    assert not thread.is_alive()
    assert _files(library) == []
    assert _row(body['media_details_id']).status == TaskStatus.DELETED


@requires_ffmpeg
def test_deleting_an_item_others_have_too_stops_the_conversion(owner, samples, library, jobs):
    media_id = _item_without_its_file(owner, samples, jobs, 'TRANSCRIPT')
    other = Uploader(_second_user(owner.web))
    _add(MediaAccess(user_id=other.id, media_details_id=media_id, source_type='direct'))
    body = _converting(owner.put(samples['cover_alac'], again=True))

    owner.delete(media_id)

    assert jobs.conversions == []
    assert _task(body['task_id']).status == TaskStatus.CANCELLED
    assert (_row(media_id).owner_id, _row(media_id).media_type) == (other.id, MediaType.TRANSCRIPT)


@requires_ffmpeg
@pytest.mark.parametrize('running', [False, True])
def test_removing_a_deleted_item_for_good_stops_its_conversion(
    owner, samples, library, jobs, slow_ffmpeg, monkeypatch, running
):
    monkeypatch.setattr('tasks.uploads.PROGRESS_UPDATE_SECONDS', 0)
    media_id = _converting(owner.put(samples['long_ogg']))['media_details_id']
    owner.delete(media_id)
    body = _converting(owner.put(samples['long_ogg'], again=True))
    thread = _run_until_ffmpeg_writes(jobs, library, body['task_id']) if running else None

    assert owner.web.delete(f'/media-details/{media_id}/hard').status_code == 204

    if thread:
        thread.join(timeout=10)
        assert not thread.is_alive()
    else:
        assert jobs.run() == wrapper.CANCELLED
    assert _files(library) == []
    assert _task(body['task_id']).status == TaskStatus.CANCELLED


@requires_ffmpeg
def test_two_identical_uploads_at_once_make_one_conversion(
    owner, samples, library, jobs, monkeypatch
):
    both_ready = threading.Barrier(2, timeout=20)
    queue = uploads_repo.sync_queue_conversion

    def queue_together(*args, **kwargs):
        both_ready.wait()
        return queue(*args, **kwargs)

    monkeypatch.setattr(uploads_repo, 'sync_queue_conversion', queue_together)
    responses = []
    threads = [
        threading.Thread(target=lambda: responses.append(owner.put(samples['ogg'])))
        for _ in range(2)
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    won, lost = sorted(responses, key=lambda response: -response.status_code)
    won, lost = _converting(won), _skipped(lost, 'in_progress')
    assert won['media_details_id'] == lost['media_details_id']
    assert len(_uploaded_rows()) == len(_upload_tasks()) == len(jobs.waiting) == 1
    assert _files(library) == [f'audio/.uploads/{won["task_id"]}']


@requires_ffmpeg
def test_the_storage_limit_counts_when_the_file_comes_in_and_not_after(
    owner, samples, library, jobs
):
    _limit(owner, 10)
    assert owner.put(samples['ogg']).status_code == 403
    assert _files(library) == []

    _limit(owner, None)
    body = _converting(owner.put(samples['ogg']))
    _limit(owner, 10)

    assert jobs.run() == wrapper.SUCCESS
    assert _state(owner, body['media_details_id'])[0] == 'complete'


@requires_ffmpeg
def test_a_file_that_could_not_be_queued_leaves_nothing(owner, samples, library, jobs):
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr('services.uploads.os.replace', SimpleNamespace())
        assert owner.put(samples['ogg']).status_code == 500

    assert _files(library) == []
    assert _uploaded_rows() == _upload_tasks() == jobs.waiting == []
