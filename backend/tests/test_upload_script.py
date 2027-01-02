import hashlib
import importlib.util
import json
import socket
import subprocess
import sys
import threading
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qsl, unquote, urlsplit

import pytest

SCRIPT = Path(__file__).resolve().parents[2] / 'scripts' / 'upload_media.py'
TOKEN = 'ytdlh_upload_secret_0123456789'
LARGE = 8 * 1024 * 1024


def _load_script():
    spec = importlib.util.spec_from_file_location('upload_media', SCRIPT)
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


@dataclass
class Call:
    method: str
    path: str
    query: dict
    body: bytes
    authorization: str | None


@dataclass
class Reply:
    status: int
    body: object
    headers: dict = field(default_factory=dict)


def _stored(status='complete', **fields):
    return Reply(
        201, {'status': status, 'reason': None, 'media_details_id': 7, 'transcript': None, **fields}
    )


class FakeServer:
    def __init__(self):
        self.calls: list[Call] = []
        self.known: dict[str, str] = {}
        self.planned: dict[tuple[str, str], list[Reply]] = {}
        self.refusal_before_body: Reply | None = None
        self.refusal_during_body: Reply | None = None

    def plan(self, method, name, *replies):
        self.planned[(method, name)] = list(replies)

    def reply_to(self, call):
        name = call.path.rsplit('/', 1)[-1]
        if planned := self.planned.get((call.method, name)):
            return planned.pop(0)
        if call.method == 'PUT':
            return _stored()
        if name == 'ping':
            return Reply(200, {'username': 'ada'})
        if name == 'check':
            reason = self.known.get(call.query['sha256'])
            return Reply(
                200, {'known': reason is not None, 'reason': reason, 'media_details_id': 3}
            )
        return Reply(404, {'detail': 'No such upload'})

    @property
    def sent(self):
        return [call for call in self.calls if call.method == 'PUT']

    @property
    def sent_names(self):
        return [call.path.rsplit('/', 1)[-1] for call in self.sent]


def _handler(fake):
    class Handler(BaseHTTPRequestHandler):
        protocol_version = 'HTTP/1.1'
        disable_nagle_algorithm = True

        def log_message(self, *args):
            pass

        def handle_expect_100(self):
            if fake.refusal_before_body is None:
                return super().handle_expect_100()
            self._record(b'')
            self._send(fake.refusal_before_body)
            self.close_connection = True
            return False

        def do_GET(self):
            self._send(fake.reply_to(self._record(b'')))

        def do_PUT(self):
            if fake.refusal_during_body is not None:
                self._record(self.rfile.read(1024))
                self._send(fake.refusal_during_body)
                self.wfile.flush()
                self.connection.shutdown(socket.SHUT_RDWR)
                self.close_connection = True
                return
            body = self.rfile.read(int(self.headers['Content-Length']))
            self._send(fake.reply_to(self._record(body)))

        def _record(self, body):
            parts = urlsplit(self.path)
            call = Call(
                method=self.command,
                path=unquote(parts.path, errors='strict'),
                query=dict(parse_qsl(parts.query)),
                body=body,
                authorization=self.headers['Authorization'],
            )
            fake.calls.append(call)
            return call

        def _send(self, reply):
            body = reply.body if isinstance(reply.body, str) else json.dumps(reply.body)
            data = body.encode()
            self.send_response(reply.status)
            for name, value in reply.headers.items():
                self.send_header(name, value)
            self.send_header('Content-Length', str(len(data)))
            self.send_header('Connection', 'close')
            self.end_headers()
            self.wfile.write(data)

    return Handler


@pytest.fixture
def server():
    fake = FakeServer()
    httpd = ThreadingHTTPServer(('127.0.0.1', 0), _handler(fake))
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    fake.url = f'http://127.0.0.1:{httpd.server_address[1]}/api/uploads'
    yield fake
    httpd.shutdown()
    httpd.server_close()


@pytest.fixture
def script():
    return _load_script()


@pytest.fixture
def sleeps(script, monkeypatch):
    waited = []
    monkeypatch.setattr(script.time, 'sleep', waited.append)
    return waited


@pytest.fixture
def run(script, server, monkeypatch, capsys):
    monkeypatch.setenv('YT_HOARDER_UPLOAD_TOKEN', TOKEN)
    monkeypatch.delenv('YT_HOARDER_UPLOAD_URL', raising=False)

    def _run(*args, url=True):
        argv = [str(arg) for arg in args] + (['--url', server.url] if url else [])
        try:
            code = script.main(argv)
        except SystemExit as e:
            code = e.code
        out, err = capsys.readouterr()
        assert TOKEN not in out + err
        return code, out + err

    return _run


def _folder(tmp_path, *names):
    folder = tmp_path / 'media'
    folder.mkdir(exist_ok=True)
    for name in names:
        path = folder / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(f'content of {name}'.encode())
    return folder


def _sha256(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def test_a_folder_is_uploaded_in_order(run, server, tmp_path):
    folder = _folder(
        tmp_path, 'b.mp3', 'a.MP4', 'c.flac', 'notes.txt', '._a.mp3', 'more/d.mp3', '.x/e.mp3'
    )

    code, output = run(folder)

    assert code == 0
    assert server.calls[0].path == '/api/uploads/ping'
    assert server.sent_names == ['a.MP4', 'b.mp3', 'c.flac']
    assert server.sent[0].body == b'content of a.MP4'
    assert server.sent[0].query == {}
    assert {call.authorization for call in server.calls} == {f'Bearer {TOKEN}'}
    assert 'a.MP4: uploaded' in output
    assert '3 uploaded, 0 converting, 0 skipped, 0 failed' in output


def test_subfolders_need_recursive(run, server, tmp_path):
    folder = _folder(tmp_path, 'b.mp3', 'more/a.mp3', '.x/e.mp3')

    run(folder, '--recursive')

    assert server.sent_names == ['b.mp3', 'a.mp3']


def test_a_file_named_directly_is_tried_whatever_its_ending(run, server, tmp_path):
    folder = _folder(tmp_path, 'talk.bin')

    run(folder / 'talk.bin')

    assert server.sent_names == ['talk.bin']


def test_a_known_file_is_not_sent(run, server, tmp_path):
    folder = _folder(tmp_path, 'a.mp3', 'b.mp3', 'c.mp3', 'd.mp3')
    server.known = {
        _sha256(folder / 'a.mp3'): 'in_library',
        _sha256(folder / 'b.mp3'): 'deleted',
        _sha256(folder / 'c.mp3'): 'in_progress',
    }

    code, output = run(folder)

    assert code == 0
    assert server.sent_names == ['d.mp3']
    assert 'a.mp3: skipped, already in your library' in output
    assert 'b.mp3: skipped, deleted' in output
    assert '--again' in output
    assert 'c.mp3: skipped, an earlier upload of it is still being processed' in output
    assert '1 uploaded, 0 converting, 3 skipped, 0 failed' in output


def test_again_sends_only_what_was_deleted(run, server, tmp_path):
    folder = _folder(tmp_path, 'a.mp3', 'b.mp3')
    server.known = {
        _sha256(folder / 'a.mp3'): 'in_library',
        _sha256(folder / 'b.mp3'): 'deleted',
    }

    run(folder, '--again')

    assert server.sent_names == ['b.mp3']
    assert server.sent[0].query == {'again': 'true'}


def test_options_arrive_as_parameters(run, server, tmp_path):
    folder = _folder(tmp_path, 'a.mp3')
    server.plan('PUT', 'a.mp3', _stored('converting', transcript='queued'))

    code, output = run(folder, '--channel', 'Tom & Jerry', '--title', 'Ep = 1', '--transcript')

    assert code == 0
    assert server.sent[0].query == {
        'channel': 'Tom & Jerry',
        'title': 'Ep = 1',
        'transcript': 'true',
    }
    assert 'a.mp3: converting, transcript queued' in output


def test_a_name_with_spaces_and_umlauts_arrives_right(run, server, tmp_path):
    name = 'Über die Brücke #1? 100%.mp3'
    folder = _folder(tmp_path, name)

    run(folder)

    assert server.sent[0].path == f'/api/uploads/{name}'


def test_the_address_can_come_from_the_environment(run, server, tmp_path, monkeypatch):
    monkeypatch.setenv('YT_HOARDER_UPLOAD_URL', f'{server.url}/')
    folder = _folder(tmp_path, 'a.mp3')

    code, _ = run(folder, url=False)

    assert code == 0
    assert server.sent_names == ['a.mp3']


def test_429_is_waited_for(run, server, sleeps, tmp_path):
    folder = _folder(tmp_path, 'a.mp3')
    slow_down = Reply(429, {'detail': 'Slow down'}, {'Retry-After': '17'})
    server.plan('GET', 'check', slow_down)
    server.plan('PUT', 'a.mp3', slow_down)

    code, _ = run(folder)

    assert code == 0
    assert sleeps == [17, 17]
    assert server.sent_names == ['a.mp3', 'a.mp3']


@pytest.mark.parametrize(
    ('status', 'detail', 'shown'),
    [
        (401, 'A valid upload token is required.', 'A valid upload token is required.'),
        (403, {'message': 'Storage limit reached'}, 'Storage limit reached'),
        (507, "The server's disk is full", "The server's disk is full"),
    ],
)
def test_an_error_all_files_would_get_stops(run, server, tmp_path, status, detail, shown):
    folder = _folder(tmp_path, 'a.mp3', 'b.mp3')
    server.plan('PUT', 'a.mp3', Reply(status, {'detail': detail}))

    code, output = run(folder)

    assert code == 1
    assert server.sent_names == ['a.mp3']
    assert shown in output
    assert '0 uploaded, 0 converting, 0 skipped, 1 failed, 1 not tried' in output


def test_401_on_ping_sends_nothing(run, server, tmp_path):
    folder = _folder(tmp_path, 'a.mp3')
    server.plan('GET', 'ping', Reply(401, {'detail': 'A valid upload token is required.'}))

    code, output = run(folder)

    assert code == 1
    assert len(server.calls) == 1
    assert 'A valid upload token is required.' in output


def test_a_page_of_the_web_app_is_not_taken_for_the_upload_address(run, server, tmp_path):
    folder = _folder(tmp_path, 'a.mp3')
    server.plan('GET', 'ping', Reply(200, '<!doctype html><title>YT-Hoarder</title>'))

    code, output = run(folder)

    assert code == 1
    assert server.sent == []
    assert '/api/uploads' in output


def test_one_failed_file_does_not_stop_the_others(run, server, tmp_path):
    folder = _folder(tmp_path, 'a.mp3', 'b.mp3', 'c.mp3')
    server.plan('PUT', 'b.mp3', Reply(415, {'detail': 'This is not an audio or video file.'}))

    code, output = run(folder, tmp_path / 'missing.mp3')

    assert code == 1
    assert server.sent_names == ['a.mp3', 'b.mp3', 'c.mp3']
    assert 'b.mp3: failed: This is not an audio or video file.' in output
    assert 'missing.mp3: failed' in output
    assert '2 uploaded, 0 converting, 0 skipped, 2 failed' in output


@pytest.mark.parametrize('refusal', ['refusal_before_body', 'refusal_during_body'])
def test_an_answer_before_the_file_is_sent_is_shown(run, server, tmp_path, refusal):
    big = tmp_path / 'big.mp3'
    big.write_bytes(bytes(LARGE))
    setattr(server, refusal, Reply(507, {'detail': "The server's disk is full"}))

    code, output = run(big)

    assert code == 1
    assert "big.mp3: failed: The server's disk is full" in output
    assert 'pipe' not in output.lower()


def test_wait_asks_until_every_file_is_done(run, server, sleeps, tmp_path):
    folder = _folder(tmp_path, 'a.avi', 'b.avi')
    server.plan('PUT', 'a.avi', _stored('converting', media_details_id=1, transcript='queued'))
    server.plan('PUT', 'b.avi', _stored('converting', media_details_id=2, transcript='queued'))
    server.plan(
        'GET',
        '1',
        Reply(200, {'status': 'converting', 'message': None, 'transcript': 'queued'}),
        Reply(200, {'status': 'complete', 'message': None, 'transcript': 'running'}),
        Reply(200, {'status': 'complete', 'message': None, 'transcript': 'complete'}),
    )
    server.plan(
        'GET', '2', Reply(200, {'status': 'failed', 'message': 'Damaged', 'transcript': None})
    )

    code, output = run(folder, '--wait', '--transcript')

    assert code == 1
    assert sleeps == [5, 5, 5]
    assert 'a.avi: done, transcript complete' in output
    assert 'b.avi: failed: Damaged' in output
    assert '1 uploaded, 0 converting, 0 skipped, 1 failed' in output


def test_dry_run_lists_the_files_and_sends_nothing(run, server, tmp_path, monkeypatch):
    monkeypatch.delenv('YT_HOARDER_UPLOAD_TOKEN')
    folder = _folder(tmp_path, 'a.mp3', 'b.mp3')

    code, output = run(folder, '--dry-run', url=False)

    assert code == 0
    assert server.calls == []
    assert 'a.mp3' in output
    assert 'b.mp3' in output


def test_title_needs_exactly_one_file(run, server, tmp_path):
    folder = _folder(tmp_path, 'a.mp3', 'b.mp3')

    code, output = run(folder, '--title', 'One')

    assert code == 2
    assert server.calls == []
    assert '--title' in output


def test_a_missing_token_says_where_to_create_one(run, server, tmp_path, monkeypatch):
    monkeypatch.delenv('YT_HOARDER_UPLOAD_TOKEN')
    folder = _folder(tmp_path, 'a.mp3')

    code, output = run(folder)

    assert code == 1
    assert server.calls == []
    assert 'YT_HOARDER_UPLOAD_TOKEN' in output
    assert 'Access tokens' in output
    assert 'Upload script' in output


def test_a_token_that_is_no_header_value_is_not_printed(run, server, tmp_path, monkeypatch):
    monkeypatch.setenv('YT_HOARDER_UPLOAD_TOKEN', f'{TOKEN}\nsecond line')
    folder = _folder(tmp_path, 'a.mp3')

    code, output = run(folder)

    assert code == 1
    assert server.calls == []
    assert 'YT_HOARDER_UPLOAD_TOKEN' in output


def test_help_explains_every_option():
    result = subprocess.run(
        [sys.executable, str(SCRIPT), '--help'], capture_output=True, text=True, check=True
    )

    for word in (
        '--url',
        '--channel',
        '--title',
        '--transcript',
        '--again',
        '--wait',
        '--dry-run',
        '--recursive',
        'YT_HOARDER_UPLOAD_URL',
        'YT_HOARDER_UPLOAD_TOKEN',
        'Without --transcript no transcript is made',
        'later in the app',
    ):
        assert word in ' '.join(result.stdout.split())
