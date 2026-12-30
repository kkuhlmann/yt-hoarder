"""Track positions in auto-created playlists.

A downloaded YouTube playlist's videos are added by populate jobs running in parallel on
the default lane. Positions must stay a contiguous 1..N with no duplicates, and follow the
source playlist's order rather than the order the jobs finish in.
"""

import asyncio
import threading
import time
from concurrent.futures import ThreadPoolExecutor

import pytest
from sqlalchemy import text, update
from sqlmodel import select

from database import db
from models import MediaDetails, MediaType, Playlist, PlaylistMedia
from repositories import media_details as md_repo
from repositories import playlists as playlist_repo
from schemas import DownloadJobDTO
from tasks.media import _handle_playlist_creation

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
