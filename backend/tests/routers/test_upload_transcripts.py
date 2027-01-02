# ruff: noqa: F401, F811 — pytest fixtures are imported and then named as arguments
import threading
from types import SimpleNamespace

import pytest
from sqlalchemy import select

from models import MediaType, TaskRecord, TaskStatus, TaskType, TranscriptBlock
from orchestrator import TRANSCRIPT_JOB, TranscriptHooks, wrapper
from orchestrator import jobs as job_definitions
from orchestrator.lanes import JobHandle
from orchestrator.recovery import run_startup_recovery
from tests.routers.test_uploads import (
    _add,
    _row,
    _rows,
    _set,
    _skipped,
    _stored,
    owner,
    samples,
)
from tests.test_peaks import requires_ffmpeg
from tests.test_upload_conversion import (
    _break_ffmpeg,
    _converting,
    _item_without_its_file,
    jobs,
    library,
)
from tests.test_upload_conversion import (
    samples as conversion_samples,
)


class Whisper:
    def __init__(self):
        self.payloads = []
        self.error = None

    def transcribe(self, media_details, **kwargs):
        if self.error:
            raise self.error
        self.payloads.append(media_details)
        block = TranscriptBlock(
            media_details_id=media_details.id, start_time=0, end_time=2, text='hello'
        )
        _add(block)
        return [block]


@pytest.fixture
def whisper(monkeypatch):
    fake = Whisper()
    monkeypatch.setattr('tasks.transcription.create_transcript_blocks', fake.transcribe)
    monkeypatch.setattr('tasks.transcription.add_embeddings', lambda *args: None)
    monkeypatch.setattr('tasks.transcription.load_embedding_model', lambda: None)
    return fake


def _run_transcript(spec, args=None) -> str:
    from tasks.transcription import run_transcript_job

    definition = job_definitions.JobDefinition(
        name=TRANSCRIPT_JOB, fn=run_transcript_job, hooks_factory=TranscriptHooks
    )
    if args is not None:
        spec.args = args
    handle = JobHandle(
        task_id=spec.task_id,
        spec=spec,
        lane='ml',
        state='RUNNING',
        cancel_event=threading.Event(),
    )
    return wrapper.run_job_sync(definition, spec, handle).kind


def _convert(jobs) -> None:
    spec = jobs.conversions[0]
    definition = job_definitions.get_job_definition(spec.job_name)
    jobs.waiting.remove(spec)
    handle = JobHandle(
        task_id=spec.task_id,
        spec=spec,
        lane=definition.lane,
        state='RUNNING',
        cancel_event=threading.Event(),
    )
    outcome = wrapper.run_job_sync(definition, spec, handle)
    if outcome.kind == wrapper.SUCCESS and spec.downstream and not outcome.skip_downstream:
        spec.downstream.args = (outcome.retval,)
        jobs.submit(spec.downstream)


def _transcripts() -> list[TaskRecord]:
    return _rows(
        select(TaskRecord)
        .where(
            TaskRecord.task_type == TaskType.TRANSCRIPT_GENERATION,
            TaskRecord.task_id.not_like('task-%'),
        )
        .order_by(TaskRecord.id)
    )


def _field(user, media_id):
    return user.status(media_id).json()['transcript']


@requires_ffmpeg
def test_no_transcript_unless_asked_for(owner, samples, conversion_samples, jobs):
    stored = _stored(owner.put(samples['mp3']))
    converting = _converting(owner.put(conversion_samples['ogg']))
    [conversion] = jobs.conversions
    _convert(jobs)

    assert conversion.downstream is None
    assert _transcripts() == []
    assert [spec.job_name for spec in jobs.waiting if spec.job_name == TRANSCRIPT_JOB] == []
    for body in (stored, converting):
        assert body['transcript'] is None
        assert _field(owner, body['media_details_id']) is None


@requires_ffmpeg
def test_a_file_stored_at_once_is_transcribed(owner, samples, jobs, whisper):
    body = _stored(owner.put(samples['mp3'], name='My show.mp3', transcript=True))

    assert body['transcript'] == 'queued'
    [task] = _transcripts()
    assert (task.status, task.title, task.user_id) == (TaskStatus.QUEUED, 'My show', owner.id)
    assert (task.priority, task.upstream_task_ids) == (1, None)
    media_id = body['media_details_id']
    assert _row(media_id).transcript_task_record_id == task.id
    [spec] = [spec for spec in jobs.waiting if spec.job_name == TRANSCRIPT_JOB]
    assert (spec.task_id, spec.priority, spec.queue_sequence) == (
        task.task_id,
        1,
        task.queue_sequence,
    )
    assert 'fetch_captions' not in spec.args[0]

    assert _run_transcript(spec) == wrapper.SUCCESS

    assert [md.id for md in whisper.payloads] == [media_id]
    assert _field(owner, media_id) == 'complete'


@requires_ffmpeg
def test_a_converted_file_is_transcribed_after_its_conversion(
    owner, conversion_samples, jobs, whisper
):
    body = _converting(owner.put(conversion_samples['ogg'], transcript=True))
    media_id = body['media_details_id']

    assert body['transcript'] == 'queued'
    [task] = _transcripts()
    assert (task.status, task.upstream_task_ids) == (TaskStatus.QUEUED, [body['task_id']])
    assert _row(media_id).transcript_task_record_id == task.id
    [spec] = jobs.waiting
    assert spec.downstream.task_id == task.task_id

    _convert(jobs)

    [transcript] = [spec for spec in jobs.waiting if spec.job_name == TRANSCRIPT_JOB]
    assert _field(owner, media_id) == 'queued'
    assert _run_transcript(transcript) == wrapper.SUCCESS
    [payload] = whisper.payloads
    assert (payload.id, payload.file_path) == (media_id, _row(media_id).file_path)
    assert _field(owner, media_id) == 'complete'


@requires_ffmpeg
def test_a_running_transcript_says_so(owner, samples, jobs):
    media_id = _stored(owner.put(samples['mp3'], transcript=True))['media_details_id']
    _set(TaskRecord, TaskRecord.id == _transcripts()[0].id, status=TaskStatus.IN_PROGRESS)

    assert _field(owner, media_id) == 'running'


@requires_ffmpeg
def test_a_failed_transcript_leaves_the_item_in_the_library(
    owner, samples, jobs, whisper, monkeypatch
):
    monkeypatch.setattr('orchestrator.context.JobContext.retry', _raise)
    whisper.error = RuntimeError('no speech model')
    body = _stored(owner.put(samples['mp3'], transcript=True))
    media_id = body['media_details_id']
    [spec] = [spec for spec in jobs.waiting if spec.job_name == TRANSCRIPT_JOB]

    assert _run_transcript(spec) == wrapper.FAILURE

    assert _field(owner, media_id) == 'failed'
    assert owner.status(media_id).json()['status'] == 'complete'
    assert _row(media_id).status == TaskStatus.COMPLETE


def _raise(ctx, exc):
    raise exc


@requires_ffmpeg
def test_a_skipped_file_starts_no_transcript(owner, samples, conversion_samples, jobs):
    _stored(owner.put(samples['mp3']))
    _converting(owner.put(conversion_samples['ogg']))

    assert _skipped(owner.put(samples['mp3'], transcript=True), 'in_library')['transcript'] is None
    skipped = _skipped(owner.put(conversion_samples['ogg'], transcript=True), 'in_progress')

    assert skipped['transcript'] is None
    assert _transcripts() == []


@requires_ffmpeg
@pytest.mark.parametrize('converted', [False, True])
def test_a_kept_transcript_is_not_made_again(owner, samples, conversion_samples, jobs, converted):
    if converted:
        sample = conversion_samples['cover_alac']
        media_id = _item_without_its_file(owner, conversion_samples, jobs, 'TRANSCRIPT')
    else:
        sample = samples['mp3']
        media_id = _stored(owner.put(sample))['media_details_id']
        _add(TranscriptBlock(media_details_id=media_id, start_time=0, end_time=2, text='hello'))
        owner.delete(media_id, keep='TRANSCRIPT')
        assert _row(media_id).media_type == MediaType.TRANSCRIPT

    response = owner.put(sample, transcript=True, again=True)

    assert response.status_code == 201, response.text
    assert response.json()['transcript'] == 'complete'
    assert _transcripts() == []
    if converted:
        [spec] = jobs.conversions
        assert spec.downstream is None


@requires_ffmpeg
def test_a_deleted_item_without_a_transcript_gets_one(owner, conversion_samples, jobs, whisper):
    media_id = _item_without_its_file(owner, conversion_samples, jobs, 'DELETED')

    body = _converting(owner.put(conversion_samples['cover_alac'], transcript=True, again=True))
    _convert(jobs)
    [spec] = [spec for spec in jobs.waiting if spec.job_name == TRANSCRIPT_JOB]
    _run_transcript(spec)

    assert (body['transcript'], _field(owner, media_id)) == ('queued', 'complete')


def _assert_transcript_ended(user, jobs, media_id, status, shown) -> None:
    [task] = _transcripts()
    assert task.status == status
    assert _field(user, media_id) == shown
    assert [spec for spec in jobs.waiting if spec.job_name == TRANSCRIPT_JOB] == []


@requires_ffmpeg
def test_a_failed_conversion_ends_the_transcript(owner, conversion_samples, jobs, monkeypatch):
    body = _converting(owner.put(conversion_samples['ogg'], transcript=True))
    _break_ffmpeg(monkeypatch)

    _convert(jobs)

    _assert_transcript_ended(
        owner, jobs, body['media_details_id'], TaskStatus.UPSTREAM_FAILED, 'failed'
    )


@requires_ffmpeg
@pytest.mark.parametrize('way', ['single', 'bulk', 'item deleted'])
def test_a_cancelled_conversion_ends_the_transcript(owner, conversion_samples, jobs, way):
    body = _converting(owner.put(conversion_samples['ogg'], transcript=True))
    media_id = body['media_details_id']

    if way == 'single':
        owner.web.delete(f'/tasks/{body["task_id"]}')
    elif way == 'bulk':
        owner.web.post('/tasks/bulk/cancel', json={'task_ids': [body['task_id']]})
    else:
        owner.delete(media_id)

    [task] = _transcripts()
    assert task.status == TaskStatus.CANCELLED
    assert _field(owner, media_id) == (None if way == 'item deleted' else 'cancelled')


@requires_ffmpeg
def test_a_transcript_cancelled_while_it_waits_does_not_run(owner, conversion_samples, jobs):
    body = _converting(owner.put(conversion_samples['ogg'], transcript=True))
    [task] = _transcripts()

    owner.web.delete(f'/tasks/{task.task_id}')
    _convert(jobs)

    assert _row(body['media_details_id']).status == TaskStatus.COMPLETE
    _assert_transcript_ended(
        owner, jobs, body['media_details_id'], TaskStatus.CANCELLED, 'cancelled'
    )


@requires_ffmpeg
@pytest.mark.parametrize('interrupted', [False, True])
def test_after_a_restart_the_transcript_still_follows_the_conversion(
    owner, conversion_samples, jobs, whisper, interrupted
):
    body = _converting(owner.put(conversion_samples['ogg'], transcript=True))
    media_id = body['media_details_id']
    if interrupted:
        _set(TaskRecord, TaskRecord.task_id == body['task_id'], status=TaskStatus.IN_PROGRESS)
    jobs.waiting.clear()

    run_startup_recovery(SimpleNamespace(submit_from_thread=jobs.submit))

    [spec] = jobs.waiting
    [task] = _transcripts()
    assert (spec.task_id, spec.downstream.task_id) == (body['task_id'], task.task_id)
    _convert(jobs)
    [transcript] = jobs.waiting
    assert _run_transcript(transcript) == wrapper.SUCCESS
    assert _field(owner, media_id) == 'complete'


@requires_ffmpeg
def test_a_restart_after_the_conversion_runs_the_transcript(owner, conversion_samples, jobs):
    body = _converting(owner.put(conversion_samples['ogg'], transcript=True))
    _convert(jobs)
    jobs.waiting.clear()

    run_startup_recovery(SimpleNamespace(submit_from_thread=jobs.submit))

    [spec] = [spec for spec in jobs.waiting if spec.job_name == TRANSCRIPT_JOB]
    assert spec.args[0]['id'] == body['media_details_id']


@requires_ffmpeg
def test_a_restart_that_lost_the_file_ends_the_transcript(owner, conversion_samples, jobs, library):
    body = _converting(owner.put(conversion_samples['ogg'], transcript=True))
    (library / 'audio' / '.uploads' / body['task_id']).unlink()
    jobs.waiting.clear()

    run_startup_recovery(SimpleNamespace(submit_from_thread=jobs.submit))

    _assert_transcript_ended(
        owner, jobs, body['media_details_id'], TaskStatus.UPSTREAM_FAILED, 'failed'
    )
