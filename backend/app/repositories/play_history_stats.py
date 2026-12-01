"""Listening statistics over one user's play history.

Two rules hold throughout:
- Imported rows (seeded from `playback_state`) say *that* and *when* something was played,
  never for how long. They count as plays — the calendar, streaks, rewatches, share of
  library — and are left out of every figure measured in time. One stands for `plays`
  plays, so per-item and all-time totals sum that column; per-day figures count it once.
- Days, weeks and hours are the user's local ones (`HistoryScope.tz`).

No caching, unlike `repositories/stats.py`: these are indexed single-user queries, and a
figure that lags a play by five minutes looks broken right after watching something.
"""

from datetime import date, datetime, timedelta

from sqlalchemy import Float, String, and_, case, cast, distinct, func, literal
from sqlmodel import select

from database import db
from local_time import day_bounds_utc, local_bounds_utc, local_ts, to_local, today_in
from models import (
    LIBRARY_MEDIA_TYPES,
    MediaAccess,
    MediaDetails,
    MediaTag,
    MediaType,
    PlaylistMedia,
    PlaySession,
    Tag,
    TaskStatus,
    User,
)
from repositories.play_history import (
    HistoryScope,
    available_media_ids,
    history_search_condition,
    serialize_session,
)

CALENDAR_DEFAULT_DAYS = 365
DAY_WINDOW = 90
WEEK_WINDOW = 52
ON_THIS_DAY_YEARS = (1, 2, 3)
ON_THIS_DAY_LIMIT = 50


def _timed(scope: HistoryScope) -> list:
    return [*scope.conditions(), PlaySession.imported.is_(False)]


def _is_audio():
    return PlaySession.media_type == MediaType.AUDIO


def _monday(day: date) -> date:
    return day - timedelta(days=day.weekday())


def _shift_years(day: date, years: int) -> date:
    try:
        return day.replace(year=day.year - years)
    except ValueError:  # Feb 29 in a year that has none
        return day.replace(year=day.year - years, day=28)


def _window_start(scope_today: date, granularity: str, first_local: date | None) -> date:
    if granularity == 'day':
        return scope_today - timedelta(days=DAY_WINDOW - 1)
    if granularity == 'week':
        return _monday(scope_today) - timedelta(weeks=WEEK_WINDOW - 1)
    first = first_local or scope_today
    return date(first.year, first.month, 1)


def _bucket_keys(start: date, end: date, granularity: str) -> list[str]:
    keys = []
    if granularity == 'month':
        year, month = start.year, start.month
        while (year, month) <= (end.year, end.month):
            keys.append(f'{year}-{month:02d}')
            year, month = (year + 1, 1) if month == 12 else (year, month + 1)
        return keys
    step = timedelta(weeks=1) if granularity == 'week' else timedelta(days=1)
    current = _monday(start) if granularity == 'week' else start
    while current <= end:
        keys.append(current.isoformat())
        current += step
    return keys


def _bucket_key(bucket: datetime, granularity: str) -> str:
    return bucket.strftime('%Y-%m') if granularity == 'month' else bucket.date().isoformat()


async def over_time(scope: HistoryScope, granularity: str) -> dict:
    """Listening time per local day / week / month, audio and video apart.

    Windows: the last 90 days, the last 52 weeks, or every month since tracking began.
    Every bucket in the window is present, zeros included.
    """
    today = today_in(scope.tz)
    async with db.get_async_session() as session:
        first = (
            await session.execute(select(func.min(PlaySession.started_at)).where(*_timed(scope)))
        ).scalar()
        first_local = to_local(first, scope.tz).date() if first else None
        start = _window_start(today, granularity, first_local)
        start_utc, _ = day_bounds_utc(scope.tz, start)

        bucket = func.date_trunc(granularity, local_ts(PlaySession.started_at, scope.tz))
        rows = (
            await session.execute(
                select(
                    bucket.label('bucket'),
                    func.sum(case((_is_audio(), PlaySession.listened_seconds), else_=0)),
                    func.sum(case((_is_audio(), 0), else_=PlaySession.listened_seconds)),
                    func.count(),
                )
                .where(*_timed(scope), PlaySession.started_at >= start_utc)
                .group_by('bucket')
            )
        ).all()

    by_key = {_bucket_key(b, granularity): (a, v, n) for b, a, v, n in rows}
    periods = []
    for key in _bucket_keys(start, today, granularity):
        audio, video, plays = by_key.get(key, (0, 0, 0))
        periods.append(
            {
                'period': key,
                'audio_seconds': float(audio or 0),
                'video_seconds': float(video or 0),
                'plays': int(plays or 0),
            }
        )
    return {'granularity': granularity, 'periods': periods}


async def calendar(
    scope: HistoryScope,
    *,
    start: date | None = None,
    end: date | None = None,
    query: str | None = None,
) -> dict:
    """Plays per local day from `start` to `end` inclusive, imported plays included.

    `end` defaults to today and never passes it; `start` defaults to 364 days before `end`.
    With `query`, only matching plays count. `first_date` is the earliest day with a
    counted play at any time, so a client knows how far back paging can go.
    """
    today = today_in(scope.tz)
    end = min(end or today, today)
    start = start or end - timedelta(days=CALENDAR_DEFAULT_DAYS - 1)
    start_utc, _ = day_bounds_utc(scope.tz, start)
    _, end_utc = day_bounds_utc(scope.tz, end)
    conditions = scope.conditions()
    if query:
        conditions.append(history_search_condition(query))
    day = func.date_trunc('day', local_ts(PlaySession.started_at, scope.tz))
    async with db.get_async_session() as session:
        rows = (
            await session.execute(
                select(
                    day.label('day'),
                    func.count(),
                    func.sum(case((PlaySession.imported, 0), else_=PlaySession.listened_seconds)),
                )
                .where(
                    *conditions,
                    PlaySession.started_at >= start_utc,
                    PlaySession.started_at < end_utc,
                )
                .group_by('day')
                .order_by('day')
            )
        ).all()
        first = (
            await session.execute(select(func.min(PlaySession.started_at)).where(*conditions))
        ).scalar()
    data = [
        {'date': d.date().isoformat(), 'count': int(n), 'seconds': float(s or 0)}
        for d, n, s in rows
    ]
    return {
        'data': data,
        'max_count': max((d['count'] for d in data), default=0),
        'total_days_active': len(data),
        'start_date': start.isoformat(),
        'end_date': end.isoformat(),
        'first_date': to_local(first, scope.tz).date().isoformat() if first else None,
    }


def streaks(days: list[date], today: date) -> tuple[int, int]:
    """(current, longest) runs of consecutive days in a sorted, distinct `days`.

    A current streak survives until the end of the day after its last play, so it
    doesn't read as broken first thing in the morning.
    """
    longest = run = 0
    previous = None
    for day in days:
        run = run + 1 if previous is not None and day - previous == timedelta(days=1) else 1
        longest = max(longest, run)
        previous = day
    current = run if previous is not None and (today - previous).days <= 1 else 0
    return current, longest


def _library_conditions(scope: HistoryScope) -> list:
    conditions = [
        MediaDetails.status == TaskStatus.COMPLETE,
        MediaDetails.media_type.in_(LIBRARY_MEDIA_TYPES),
        MediaDetails.id.in_(
            select(MediaAccess.media_details_id).where(MediaAccess.user_id == scope.user_id)
        ),
    ]
    if scope.channel:
        conditions.append(MediaDetails.channel == scope.channel)
    if scope.playlist_id is not None:
        conditions.append(
            MediaDetails.id.in_(
                select(PlaylistMedia.media_details_id).where(
                    PlaylistMedia.playlist_id == scope.playlist_id
                )
            )
        )
    return conditions


async def summary(scope: HistoryScope, *, is_admin: bool = False) -> dict:
    """Headline figures: period totals, streaks, sessions, completion, library coverage."""
    today = today_in(scope.tz)
    period_starts = {
        'week': day_bounds_utc(scope.tz, _monday(today))[0],
        'month': local_bounds_utc(scope.tz, today.year, today.month)[0],
        'year': local_bounds_utc(scope.tz, today.year)[0],
    }
    timed = ~PlaySession.imported

    def seconds_since(start):
        return func.coalesce(
            func.sum(
                case(
                    (and_(timed, PlaySession.started_at >= start), PlaySession.listened_seconds),
                    else_=0,
                )
            ),
            0,
        )

    def plays_since(start):
        return func.count(case((PlaySession.started_at >= start, 1)))

    async with db.get_async_session() as session:
        user = await session.get(User, scope.user_id)
        totals = (
            await session.execute(
                select(
                    *(seconds_since(s) for s in period_starts.values()),
                    *(plays_since(s) for s in period_starts.values()),
                    func.coalesce(
                        func.sum(case((timed, PlaySession.listened_seconds), else_=0)), 0
                    ),
                    func.coalesce(func.sum(PlaySession.plays), 0),
                    func.count(case((timed, 1))),
                    func.count(case((and_(timed, PlaySession.completed), 1))),
                    func.avg(
                        case(
                            (
                                and_(timed, PlaySession.listened_seconds > 0),
                                PlaySession.listened_seconds,
                            )
                        )
                    ),
                    func.min(case((timed, PlaySession.started_at))),
                ).where(*scope.conditions())
            )
        ).one()
        week_s, month_s, year_s, week_p, month_p, year_p = totals[:6]
        all_s, all_p, timed_count, completed_count, avg_session, tracking_since = totals[6:]

        day = func.date_trunc('day', local_ts(PlaySession.started_at, scope.tz))
        active_days = [
            row[0].date()
            for row in (
                await session.execute(
                    select(distinct(day).label('day')).where(*scope.conditions()).order_by('day')
                )
            ).all()
        ]

        longest_play = (
            (
                await session.execute(
                    select(PlaySession)
                    .where(*_timed(scope), PlaySession.listened_seconds > 0)
                    .order_by(PlaySession.listened_seconds.desc(), PlaySession.id.desc())
                    .limit(1)
                )
            )
            .scalars()
            .first()
        )

        library = _library_conditions(scope)
        library_total = (
            await session.execute(
                select(func.count()).select_from(MediaDetails).where(and_(*library))
            )
        ).scalar() or 0
        played_ids = select(PlaySession.media_details_id).where(
            PlaySession.user_id == scope.user_id, PlaySession.media_details_id.is_not(None)
        )
        library_played = (
            await session.execute(
                select(func.count())
                .select_from(MediaDetails)
                .where(and_(*library, MediaDetails.id.in_(played_ids)))
            )
        ).scalar() or 0

        longest = None
        if longest_play is not None:
            available = await available_media_ids(
                session, scope.user_id, is_admin, [longest_play.media_details_id]
            )
            longest = serialize_session(longest_play, available)

    current_streak, longest_streak = streaks(active_days, today)
    return {
        'recording': bool(user.keep_play_history) if user else False,
        'tracking_since': tracking_since.isoformat() if tracking_since else None,
        'totals': {
            'week': {'seconds': float(week_s), 'plays': int(week_p)},
            'month': {'seconds': float(month_s), 'plays': int(month_p)},
            'year': {'seconds': float(year_s), 'plays': int(year_p)},
            'all': {'seconds': float(all_s), 'plays': int(all_p)},
        },
        'current_streak': current_streak,
        'longest_streak': longest_streak,
        'days_active': len(active_days),
        'avg_session_seconds': float(avg_session) if avg_session is not None else None,
        'longest_session': longest,
        'completion_rate': (completed_count / timed_count) if timed_count else None,
        'library_total': int(library_total),
        'library_played': int(library_played),
    }


async def rhythm(scope: HistoryScope) -> dict:
    """Listening time by local weekday (0 = Monday) and the hour a session started in."""
    local = local_ts(PlaySession.started_at, scope.tz)
    weekday = cast(func.extract('isodow', local), Float) - 1
    hour = cast(func.extract('hour', local), Float)
    async with db.get_async_session() as session:
        rows = (
            await session.execute(
                select(
                    weekday.label('weekday'),
                    hour.label('hour'),
                    func.sum(PlaySession.listened_seconds),
                    func.count(),
                )
                .where(*_timed(scope))
                .group_by('weekday', 'hour')
            )
        ).all()
    cells = [
        {'weekday': int(w), 'hour': int(h), 'seconds': float(s or 0), 'plays': int(n)}
        for w, h, s, n in rows
    ]
    return {'cells': cells, 'max_seconds': max((c['seconds'] for c in cells), default=0.0)}


async def top(scope: HistoryScope, *, limit: int = 10, is_admin: bool = False) -> dict:
    """Most-listened items, channels and tags by time, and the most-replayed items."""
    seconds = func.sum(PlaySession.listened_seconds)
    # A hard-deleted item has lost its id; its plays still group together by title.
    item_key = case(
        (
            PlaySession.media_details_id.is_not(None),
            cast(PlaySession.media_details_id, String),
        ),
        else_=literal('t:') + func.coalesce(PlaySession.title, ''),
    )
    item_columns = (
        func.max(PlaySession.media_details_id),
        func.max(PlaySession.title),
        func.max(PlaySession.channel),
    )
    async with db.get_async_session() as session:
        item_rows = (
            await session.execute(
                select(*item_columns, seconds.label('seconds'), func.count())
                .where(*_timed(scope))
                .group_by(item_key)
                .having(seconds > 0)
                .order_by(seconds.desc(), func.max(PlaySession.title))
                .limit(limit)
            )
        ).all()
        plays = func.sum(PlaySession.plays)
        rewatch_rows = (
            await session.execute(
                select(*item_columns, seconds.label('seconds'), plays.label('plays'))
                .where(*scope.conditions())
                .group_by(item_key)
                .having(plays >= 2)
                .order_by(plays.desc(), seconds.desc(), func.max(PlaySession.title))
                .limit(limit)
            )
        ).all()
        channel_rows = (
            await session.execute(
                select(PlaySession.channel, seconds.label('seconds'), func.count())
                .where(*_timed(scope), PlaySession.channel.is_not(None))
                .group_by(PlaySession.channel)
                .having(seconds > 0)
                .order_by(seconds.desc(), PlaySession.channel)
                .limit(limit)
            )
        ).all()
        tag_rows = (
            await session.execute(
                select(Tag.id, Tag.name, seconds.label('seconds'), func.count())
                .select_from(PlaySession)
                .join(
                    MediaTag,
                    and_(
                        MediaTag.media_details_id == PlaySession.media_details_id,
                        MediaTag.user_id == scope.user_id,
                    ),
                )
                .join(Tag, Tag.id == MediaTag.tag_id)
                .where(*_timed(scope))
                .group_by(Tag.id, Tag.name)
                .having(seconds > 0)
                .order_by(seconds.desc(), Tag.name)
                .limit(limit)
            )
        ).all()
        available = await available_media_ids(
            session,
            scope.user_id,
            is_admin,
            [r[0] for r in item_rows] + [r[0] for r in rewatch_rows],
        )

    def item(row) -> dict:
        media_id, title, channel, secs, plays = row
        return {
            'media_details_id': media_id,
            'title': title,
            'channel': channel,
            'seconds': float(secs or 0),
            'plays': int(plays),
            'available': media_id in available,
        }

    return {
        'items': [item(r) for r in item_rows],
        'rewatched': [item(r) for r in rewatch_rows],
        'channels': [
            {'channel': c, 'seconds': float(s or 0), 'plays': int(n)} for c, s, n in channel_rows
        ],
        'tags': [
            {'tag_id': t, 'name': name, 'seconds': float(s or 0), 'plays': int(n)}
            for t, name, s, n in tag_rows
        ],
    }


async def on_this_day(scope: HistoryScope, *, is_admin: bool = False) -> dict:
    """What was played on today's date one, two and three years ago."""
    today = today_in(scope.tz)
    targets = [(n, _shift_years(today, n)) for n in ON_THIS_DAY_YEARS]
    async with db.get_async_session() as session:
        found = []
        for years_ago, day in targets:
            start, end = day_bounds_utc(scope.tz, day)
            plays = list(
                (
                    await session.execute(
                        select(PlaySession)
                        .where(
                            *scope.conditions(),
                            PlaySession.started_at >= start,
                            PlaySession.started_at < end,
                        )
                        .order_by(PlaySession.started_at.asc(), PlaySession.id.asc())
                        .limit(ON_THIS_DAY_LIMIT)
                    )
                )
                .scalars()
                .all()
            )
            found.append((years_ago, day, plays))
        available = await available_media_ids(
            session,
            scope.user_id,
            is_admin,
            [p.media_details_id for _, _, plays in found for p in plays],
        )
    return {
        'years': [
            {
                'years_ago': years_ago,
                'date': day.isoformat(),
                'sessions': [serialize_session(p, available) for p in plays],
            }
            for years_ago, day, plays in found
        ]
    }
