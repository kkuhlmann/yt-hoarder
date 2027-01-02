#!/usr/bin/env python3
"""Send audio and video files to YT-Hoarder. Needs only Python 3.9 or newer."""

from __future__ import annotations

import argparse
import hashlib
import http.client
import io
import json
import os
import socket
import sys
import time
from dataclasses import dataclass
from urllib.parse import quote, urlencode, urlsplit

TOKEN_VARIABLE = 'YT_HOARDER_UPLOAD_TOKEN'
URL_VARIABLE = 'YT_HOARDER_UPLOAD_URL'
EXAMPLE_URL = 'https://host/api/uploads'
WHERE_TO_GET_A_TOKEN = 'Create one in the app: account menu, "Access tokens", "Upload script".'

MEDIA_ENDINGS = frozenset(
    (
        '3g2 3gp aac ac3 aif aifc aiff amr ape asf au avi caf dts eac3 flac flv m2ts m4a m4b m4v '
        'mka mkv mov mp2 mp3 mp4 mpeg mpg mts oga ogg ogv opus rm rmvb tta ts vob w64 wav weba '
        'webm wma wmv wv'
    ).split()
)

PIECE_BYTES = 1024 * 1024
TIMEOUT_SECONDS = 600
GO_AHEAD_WAIT_SECONDS = 10
DEFAULT_RETRY_SECONDS = 60
POLL_SECONDS = 5
STATUS_ATTEMPTS = 12
STOPPING_STATUSES = (401, 403, 507)
MAX_ERROR_LENGTH = 300
UNFINISHED_TRANSCRIPT = ('queued', 'running')
BROKEN_TRANSCRIPT = ('failed', 'cancelled')

SKIP_REASONS = {
    'in_library': 'already in your library',
    'deleted': 'deleted before, or kept without its file (--again brings it back)',
    'in_progress': 'an earlier upload of it is still being processed',
}

DESCRIPTION = """\
Send audio and video files to YT-Hoarder.

Each file is recognised by its content, not its name, and one you have sent before
is not sent again. So it is safe to run the same command twice.
"""

EPILOG = f"""\
The token comes only from the environment variable {TOKEN_VARIABLE}.
{WHERE_TO_GET_A_TOKEN}

Transcripts:
  Add --transcript to ask for one. Without --transcript no transcript is made.
  A file that is skipped gets none either.
  You can also start a transcript later in the app.

Examples:
  export {TOKEN_VARIABLE}=...
  export {URL_VARIABLE}={EXAMPLE_URL}

  A folder:
    python3 upload_media.py ~/Podcasts

  A folder with a channel:
    python3 upload_media.py ~/Podcasts --channel "My Podcast"

  The same, with a transcript of each file:
    python3 upload_media.py ~/Podcasts --channel "My Podcast" --transcript
"""


class UploadError(Exception):
    """Something failed, in words for the user."""


class StopUploadError(UploadError):
    """A failure that every other file would meet too."""


class ResumedResponse(io.RawIOBase):
    """A socket, together with what was already read from it, as HTTPResponse wants it."""

    def __init__(self, sock: socket.socket, received: bytes) -> None:
        super().__init__()
        self.sock = sock
        self.received = received

    def readable(self) -> bool:
        return True

    def readinto(self, buffer) -> int:
        if not self.received:
            return self.sock.recv_into(buffer)
        size = min(len(buffer), len(self.received))
        buffer[:size] = self.received[:size]
        self.received = self.received[size:]
        return size

    def makefile(self, _mode: str) -> io.BufferedReader:
        return io.BufferedReader(self)


def wait_for_go_ahead(sock: socket.socket) -> tuple[bool, bytes]:
    """Whether to send the file, and what the server has said beyond that."""
    received = b''
    sock.settimeout(GO_AHEAD_WAIT_SECONDS)
    try:
        while b'\r\n\r\n' not in received:
            data = sock.recv(PIECE_BYTES)
            if not data:
                break
            received += data
    except socket.timeout:
        pass
    finally:
        sock.settimeout(TIMEOUT_SECONDS)
    if not received:
        return True, b''
    head, _, rest = received.partition(b'\r\n\r\n')
    if head.split(maxsplit=2)[1:2] == [b'100']:
        return True, rest
    return False, received


def read_response(sock: socket.socket, received: bytes) -> http.client.HTTPResponse:
    response = http.client.HTTPResponse(ResumedResponse(sock, received), method='PUT')
    response.begin()
    return response


def send_file(sock: socket.socket, file: io.BufferedReader, size: int):
    send, received = wait_for_go_ahead(sock)
    if not send:
        return read_response(sock, received)
    while size:
        piece = file.read(min(PIECE_BYTES, size))
        if not piece:
            msg = 'the file got shorter while it was sent'
            raise UploadError(msg)
        try:
            sock.sendall(piece)
        except OSError as error:
            try:
                return read_response(sock, received)
            except (OSError, http.client.HTTPException):
                raise error from None
        size -= len(piece)
    return read_response(sock, received)


def server_text(status: int, location: str | None, body: bytes) -> str:
    if location:
        return f'HTTP {status}: the server redirects to {location}'
    text = body.decode(errors='replace').strip()
    try:
        detail = json.loads(text)['detail']
    except (ValueError, KeyError, TypeError):
        detail = text
    if isinstance(detail, dict):
        detail = detail.get('message', detail)
    return ' '.join(str(detail).split())[:MAX_ERROR_LENGTH] or f'HTTP {status}'


def retry_seconds(value: str | None) -> int:
    return int(value) if value and value.isdecimal() else DEFAULT_RETRY_SECONDS


class Server:
    def __init__(self, url: str, token: str) -> None:
        parts = urlsplit(url)
        self.connect = (
            http.client.HTTPSConnection if parts.scheme == 'https' else http.client.HTTPConnection
        )
        self.host = parts.hostname
        self.port = parts.port
        self.base = parts.path.rstrip('/')
        self.token = token

    def ping(self) -> None:
        if 'username' not in self.request('GET', '/ping'):
            raise UploadError(not_the_upload_address())

    def check(self, sha256: str) -> dict:
        return self.request('GET', f'/check?{urlencode({"sha256": sha256})}')

    def status(self, media_details_id: int) -> dict:
        return self.request('GET', f'/{media_details_id}')

    def put(self, path: str, options: dict) -> dict:
        route = '/' + quote(os.fsencode(os.path.basename(path)), safe='')
        if options:
            route += f'?{urlencode(options)}'
        return self.request('PUT', route, path)

    def request(self, method: str, route: str, path: str | None = None) -> dict:
        while True:
            status, headers, body = self.exchange(method, route, path)
            if status != 429:
                break
            seconds = retry_seconds(headers.get('Retry-After'))
            say(f'The server asks to wait {seconds} seconds.')
            time.sleep(seconds)
        if 200 <= status < 300:
            try:
                answer = json.loads(body)
            except ValueError:
                raise UploadError(not_the_upload_address()) from None
            return answer
        error = StopUploadError if status in STOPPING_STATUSES else UploadError
        raise error(server_text(status, headers.get('Location'), body))

    def exchange(self, method: str, route: str, path: str | None):
        connection = self.connect(self.host, self.port, timeout=TIMEOUT_SECONDS)
        try:
            if path is None:
                self.start(connection, method, route, {})
                response = connection.getresponse()
            else:
                with open(path, 'rb') as file:
                    size = os.fstat(file.fileno()).st_size
                    headers = {'Content-Length': str(size), 'Expect': '100-continue'}
                    self.start(connection, method, route, headers)
                    response = send_file(connection.sock, file, size)
            return response.status, response.headers, response.read()
        except (OSError, http.client.HTTPException) as error:
            msg = f'no answer from the server: {error}'
            raise UploadError(msg) from error
        finally:
            connection.close()

    def start(
        self, connection: http.client.HTTPConnection, method: str, route: str, headers: dict
    ) -> None:
        connection.putrequest(method, self.base + route)
        connection.putheader('Authorization', f'Bearer {self.token}')
        connection.putheader('Connection', 'close')
        for name, value in headers.items():
            connection.putheader(name, value)
        connection.endheaders()


def not_the_upload_address() -> str:
    return f'this is not the upload address, which is like {EXAMPLE_URL}'


def say(line: str) -> None:
    print(line, flush=True)


def complain(line: str) -> None:
    print(line, file=sys.stderr, flush=True)


@dataclass
class Totals:
    uploaded: int = 0
    converting: int = 0
    skipped: int = 0
    failed: int = 0
    not_tried: int = 0

    def move(self, source: str, target: str) -> None:
        setattr(self, source, getattr(self, source) - 1)
        setattr(self, target, getattr(self, target) + 1)

    def __str__(self) -> str:
        text = (
            f'{self.uploaded} uploaded, {self.converting} converting, '
            f'{self.skipped} skipped, {self.failed} failed'
        )
        return f'{text}, {self.not_tried} not tried' if self.not_tried else text


@dataclass
class Pending:
    name: str
    media_details_id: int
    counted_as: str
    wants_transcript: bool
    errors: int = 0


def find_files(paths: list[str], recursive: bool, totals: Totals) -> list[tuple[str, str]]:
    """Each file to send, as its path and the name to show."""

    def unreadable(error: OSError) -> None:
        say(f'{error.filename}: failed: {error.strerror}')
        totals.failed += 1

    files = []
    for path in paths:
        if not os.path.isdir(path):
            files.append((path, os.path.basename(path)))
            continue
        for root, folders, names in os.walk(path, onerror=unreadable):
            folders[:] = sorted(f for f in folders if recursive and not f.startswith('.'))
            for name in sorted(names):
                ending = os.path.splitext(name)[1][1:].lower()
                if ending in MEDIA_ENDINGS and not name.startswith('.'):
                    found = os.path.join(root, name)
                    files.append((found, os.path.relpath(found, path)))
    return files


def fingerprint(path: str) -> str:
    if not os.path.isfile(path):
        msg = 'there is no such file'
        raise UploadError(msg)
    digest = hashlib.sha256()
    with open(path, 'rb') as file:
        while piece := file.read(PIECE_BYTES):
            digest.update(piece)
    return digest.hexdigest()


def send_one(
    server: Server, path: str, name: str, options: argparse.Namespace, totals: Totals
) -> Pending | None:
    """Send one file unless it is known; return it if there is something to wait for."""
    known = server.check(fingerprint(path))
    if known['known'] and not (options.again and known['reason'] == 'deleted'):
        return skip(name, known, totals)

    query = {
        key: value
        for key, value in (
            ('title', options.title),
            ('channel', options.channel),
            ('again', 'true' if options.again else None),
            ('transcript', 'true' if options.transcript else None),
        )
        if value is not None
    }
    answer = server.put(path, query)
    if answer['status'] == 'skipped':
        return skip(name, answer, totals)

    outcome = 'uploaded' if answer['status'] == 'complete' else 'converting'
    setattr(totals, outcome, getattr(totals, outcome) + 1)
    transcript = answer.get('transcript') if options.transcript else None
    say(f'{name}: {outcome}' + (f', transcript {transcript}' if transcript else ''))
    if outcome == 'converting' or transcript in UNFINISHED_TRANSCRIPT:
        return Pending(name, answer['media_details_id'], outcome, options.transcript)
    return None


def skip(name: str, answer: dict, totals: Totals) -> Pending | None:
    reason = answer['reason']
    say(f'{name}: skipped, {SKIP_REASONS.get(reason, reason)}')
    totals.skipped += 1
    if reason != 'in_progress':
        return None
    return Pending(name, answer['media_details_id'], 'skipped', wants_transcript=False)


def send_all(
    server: Server, files: list, options: argparse.Namespace, totals: Totals
) -> list[Pending]:
    pending = []
    for index, (path, name) in enumerate(files):
        try:
            waiting = send_one(server, path, name, options, totals)
        except (UploadError, OSError) as error:
            say(f'{name}: failed: {error}')
            totals.failed += 1
            if isinstance(error, StopUploadError):
                totals.not_tried = len(files) - index - 1
                raise
        else:
            if waiting:
                pending.append(waiting)
    return pending


def is_done(server: Server, item: Pending, totals: Totals) -> bool:
    try:
        answer = server.status(item.media_details_id)
    except StopUploadError:
        raise
    except UploadError as error:
        item.errors += 1
        if item.errors < STATUS_ATTEMPTS:
            return False
        say(f'{item.name}: failed: could not get its status: {error}')
        totals.move(item.counted_as, 'failed')
        return True

    item.errors = 0
    status = answer['status']
    transcript = answer.get('transcript') if item.wants_transcript else None
    if status == 'converting' or (status == 'complete' and transcript in UNFINISHED_TRANSCRIPT):
        return False
    if status != 'complete':
        say(f'{item.name}: failed: {answer.get("message") or status}')
        totals.move(item.counted_as, 'failed')
    elif transcript in BROKEN_TRANSCRIPT:
        say(f'{item.name}: failed: it is in your library, but its transcript {transcript}')
        totals.move(item.counted_as, 'failed')
    else:
        say(f'{item.name}: done' + (f', transcript {transcript}' if transcript else ''))
        if item.counted_as == 'converting':
            totals.move('converting', 'uploaded')
    return True


def wait_for(server: Server, pending: list[Pending], totals: Totals) -> None:
    while pending:
        time.sleep(POLL_SECONDS)
        pending = [item for item in pending if not is_done(server, item, totals)]


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog='upload_media.py',
        description=DESCRIPTION,
        epilog=EPILOG,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument(
        'paths',
        nargs='+',
        metavar='PATH',
        help='a file, which is always tried, or a folder, of which the audio and video files '
        'are taken by their ending, sorted by name (hidden files are left out)',
    )
    parser.add_argument('--recursive', action='store_true', help='take the files of subfolders too')
    parser.add_argument(
        '--url',
        help=f'the upload address, such as {EXAMPLE_URL} (or set {URL_VARIABLE})',
    )
    parser.add_argument('--channel', metavar='NAME', help='the channel of every file')
    parser.add_argument(
        '--title',
        metavar='NAME',
        help='the title, only with exactly one file (without it the file name is the title)',
    )
    parser.add_argument(
        '--transcript', action='store_true', help='also make a transcript of each file sent'
    )
    parser.add_argument(
        '--again',
        action='store_true',
        help='also send files that you sent before and then deleted, or kept without their file',
    )
    parser.add_argument(
        '--wait',
        action='store_true',
        help=f'ask every {POLL_SECONDS} seconds until conversions (and with --transcript the '
        'transcripts) are done',
    )
    parser.add_argument('--dry-run', action='store_true', help='list the files and send nothing')
    return parser


def is_web_address(url: str) -> bool:
    try:
        parts = urlsplit(url)
        _ = parts.port
    except ValueError:
        return False
    return parts.scheme in ('http', 'https') and bool(parts.hostname) and not parts.query


def connect(parser: argparse.ArgumentParser, url: str | None) -> Server:
    url = url or os.environ.get(URL_VARIABLE)
    if not url:
        parser.error(f'give the upload address with --url or {URL_VARIABLE}, like {EXAMPLE_URL}')
    if not is_web_address(url):
        parser.error(f'{url} is not an address like {EXAMPLE_URL}')

    token = os.environ.get(TOKEN_VARIABLE, '').strip()
    if not token:
        msg = (
            f'Set the environment variable {TOKEN_VARIABLE} to an upload token. '
            f'{WHERE_TO_GET_A_TOKEN}'
        )
        raise UploadError(msg)
    if not all('!' <= character <= '~' for character in token):
        msg = f'{TOKEN_VARIABLE} does not hold a token: it has spaces or other odd characters.'
        raise UploadError(msg)
    return Server(url, token)


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        if isinstance(stream, io.TextIOWrapper):
            stream.reconfigure(errors='backslashreplace')

    parser = build_parser()
    options = parser.parse_args(argv)
    totals = Totals()
    files = find_files(options.paths, options.recursive, totals)
    if options.title is not None and len(files) != 1:
        parser.error(f'--title needs exactly one file, not {len(files)}')

    if options.dry_run:
        for path, name in files:
            missing = '' if os.path.isfile(path) else ': failed: there is no such file'
            totals.failed += bool(missing)
            say(f'{name}{missing}')
        say(f'{len(files)} files, nothing sent')
        return 1 if totals.failed else 0

    try:
        server = connect(parser, options.url)
        if not files:
            say('No audio or video files found.')
            return 1 if totals.failed else 0
        server.ping()
    except UploadError as error:
        complain(f'error: {error}')
        return 1

    stopped = False
    try:
        pending = send_all(server, files, options, totals)
        if options.wait:
            wait_for(server, pending, totals)
    except StopUploadError as error:
        complain(f'Stopped: {error}')
        stopped = True
    say(f'Done: {totals}')
    return 1 if stopped or totals.failed else 0


if __name__ == '__main__':
    sys.exit(main())
