"""Track positions in auto-created playlists.

A downloaded YouTube playlist's videos are added by populate jobs running in parallel on
the default lane. Positions must stay a contiguous 1..N with no duplicates, and follow the
source playlist's order rather than the order the jobs finish in.
"""

import threading
from concurrent.futures import ThreadPoolExecutor

from sqlmodel import select

from database import db
from models import MediaDetails, MediaType, PlaylistMedia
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
