"""Listening stats and local-calendar helpers over play_sessions rows inserted directly."""

import uuid
from datetime import UTC, date, datetime, timedelta

from sqlalchemy import update

from database import db
from local_time import local_bounds_utc
from models import MediaAccess, MediaDetails, MediaTag, MediaType, PlaySession, Tag, User
from repositories import play_history as history_repo
from repositories import play_history_stats as stats
from repositories.play_history import HistoryScope

USER = 1
SCOPE = HistoryScope(user_id=USER)


def _now():
    return datetime.now(UTC).replace(tzinfo=None)


def _setup(test_database, *, grant=(1, 2)):
    with db.sync_session() as session:
        session.add(User(id=USER, username='listener', password_hash='x', is_approved=True))
        session.flush()
        session.execute(update(MediaDetails).values(owner_id=USER))
        for media_id in grant:
            session.add(MediaAccess(user_id=USER, media_details_id=media_id))


def _play(
    started_at,
    *,
    media_id=1,
    listened=600.0,
    imported=False,
    media_type=MediaType.AUDIO,
    channel='Rick Astley',
    title='Song',
    completed=False,
    plays=1,
):
    with db.sync_session() as session:
        session.add(
            PlaySession(
                session_uuid=uuid.uuid4(),
                user_id=USER,
                media_details_id=media_id,
                title=title,
                channel=channel,
                media_type=media_type,
                started_at=started_at,
                ended_at=started_at + timedelta(seconds=listened),
                listened_seconds=0 if imported else listened,
                media_seconds=0 if imported else listened,
                completed=completed,
                source='imported' if imported else 'library',
                imported=imported,
                plays=plays,
            )
        )


# --- local_time -------------------------------------------------------------------


def test_dst_day_is_23_hours_long():
    start, end = local_bounds_utc('America/New_York', 2026, 3, 8)
    assert start == datetime(2026, 3, 8, 5, 0)
    assert end == datetime(2026, 3, 9, 4, 0)


def test_month_and_year_bounds():
    assert local_bounds_utc('UTC', 2026, 12) == (datetime(2026, 12, 1), datetime(2027, 1, 1))
    assert local_bounds_utc('Europe/Berlin', 2026) == (
        datetime(2025, 12, 31, 23, 0),
        datetime(2026, 12, 31, 23, 0),
    )


def test_streaks():
    today = date(2026, 6, 10)
    days = [date(2026, 6, d) for d in (1, 2, 3, 5, 6, 9, 10)]
    assert stats.streaks(days, today) == (2, 3)
    # Yesterday's play keeps the streak alive until today ends.
    assert stats.streaks(days[:-1], today) == (1, 3)
    assert stats.streaks(days[:-2], today) == (0, 3)
    assert stats.streaks([], today) == (0, 0)


def test_feb_29_maps_to_feb_28():
    assert stats._shift_years(date(2028, 2, 29), 1) == date(2027, 2, 28)
    assert stats._shift_years(date(2028, 2, 29), 4) == date(2024, 2, 29)


# --- stats ------------------------------------------------------------------------


async def test_imported_rows_count_as_plays_but_not_time(test_database):
    _setup(test_database)
    now = _now()
    _play(now - timedelta(hours=1), listened=600)
    _play(now - timedelta(hours=2), imported=True)

    summary = await stats.summary(SCOPE)
    assert summary['totals']['all'] == {'seconds': 600.0, 'plays': 2}
    assert summary['recording'] is True
    assert summary['tracking_since'] is not None

    over_time = await stats.over_time(SCOPE, 'day')
    assert len(over_time['periods']) == 90
    assert sum(p['plays'] for p in over_time['periods']) == 1
    assert sum(p['audio_seconds'] for p in over_time['periods']) == 600

    calendar = await stats.calendar(SCOPE)
    assert sum(d['count'] for d in calendar['data']) == 2


async def test_an_imported_rows_plays_count_in_totals_but_once_per_day(test_database):
    _setup(test_database)
    now = _now()
    _play(now - timedelta(hours=1))
    _play(now - timedelta(days=40), imported=True, plays=5)

    summary = await stats.summary(SCOPE)
    assert summary['totals']['all']['plays'] == 6

    top = await stats.top(SCOPE)
    assert [(r['media_details_id'], r['plays']) for r in top['rewatched']] == [(1, 6)]

    calendar = await stats.calendar(SCOPE)
    assert sorted(d['count'] for d in calendar['data']) == [1, 1]


async def test_days_are_the_users_local_days(test_database):
    _setup(test_database)
    late = datetime.combine(_now().date() - timedelta(days=3), datetime.min.time()) + timedelta(
        hours=23, minutes=30
    )
    _play(late)

    utc_day = late.date()
    berlin_day = utc_day + timedelta(days=1)
    in_utc = await history_repo.sessions_for_day(SCOPE, utc_day)
    in_berlin = await history_repo.sessions_for_day(
        HistoryScope(user_id=USER, tz='Europe/Berlin'), berlin_day
    )
    assert len(in_utc['sessions']) == 1
    assert len(in_berlin['sessions']) == 1

    calendar = await stats.calendar(HistoryScope(user_id=USER, tz='Europe/Berlin'))
    assert [d['date'] for d in calendar['data']] == [berlin_day.isoformat()]


async def test_rhythm_uses_local_weekday_and_hour(test_database):
    _setup(test_database)
    _play(datetime(2026, 1, 5, 23, 30))  # Monday 23:30 UTC = Tuesday 00:30 in Berlin
    utc = await stats.rhythm(SCOPE)
    berlin = await stats.rhythm(HistoryScope(user_id=USER, tz='Europe/Berlin'))
    assert [(c['weekday'], c['hour']) for c in utc['cells']] == [(0, 23)]
    assert [(c['weekday'], c['hour']) for c in berlin['cells']] == [(1, 0)]


async def test_streaks_from_history(test_database):
    _setup(test_database)
    now = _now()
    for days_ago in (0, 1, 2, 5, 6):
        _play(now - timedelta(days=days_ago, minutes=1), imported=days_ago == 5)
    summary = await stats.summary(SCOPE)
    assert summary['longest_streak'] >= 3
    assert summary['days_active'] >= 4


async def test_top_rewatched_and_tags(test_database):
    _setup(test_database)
    with db.sync_session() as session:
        tag = Tag(user_id=USER, name='favourites')
        session.add(tag)
        session.flush()
        session.add(MediaTag(user_id=USER, media_details_id=2, tag_id=tag.id))
    now = _now()
    _play(now - timedelta(hours=5), media_id=1, listened=100, title='One')
    _play(now - timedelta(hours=4), media_id=2, listened=900, title='Two', channel='MusRest')
    _play(now - timedelta(hours=3), media_id=1, imported=True, title='One')
    _play(now - timedelta(hours=2), media_id=1, listened=50, title='One')

    top = await stats.top(SCOPE)
    assert [i['title'] for i in top['items']] == ['Two', 'One']
    assert top['items'][1]['seconds'] == 150
    assert top['items'][0]['available'] is True
    assert top['rewatched'][0]['title'] == 'One'
    assert top['rewatched'][0]['plays'] == 3
    assert [c['channel'] for c in top['channels']] == ['MusRest', 'Rick Astley']
    assert top['tags'] == [{'tag_id': tag.id, 'name': 'favourites', 'seconds': 900.0, 'plays': 1}]


async def test_completion_and_library_share(test_database):
    _setup(test_database)
    now = _now()
    _play(now - timedelta(hours=2), completed=True)
    _play(now - timedelta(hours=1))
    summary = await stats.summary(SCOPE)
    assert summary['completion_rate'] == 0.5
    assert summary['library_total'] == 2
    assert summary['library_played'] == 1
    assert summary['longest_session']['listened_seconds'] == 600


async def test_channel_filter(test_database):
    _setup(test_database)
    now = _now()
    _play(now - timedelta(hours=2), media_id=1, channel='Rick Astley')
    _play(now - timedelta(hours=1), media_id=2, channel='MusRest', listened=60)
    scoped = await stats.summary(HistoryScope(user_id=USER, channel='MusRest'))
    assert scoped['totals']['all'] == {'seconds': 60.0, 'plays': 1}
    assert scoped['library_total'] == 1


async def test_on_this_day(test_database):
    _setup(test_database)
    today = _now().date()
    a_year_ago = stats._shift_years(today, 1)
    _play(datetime.combine(a_year_ago, datetime.min.time()) + timedelta(hours=12))
    result = await stats.on_this_day(SCOPE)
    by_years = {y['years_ago']: y for y in result['years']}
    assert len(by_years[1]['sessions']) == 1
    assert by_years[2]['sessions'] == []
