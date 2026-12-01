"""Play history: recording sessions, browsing them, and the listening stats built on them.

Every route is scoped to the caller. There is deliberately no `admin_view`: history is
personal, so an admin sees their own like anyone else.
"""

import uuid
from datetime import date
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status

from dependencies import checked_tz, get_required_user_id
from local_time import today_in
from repositories import play_history as history_repo
from repositories import play_history_stats as history_stats
from repositories.play_history import HistoryScope
from routers.stats import checked_playlist_id
from schemas import PlaySessionUpsert

router = APIRouter()

# 53 weeks: a year-wide grid widened back to the Sunday its first week starts on.
MAX_CALENDAR_DAYS = 371
SearchQuery = Query(default=None, min_length=1, max_length=200)


def history_scope(
    user_id: int = Depends(get_required_user_id),
    tz: str = Depends(checked_tz),
    channel: str | None = Query(default=None),
    playlist_id: int | None = Depends(checked_playlist_id),
) -> HistoryScope:
    return HistoryScope(user_id=user_id, tz=tz, channel=channel, playlist_id=playlist_id)


@router.put('/sessions/{session_uuid}', status_code=status.HTTP_200_OK)
async def record_session(
    session_uuid: uuid.UUID,
    body: PlaySessionUpsert,
    request: Request,
    user_id: int = Depends(get_required_user_id),
):
    """Create or extend a play session. Safe to repeat: totals only ever grow.

    Answers `{"recorded": false}` when the server keeps nothing — history is paused,
    was cleared after the session began, or the session is too old — so a client can
    drop it from any queue. 404 when the media is gone or isn't the caller's to play.
    """
    result = await history_repo.upsert_session(
        user_id, session_uuid, body, is_admin=request.state.is_admin
    )
    if result == 'not_found':
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail='Media not found')
    return {'recorded': result == 'recorded'}


@router.get('/day')
async def get_day(
    request: Request,
    day: date = Query(alias='date'),
    q: str | None = SearchQuery,
    scope: HistoryScope = Depends(history_scope),
):
    """Every play that started on one local day, oldest first.

    With `q`, only the plays matching it, in the syntax of `/history/search`.
    """
    return await history_repo.sessions_for_day(scope, day, query=q, is_admin=request.state.is_admin)


@router.get('/search')
async def search(
    request: Request,
    q: str = Query(min_length=1, max_length=200),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=50, ge=1, le=200),
    scope: HistoryScope = Depends(history_scope),
):
    """Plays whose title or channel matches `q` (`&&` / `||` as in the library), newest first."""
    return await history_repo.search_sessions(
        scope, q, page=page, page_size=page_size, is_admin=request.state.is_admin
    )


@router.get('/summary')
async def get_summary(request: Request, scope: HistoryScope = Depends(history_scope)):
    return await history_stats.summary(scope, is_admin=request.state.is_admin)


@router.get('/over-time')
async def get_over_time(
    granularity: Literal['day', 'week', 'month'] = 'day',
    scope: HistoryScope = Depends(history_scope),
):
    return await history_stats.over_time(scope, granularity)


@router.get('/calendar')
async def get_calendar(
    start: date | None = None,
    end: date | None = None,
    q: str | None = SearchQuery,
    scope: HistoryScope = Depends(history_scope),
):
    """Plays per local day from `start` to `end` (default: the year up to today).

    With `q`, only plays matching it, in the syntax of `/history/search`. `first_date` is
    the earliest day with such a play at any time, or null when there is none.
    """
    last = min(end or today_in(scope.tz), today_in(scope.tz))
    if start and start > last:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail='start is after end'
        )
    if start and (last - start).days + 1 > MAX_CALENDAR_DAYS:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=f'At most {MAX_CALENDAR_DAYS} days at a time',
        )
    return await history_stats.calendar(scope, start=start, end=end, query=q)


@router.get('/rhythm')
async def get_rhythm(scope: HistoryScope = Depends(history_scope)):
    return await history_stats.rhythm(scope)


@router.get('/top')
async def get_top(request: Request, scope: HistoryScope = Depends(history_scope)):
    return await history_stats.top(scope, is_admin=request.state.is_admin)


@router.get('/on-this-day')
async def get_on_this_day(request: Request, scope: HistoryScope = Depends(history_scope)):
    return await history_stats.on_this_day(scope, is_admin=request.state.is_admin)


@router.delete('')
async def clear(user_id: int = Depends(get_required_user_id)):
    """Delete all of your play history.

    Sessions that began before now are refused from here on, so another device still
    holding unsent plays can't bring them back.
    """
    return {'deleted': await history_repo.clear_history(user_id)}
