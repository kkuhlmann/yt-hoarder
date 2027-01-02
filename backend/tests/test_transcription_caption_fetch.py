"""The manual Generate transcript path: fetch YouTube captions before Whisper."""

import json
import os
from unittest.mock import MagicMock

import pytest

from models import AppSettings, MediaType
from orchestrator import JobCancelled, JobContext
from ytdlp import captions as captions_module
from ytdlp.options import create_caption_fetch_options
from ytdlp.subtitles import usable_subtitle_file

URL = 'https://www.youtube.com/watch?v=captions123'
JSON3 = {'events': [{'tStartMs': 0, 'dDurationMs': 2000, 'segs': [{'utf8': 'hello there'}]}]}


@pytest.fixture
def app_settings(monkeypatch):
    current = AppSettings()
    monkeypatch.setattr('repositories.settings.sync_get_settings', lambda: current)
    return current


@pytest.fixture
def media_file(tmp_path):
    path = tmp_path / 'Some Video [abc].mp4'
    path.write_bytes(b'not really a video')
    return str(path)


def _write_json3(base_path: str, data=JSON3) -> str:
    path = f'{base_path}.en.json3'
    with open(path, 'w', encoding='utf-8') as f:
        json.dump(data, f)
    return path


class _FakeYoutubeDL:
    """Writes the caption file yt-dlp would, from the outtmpl it was given."""

    captions = JSON3
    error: Exception | None = None

    def __init__(self, opts):
        self.opts = opts

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def extract_info(self, url, download):
        if self.error:
            raise self.error
        return {'automatic_captions': {}}

    def process_ie_result(self, info, download):
        if self.captions is not None:
            _write_json3(self.opts['outtmpl'].removesuffix('.%(ext)s'), self.captions)


@pytest.fixture
def fake_ydl(monkeypatch):
    _FakeYoutubeDL.captions = JSON3
    _FakeYoutubeDL.error = None
    monkeypatch.setattr(captions_module, 'YoutubeDL', _FakeYoutubeDL)
    return _FakeYoutubeDL


class TestCaptionFetchOptions:
    def test_fetches_english_captions_only(self, app_settings):
        app_settings.download_rate_limit_kbps = 500
        app_settings.request_sleep_seconds = 2

        opts = create_caption_fetch_options(URL, '/media/Some Video [abc]', None)

        assert opts['skip_download'] is True
        assert opts['writesubtitles'] is True
        assert opts['writeautomaticsub'] is True
        assert opts['subtitleslangs'] == ['en']
        assert opts['outtmpl'] == '/media/Some Video [abc].%(ext)s'
        assert opts['sleep_interval_requests'] == 2
        assert 'ratelimit' not in opts


class TestFetchCaptionsBeside:
    def test_writes_captions_beside_the_media(self, app_settings, fake_ydl, media_file):
        path = captions_module.fetch_captions_beside(URL, media_file, cookie_file=None)

        assert path == os.path.splitext(media_file)[0] + '.en.json3'
        assert os.path.isfile(path)

    def test_no_track_returns_none(self, app_settings, fake_ydl, media_file):
        fake_ydl.captions = None

        assert captions_module.fetch_captions_beside(URL, media_file, cookie_file=None) is None

    def test_a_failed_fetch_returns_none(self, app_settings, fake_ydl, media_file):
        fake_ydl.error = RuntimeError('HTTP Error 429')

        assert captions_module.fetch_captions_beside(URL, media_file, cookie_file=None) is None

    def test_unusable_captions_are_deleted(self, app_settings, fake_ydl, media_file):
        fake_ydl.captions = {'events': []}

        assert captions_module.fetch_captions_beside(URL, media_file, cookie_file=None) is None
        assert not os.path.exists(os.path.splitext(media_file)[0] + '.en.json3')


def test_usable_subtitle_file_keeps_a_parseable_file(tmp_path):
    base = str(tmp_path / 'video')
    path = _write_json3(base)

    assert usable_subtitle_file(base + '.mp4') == path


class TestRunTranscriptJob:
    @pytest.fixture
    def job(self, monkeypatch, app_settings):
        fetch = MagicMock(return_value=None)
        create = MagicMock(return_value=[])
        monkeypatch.setattr('tasks.transcription.fetch_captions_beside', fetch)
        monkeypatch.setattr('tasks.transcription.create_transcript_blocks', create)
        monkeypatch.setattr('tasks.transcription.update_progress', MagicMock())
        return fetch, create

    @staticmethod
    def _payload(media_file, **overrides):
        payload = {
            'id': 7,
            'url': URL,
            'media_type': MediaType.VIDEO.value,
            'title': 'Some Video',
            'file_path': media_file,
            'owner_id': 1,
            'fetch_captions': True,
        }
        payload.update(overrides)
        return payload

    def _run(self, payload):
        from tasks.transcription import run_transcript_job

        run_transcript_job(JobContext('task-captions'), payload)

    def test_manual_request_fetches_before_transcribing(self, job, media_file):
        fetch, create = job
        order = []
        fetch.side_effect = lambda *a, **k: order.append('fetch')
        create.side_effect = lambda *a, **k: order.append('create') or []

        self._run(self._payload(media_file))

        fetch.assert_called_once_with(URL, media_file, cookie_file=None)
        assert order == ['fetch', 'create']

    def test_no_captions_still_transcribes(self, job, media_file):
        _, create = job

        self._run(self._payload(media_file))

        create.assert_called_once()
        assert create.call_args.kwargs['force_recompute'] is False

    @pytest.mark.parametrize(
        'overrides',
        [
            pytest.param({'fetch_captions': False}, id='download-chained'),
            pytest.param({'force_recompute': True}, id='force-recompute'),
            pytest.param({'media_type': MediaType.TRANSCRIPT.value}, id='transcript-only'),
            pytest.param({'media_type': MediaType.STREAM.value}, id='stream-only'),
            pytest.param({'file_path': None}, id='no-file'),
            pytest.param({'file_path': '/nowhere/gone.mp4'}, id='file-missing'),
        ],
    )
    def test_skips_the_fetch(self, job, media_file, overrides):
        fetch, create = job

        self._run(self._payload(media_file, **overrides))

        fetch.assert_not_called()
        create.assert_called_once()

    def test_asks_nothing_for_an_uploaded_file(self, job, media_file):
        fetch, create = job

        self._run(self._payload(media_file, url='upload:1:' + 'a' * 64))

        fetch.assert_not_called()
        create.assert_called_once()

    def test_skips_the_fetch_when_whisper_is_forced(self, job, media_file, app_settings):
        fetch, _ = job
        app_settings.force_whisper_transcription = True

        self._run(self._payload(media_file))

        fetch.assert_not_called()

    def test_skips_the_fetch_when_captions_are_already_there(self, job, media_file):
        fetch, _ = job
        _write_json3(os.path.splitext(media_file)[0])

        self._run(self._payload(media_file))

        fetch.assert_not_called()

    def test_cancel_during_the_fetch_stops_the_job(self, job, media_file):
        from tasks.transcription import run_transcript_job

        fetch, create = job
        ctx = JobContext('task-captions')
        fetch.side_effect = lambda *a, **k: ctx.cancel_event.set()

        with pytest.raises(JobCancelled):
            run_transcript_job(ctx, self._payload(media_file))

        create.assert_not_called()
