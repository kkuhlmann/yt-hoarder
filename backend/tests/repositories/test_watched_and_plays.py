"""The library's per-viewer play dimensions: "Watched date" folders, the play-count sort,
the never-played filter, and Stats' Most Played."""

import uuid
from datetime import datetime, timedelta

from database import db
from models import (
    MediaAccess,
    MediaDetails,
    MediaType,
    PlaybackState,
    PlaySession,
    TaskStatus,
    User,
)
from repositories import media_details
from repositories import play_history as history_repo
from repositories import stats as stats_repo

VIEWER = 1
OTHER = 2


def _setup(n_media=3):
    """Two users and `n_media` complete videos, all visible to VIEWER. Returns media ids."""
    with db.sync_session() as session:
        session.add(User(id=VIEWER, username='viewer', password_hash='x', is_approved=True))
        session.add(User(id=OTHER, username='other', password_hash='x', is_approved=True))
        session.flush()
        ids = []
        for i in range(n_media):
            media = MediaDetails(
                url=f'u://{i}',
                media_type=MediaType.VIDEO,
                title=f'Video {i}',
                channel='Chan',
                status=TaskStatus.COMPLETE,
                owner_id=VIEWER,
            )
            session.add(media)
            session.flush()
            session.add(MediaAccess(user_id=VIEWER, media_details_id=media.id))
            ids.append(media.id)
    return ids


def _play(media_id, started_at, user_id=VIEWER, imported=False, plays=1):
    with db.sync_session() as session:
        session.add(
            PlaySession(
                session_uuid=uuid.uuid4(),
                user_id=user_id,
                media_details_id=media_id,
                media_type=MediaType.VIDEO,
                started_at=started_at,
                ended_at=started_at + timedelta(minutes=5),
                listened_seconds=0 if imported else 300,
                media_seconds=0 if imported else 300,
                source='library',
                imported=imported,
                plays=plays,
            )
        )


def _keys(result):
    return [(g['key'], g['count']) for g in result['groups']]


async def test_watched_folders_drill_year_month_day(test_database):
    a, b, _c = _setup()
    _play(a, datetime(2026, 3, 2, 10))
    _play(a, datetime(2026, 3, 2, 18))  # same item, same day: one entry in that folder
    _play(a, datetime(2026, 3, 9, 10))  # same item, another day: in both day folders
    _play(b, datetime(2025, 12, 31, 12))

    kw = {'group_by': 'watched', 'user_id': VIEWER, 'rating_user_id': VIEWER}
    years = await media_details.get_media_groups(**kw)
    assert _keys(years) == [('2026', 1), ('2025', 1)]

    months = await media_details.get_media_groups(**kw, level='month', parent='2026')
    assert _keys(months) == [('2026-03', 1)]
    assert months['groups'][0]['label'] == 'March'

    days = await media_details.get_media_groups(**kw, level='day', parent='2026-03')
    assert _keys(days) == [('2026-03-09', 1), ('2026-03-02', 1)]
    assert days['groups'][1]['label'] == 'Monday 2'
    assert days['groups'][1]['sample_media_ids'] == [a]


async def test_watched_folders_follow_the_viewers_time_zone(test_database):
    a, *_ = _setup()
    _play(a, datetime(2026, 12, 31, 23, 30))  # New Year's Day in Berlin
    kw = {'group_by': 'watched', 'user_id': VIEWER, 'rating_user_id': VIEWER}
    assert _keys(await media_details.get_media_groups(**kw)) == [('2026', 1)]
    berlin = await media_details.get_media_groups(**kw, tz='Europe/Berlin')
    assert _keys(berlin) == [('2027', 1)]


async def test_watched_folders_are_the_viewers_own(test_database):
    a, b, _c = _setup()
    _play(a, datetime(2026, 3, 2, 10), user_id=OTHER)
    _play(b, datetime(2026, 3, 2, 10))
    # Admin all-users view: access unfiltered, but still the viewer's plays.
    result = await media_details.get_media_groups(
        group_by='watched', level='day', parent='2026-03', user_id=None, rating_user_id=VIEWER
    )
    assert [g['sample_media_ids'] for g in result['groups']] == [[b]]


async def test_watched_folders_skip_media_no_longer_visible(test_database):
    a, b, _c = _setup()
    _play(a, datetime(2026, 3, 2, 10))
    _play(b, datetime(2026, 3, 2, 11))
    with db.sync_session() as session:
        session.query(MediaAccess).filter(MediaAccess.media_details_id == a).delete()
    result = await media_details.get_media_groups(
        group_by='watched', level='day', parent='2026-03', user_id=VIEWER, rating_user_id=VIEWER
    )
    assert result['groups'][0]['count'] == 1


async def test_watched_leaf_lists_a_days_media(test_database):
    a, b, c = _setup()
    _play(a, datetime(2026, 3, 2, 10))
    _play(b, datetime(2026, 3, 3, 10))
    _play(c, datetime(2026, 3, 2, 23, 30))  # 3 March in Berlin

    async def listed(**filters):
        result = await media_details.get_all_media_details(
            user_id=VIEWER,
            playback_user_id=VIEWER,
            rating_user_id=VIEWER,
            status='COMPLETE',
            date_field='watched',
            **filters,
        )
        return sorted(r['id'] for r in result['records'])

    assert await listed(date_year=2026) == [a, b, c]
    assert await listed(date_year=2026, date_month=3, date_day=2) == [a, c]
    assert await listed(date_year=2026, date_month=3, date_day=2, tz='Europe/Berlin') == [a]
    assert await listed(date_year=2025) == []


async def _list(**kw):
    result = await media_details.get_all_media_details(
        user_id=VIEWER, playback_user_id=VIEWER, rating_user_id=VIEWER, status='COMPLETE', **kw
    )
    return result['records']


async def test_sort_by_play_count(test_database):
    a, b, c = _setup()
    now = datetime(2026, 5, 1)
    for _ in range(3):
        _play(b, now)
    _play(a, now, imported=True)
    _play(c, now, user_id=OTHER)  # someone else's plays don't count
    _play(c, now, user_id=OTHER)

    desc = await _list(sort_by='play_count', sort_direction='desc')
    assert [(r['id'], r['play_count']) for r in desc] == [(b, 3), (a, 1), (c, 0)]
    asc = await _list(sort_by='play_count', sort_direction='asc')
    assert [r['id'] for r in asc] == [c, a, b]


async def test_play_count_sums_an_imported_rows_plays(test_database):
    """An imported row carries the item's plays from before history; per-item counts sum it."""
    a, _b, _c = _setup()
    _play(a, datetime(2026, 4, 1), imported=True, plays=5)
    _play(a, datetime(2026, 5, 1))

    (row,) = [r for r in await _list() if r['id'] == a]
    assert row['play_count'] == 6
    assert await history_repo.get_play_count(VIEWER, a) == 6

    kw = {'group_by': 'watched', 'user_id': VIEWER, 'rating_user_id': VIEWER}
    assert _keys(await media_details.get_media_groups(**kw)) == [('2026', 1)]


async def test_most_played_reads_the_viewers_history(test_database):
    a, b, c = _setup()
    with db.sync_session() as session:
        session.get(MediaDetails, c).channel = 'Other chan'
    _play(a, datetime(2026, 4, 1), imported=True, plays=4)
    _play(b, datetime(2026, 4, 1))
    _play(c, datetime(2026, 4, 1))
    for _ in range(9):  # another user's plays never count, admin all-users view included
        _play(b, datetime(2026, 4, 2), user_id=OTHER)

    for scope in (VIEWER, None):
        result = await stats_repo.get_engagement_stats(VIEWER, user_id=scope)
        assert [(m['id'], m['plays']) for m in result['most_replayed']] == [(a, 4), (b, 1), (c, 1)]
        assert result['top_channels'] == [
            {'channel': 'Chan', 'total_plays': 5},
            {'channel': 'Other chan', 'total_plays': 1},
        ]

    scoped = await stats_repo.get_engagement_stats(VIEWER, channel='Other chan')
    assert [m['id'] for m in scoped['most_replayed']] == [c]


async def test_never_played_filter(test_database):
    a, b, c = _setup()
    _play(a, datetime(2026, 5, 1))
    with db.sync_session() as session:
        # A resume position without any recorded play (history paused, or cleared).
        session.add(
            PlaybackState(
                user_id=VIEWER,
                media_details_id=b,
                playback_position=30,
                last_accessed=datetime(2026, 5, 2),
            )
        )
    assert [r['id'] for r in await _list(never_played=True)] == [c]

    groups = await media_details.get_media_groups(
        group_by='channel', user_id=VIEWER, rating_user_id=VIEWER, never_played=True
    )
    assert _keys(groups) == [('Chan', 1)]


async def test_never_played_ignores_history_of_deleted_media(test_database):
    """A NULL media id in the NOT IN subquery would otherwise hide everything."""
    _a, _b, c = _setup()
    _play(None, datetime(2026, 5, 1))
    assert c in [r['id'] for r in await _list(never_played=True)]
