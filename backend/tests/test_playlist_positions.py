"""Track positions in auto-created playlists.

A downloaded YouTube playlist's videos are added by populate jobs running in parallel on
the default lane. Positions must stay a contiguous 1..N with no duplicates, and follow the
source playlist's order rather than the order the jobs finish in.
"""

import asyncio
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import patch

import pytest
from sqlalchemy import text, update
from sqlmodel import select
from yt_dlp import YoutubeDL
from yt_dlp.utils import match_filter_func

from database import db
from models import JobType, MediaDetails, MediaType, Playlist, PlaylistMedia
from repositories import media_details as md_repo
from repositories import playlists as playlist_repo
from schemas import DownloadJobDTO, SubscriptionDTO
from serializers import deserialize_download_job, serialize_subscription
from tasks.media import _handle_playlist_creation, refresh_playlist_source_indexes
from tasks.subscriptions import create_download_jobs_from_subs_impl
from ytdlp.info import extract_entries_from_info

SOURCE_URL = 'https://www.youtube.com/playlist?list=PLpositions'


def _media(n: int) -> int:
    row = md_repo.sync_upsert_media_details(
        MediaDetails(url=f'https://www.youtube.com/watch?v=pos{n:08d}', media_type=MediaType.AUDIO)
    )
    return row.id


def _ordered(playlist_id: int) -> list[tuple[int, int, int | None]]:
    with db.sync_session() as session:
        rows = session.execute(
            select(PlaylistMedia)
            .where(PlaylistMedia.playlist_id == playlist_id)
            .order_by(PlaylistMedia.position)
        ).scalars()
        return [(pm.position, pm.media_details_id, pm.source_index) for pm in rows]


def test_concurrent_auto_adds_get_unique_positions(test_database):
    """Parallel chains used to read the same MAX(position) and write duplicates."""
    playlist = playlist_repo.sync_create_playlist(name='Album', source_url=SOURCE_URL)
    media_ids = [_media(n) for n in range(12)]
    barrier = threading.Barrier(len(media_ids))

    def add(i: int) -> None:
        barrier.wait()
        _handle_playlist_creation(
            DownloadJobDTO(
                url=f'https://www.youtube.com/watch?v=pos{i:08d}',
                media_type=MediaType.AUDIO,
                user_id=1,
                playlist_name='Album',
                source_playlist_url=SOURCE_URL,
                source_playlist_index=i + 1,
                existing_media_details_id=media_ids[i],
            )
        )

    with ThreadPoolExecutor(max_workers=len(media_ids)) as pool:
        list(pool.map(add, range(len(media_ids))))

    rows = _ordered(playlist.id)
    assert [position for position, _, _ in rows] == list(range(1, len(media_ids) + 1))
    assert [media_id for _, media_id, _ in rows] == media_ids


def test_out_of_order_adds_follow_source_order(test_database):
    playlist = playlist_repo.sync_create_playlist(name='Album', source_url=SOURCE_URL)
    by_index = {i: _media(i) for i in (1, 2, 3, 4)}

    for i in (3, 1, 4, 2):
        playlist_repo.sync_add_media_to_playlist(playlist.id, by_index[i], source_index=i)

    assert _ordered(playlist.id) == [(i, by_index[i], i) for i in (1, 2, 3, 4)]


def test_manual_add_appends_and_indexed_add_slots_before_later_tracks(test_database):
    playlist = playlist_repo.sync_create_playlist(name='Album', source_url=SOURCE_URL)
    first, manual, third, second = (_media(n) for n in (1, 50, 3, 2))

    playlist_repo.sync_add_media_to_playlist(playlist.id, first, source_index=1)
    playlist_repo.sync_add_media_to_playlist(playlist.id, manual)
    # Nothing from later in the source playlist yet, so track 3 goes after the manual add.
    playlist_repo.sync_add_media_to_playlist(playlist.id, third, source_index=3)
    playlist_repo.sync_add_media_to_playlist(playlist.id, second, source_index=2)

    assert _ordered(playlist.id) == [
        (1, first, 1),
        (2, manual, None),
        (3, second, 2),
        (4, third, 3),
    ]


def test_duplicate_add_is_refused_without_moving_anything(test_database):
    playlist = playlist_repo.sync_create_playlist(name='Album', source_url=SOURCE_URL)
    first, second = _media(1), _media(2)
    playlist_repo.sync_add_media_to_playlist(playlist.id, second, source_index=2)
    playlist_repo.sync_add_media_to_playlist(playlist.id, first, source_index=1)

    assert playlist_repo.sync_add_media_to_playlist(playlist.id, second, source_index=2) is None
    assert _ordered(playlist.id) == [(1, first, 1), (2, second, 2)]


def _leave_playlists(media_id: int) -> None:
    with db.sync_session() as session:
        md_repo._leave_playlists(session, media_id)


def _wait_for_blocked_backend(timeout: float = 10) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        with db.sync_session() as session:
            if session.execute(text('SELECT count(*) FROM pg_locks WHERE NOT granted')).scalar():
                return
        time.sleep(0.02)
    pytest.fail('the operation never waited for the playlist lock')


@pytest.mark.parametrize(
    ('operation', 'expected'),
    [
        (lambda pid, ids: playlist_repo.remove_media_from_playlist(pid, ids[0]), [3, 1, 2]),
        (lambda pid, ids: playlist_repo.remove_media_bulk(pid, ids[:2]), [3, 2]),
        (lambda _pid, ids: playlist_repo.remove_media_from_all_playlists(ids[0]), [3, 1, 2]),
        (lambda _pid, ids: asyncio.to_thread(_leave_playlists, ids[0]), [3, 1, 2]),
        (lambda pid, ids: playlist_repo.reorder_media(pid, ids[0], 4), [3, 1, 2, 0]),
    ],
    ids=['remove', 'remove_bulk', 'remove_from_all', 'downgrade', 'reorder'],
)
async def test_position_writers_wait_for_an_add_before_locking_tracks(
    test_database, operation, expected
):
    """An add holds the playlist lock, then shifts tracks. A writer that has locked a track
    by the time it waits for the playlist deadlocks with it."""
    playlist = playlist_repo.sync_create_playlist(name='Album', source_url=SOURCE_URL)
    ids = [_media(n) for n in range(4)]
    for media_id in ids[:3]:
        playlist_repo.sync_add_media_to_playlist(playlist.id, media_id)

    with db.sync_session() as add:
        add.execute(select(Playlist.id).where(Playlist.id == playlist.id).with_for_update())
        task = asyncio.create_task(operation(playlist.id, ids))
        await asyncio.to_thread(_wait_for_blocked_backend)

        in_playlist = PlaylistMedia.playlist_id == playlist.id
        # NOWAIT: raises if the waiting operation already holds a track.
        add.execute(select(PlaylistMedia.id).where(in_playlist).with_for_update(nowait=True))
        add.execute(
            update(PlaylistMedia).where(in_playlist).values(position=PlaylistMedia.position + 1)
        )
        add.add(PlaylistMedia(playlist_id=playlist.id, media_details_id=ids[3], position=1))

    await asyncio.wait_for(task, timeout=10)

    assert [(position, media_id) for position, media_id, _ in _ordered(playlist.id)] == [
        (position, ids[n]) for position, n in enumerate(expected, start=1)
    ]


def _flat_playlist(numbers: list[int], match_filter: str = '!is_live') -> dict:
    """What yt-dlp itself returns for a flat playlist of these videos, with no network."""
    ydl = YoutubeDL(
        {'extract_flat': True, 'quiet': True, 'match_filter': match_filter_func(match_filter)}
    )
    playlist = {
        '_type': 'playlist',
        'id': 'PLpositions',
        'title': 'Album',
        'extractor': 'youtube:tab',
        'extractor_key': 'YoutubeTab',
        'webpage_url': SOURCE_URL,
        'entries': [
            {
                '_type': 'url',
                'ie_key': 'Youtube',
                'id': f'pos{n:08d}',
                'url': f'https://www.youtube.com/watch?v=pos{n:08d}',
                'title': f'track {n}',
            }
            for n in numbers
        ],
    }
    return ydl.process_ie_result(playlist, download=False)


@pytest.mark.parametrize(
    ('match_filter', 'expected'),
    [('!is_live', [1, 2, 3, 4]), ('title ~= [24]$', [2, 4])],
    ids=['whole_list', 'filtered'],
)
def test_flat_entries_get_their_place_in_the_source_playlist(match_filter, expected):
    entries = extract_entries_from_info(_flat_playlist([1, 2, 3, 4], match_filter))

    assert [entry['playlist_index'] for entry in entries] == expected


def _check_subscription(source: list[int], finish_order: list[int]) -> None:
    """One check of a playlist subscription whose populate jobs finish in `finish_order`."""
    sub = SubscriptionDTO(
        id=1,
        url=SOURCE_URL,
        channel='Album',
        media_type=MediaType.AUDIO,
        audio_only=True,
        job_type=JobType.PLAYLIST_SUBSCRIPTION,
        user_id=1,
    )
    with patch('tasks.subscriptions.get_url_info', return_value=_flat_playlist(source)):
        jobs = create_download_jobs_from_subs_impl([serialize_subscription(sub)])
    refresh_playlist_source_indexes(jobs)
    by_url = {job['url']: job for job in jobs}
    for n in finish_order:
        dto = deserialize_download_job(by_url[f'https://www.youtube.com/watch?v=pos{n:08d}'])
        _handle_playlist_creation(dto.model_copy(update={'existing_media_details_id': _media(n)}))


def _tracks() -> list[tuple[int, int | None]]:
    """(video number, source_index) in playlist order."""
    playlist = playlist_repo.sync_get_playlist_by_source_url(SOURCE_URL)
    with db.sync_session() as session:
        rows = session.execute(
            select(MediaDetails.url, PlaylistMedia.source_index)
            .join(PlaylistMedia, PlaylistMedia.media_details_id == MediaDetails.id)
            .where(PlaylistMedia.playlist_id == playlist.id)
            .order_by(PlaylistMedia.position)
        ).all()
    return [(int(url[-8:]), source_index) for url, source_index in rows]


def test_subscription_keeps_source_order_as_the_source_changes(test_database):
    playlist_repo.sync_create_playlist(name='Album', source_url=SOURCE_URL)
    _check_subscription([1, 2, 3], finish_order=[3, 1, 2])
    assert _tracks() == [(1, 1), (2, 2), (3, 3)]

    # New videos on top, one at a time: each renumbers everything below it.
    _check_subscription([4, 1, 2, 3], finish_order=[4])
    _check_subscription([5, 4, 1, 2, 3], finish_order=[5])
    assert [n for n, _ in _tracks()] == [5, 4, 1, 2, 3]

    # 4 and 1 leave the source, 6 joins in the middle and 7 at the end.
    _check_subscription([5, 2, 6, 3, 7], finish_order=[7, 6])
    assert _tracks() == [(5, 1), (4, None), (1, None), (2, 2), (6, 3), (3, 4), (7, 5)]


def test_refresh_indexes_older_rows_and_keeps_the_users_order(test_database):
    """Rows from before source_index existed get one, and nothing already there moves."""
    playlist = playlist_repo.sync_create_playlist(name='Album', source_url=SOURCE_URL)
    for n in (3, 50, 1, 2):
        playlist_repo.sync_add_media_to_playlist(playlist.id, _media(n))

    _check_subscription([1, 2, 3], finish_order=[])

    assert _tracks() == [(3, 3), (50, None), (1, 1), (2, 2)]


@pytest.mark.parametrize('pipeline', ['subscription', 'direct'])
def test_pipelines_refresh_before_dropping_downloaded_videos(pipeline):
    from tasks.scheduling import _fan_out_download_chains
    from tasks.subscriptions import _check_subscriptions

    jobs = [{'url': 'u', 'source_playlist_url': SOURCE_URL, 'source_playlist_index': 1}]
    calls = []
    with (
        patch('tasks.subscriptions.create_download_jobs_from_subs_impl', return_value=jobs),
        patch('tasks.scheduling.expand_playlists_impl', return_value=jobs),
        patch(
            'repositories.playlists.sync_refresh_source_indexes',
            side_effect=lambda *args: calls.append(args),
        ),
        patch(
            'tasks.media.filter_completed_downloads_impl',
            side_effect=lambda _jobs: calls.append('filter') or [],
        ),
    ):
        if pipeline == 'subscription':
            _check_subscriptions(None, [{'id': 1}], 0)
        else:
            _fan_out_download_chains([], set())

    assert calls == [(SOURCE_URL, {'u': 1}), 'filter']
