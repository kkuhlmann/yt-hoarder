"""Per-user play history: recording sessions, browsing them, clearing them.

History is personal. Every function here is scoped to one user, and nothing takes an
admin's all-users view: an admin sees their own history like anyone else.
"""

import uuid
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from typing import Literal

from sqlalchemy import and_, case, delete, false, func, or_, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlmodel import select

from database import db
from local_time import day_bounds_utc
from models import (
    MediaAccess,
    MediaDetails,
    Playlist,
    PlaylistMedia,
    PlaySession,
    TaskStatus,
    User,
    utc_now,
)
from repositories import media_access as ma_repo
from repositories import playlist_access as pa_repo
from repositories.media_details import build_search_condition
from repositories.pagination import page_count
from schemas import PlaySessionUpsert

UpsertResult = Literal['recorded', 'discarded', 'not_found']

MAX_CLOCK_SKEW = timedelta(minutes=5)
# An outbox older than this is more likely a stale device than a real session.
MAX_SESSION_AGE = timedelta(days=180)
LISTEN_SLACK_SECONDS = 120
# Content time can outrun wall time only by the playback rate.
MAX_MEDIA_TO_LISTEN_RATIO = 3.5
COMPLETE_FRACTION = 0.95
DAY_SESSION_LIMIT = 500


@dataclass(frozen=True)
class HistoryScope:
    """Whose history, in which zone, narrowed by the Stats page's channel/playlist filter.

    Channel matches the snapshot, so a play stays findable after its media is gone.
    Playlist matches current membership.
    """

    user_id: int
    tz: str = 'UTC'
    channel: str | None = None
    playlist_id: int | None = None

    def conditions(self) -> list:
        conditions = [PlaySession.user_id == self.user_id]
        if self.channel:
            conditions.append(PlaySession.channel == self.channel)
        if self.playlist_id is not None:
            conditions.append(
                PlaySession.media_details_id.in_(
                    select(PlaylistMedia.media_details_id).where(
                        PlaylistMedia.playlist_id == self.playlist_id
                    )
                )
            )
        return conditions


def _naive_utc(value: datetime) -> datetime:
    if value.tzinfo is not None:
        return value.astimezone(UTC).replace(tzinfo=None)
    return value


async def _accessible_playlist_id(
    session, user_id: int, playlist_id: int | None, is_admin: bool
) -> int | None:
    """The playlist id if the caller can see it, else None — never an FK error."""
    if playlist_id is None or playlist_id <= 0:
        return None
    playlist = await session.get(Playlist, playlist_id)
    if playlist is None:
        return None
    if is_admin or playlist.user_id == user_id or await pa_repo.has_access(user_id, playlist_id):
        return playlist_id
    return None


async def upsert_session(
    user_id: int,
    session_uuid: uuid.UUID,
    body: PlaySessionUpsert,
    *,
    is_admin: bool = False,
) -> UpsertResult:
    """Create or extend one play session.

    'discarded' means the server chose not to keep it (history paused, cleared since the
    session began, or too old); the client should drop it. 'not_found' means the media is
    gone or not the caller's to play, or the uuid belongs to another session.
    """
    now = utc_now()
    ended_at = min(_naive_utc(body.ended_at), now + MAX_CLOCK_SKEW)
    started_at = min(_naive_utc(body.started_at), ended_at)
    if started_at < now - MAX_SESSION_AGE:
        return 'discarded'

    async with db.get_async_session() as session:
        user = await session.get(User, user_id)
        if user is None:
            return 'not_found'
        if not user.keep_play_history:
            return 'discarded'
        if user.play_history_cleared_at and started_at < user.play_history_cleared_at:
            return 'discarded'

        existing = (
            await session.execute(
                select(PlaySession).where(PlaySession.session_uuid == session_uuid)
            )
        ).scalar_one_or_none()
        if existing is not None:
            if existing.user_id != user_id or existing.media_details_id != body.media_details_id:
                return 'not_found'
            snapshot = existing
            playlist_id = existing.playlist_id
        else:
            media = await session.get(MediaDetails, body.media_details_id)
            if media is None or not await ma_repo.user_can_access_media(
                user_id, media, is_admin=is_admin
            ):
                return 'not_found'
            snapshot = media
            playlist_id = await _accessible_playlist_id(
                session, user_id, body.playlist_id, is_admin
            )

        duration = snapshot.duration
        listened = min(
            body.listened_seconds, (ended_at - started_at).total_seconds() + LISTEN_SLACK_SECONDS
        )
        media_seconds = min(body.media_seconds, listened * MAX_MEDIA_TO_LISTEN_RATIO + 60)

        def cap(position: float | None) -> float | None:
            if position is None or not duration:
                return position
            return min(position, duration + 60)

        end_position = cap(body.end_position)
        reached = [p for p in (cap(body.max_position), end_position) if p is not None]
        max_position = max(reached) if reached else None
        completed = body.ended or bool(
            duration and max_position is not None and max_position >= duration * COMPLETE_FRACTION
        )

        stmt = pg_insert(PlaySession).values(
            session_uuid=session_uuid,
            user_id=user_id,
            media_details_id=body.media_details_id,
            playlist_id=playlist_id,
            title=snapshot.title,
            channel=snapshot.channel,
            media_type=snapshot.media_type,
            duration=duration,
            started_at=started_at,
            ended_at=ended_at,
            listened_seconds=listened,
            media_seconds=media_seconds,
            start_position=cap(body.start_position),
            end_position=end_position,
            max_position=max_position,
            completed=completed,
            source=body.source,
            device=body.device,
            offline=body.offline,
            imported=False,
            plays=1,
        )
        current = PlaySession.__table__.c
        new = stmt.excluded
        stmt = stmt.on_conflict_do_update(
            constraint='uq_play_sessions_session_uuid',
            # Totals only grow, so heartbeats can arrive late, twice, or out of order.
            set_={
                'ended_at': func.greatest(current.ended_at, new.ended_at),
                'listened_seconds': func.greatest(current.listened_seconds, new.listened_seconds),
                'media_seconds': func.greatest(current.media_seconds, new.media_seconds),
                'max_position': func.greatest(current.max_position, new.max_position),
                'end_position': case(
                    (new.ended_at >= current.ended_at, new.end_position),
                    else_=current.end_position,
                ),
                'completed': or_(current.completed, new.completed),
            },
            # Two first-heartbeats can race past the existence check above; this keeps
            # the loser from writing into a session that isn't its own.
            where=and_(
                current.user_id == new.user_id,
                current.media_details_id.is_not_distinct_from(new.media_details_id),
            ),
        ).returning(current.id)
        row = (await session.execute(stmt)).first()
        await session.commit()
        return 'recorded' if row is not None else 'not_found'


async def get_play_count(user_id: int, media_details_id: int) -> int:
    """How many times the user has played one item, imported plays included."""
    async with db.get_async_session() as session:
        return (
            await session.execute(
                select(func.coalesce(func.sum(PlaySession.plays), 0)).where(
                    PlaySession.user_id == user_id,
                    PlaySession.media_details_id == media_details_id,
                )
            )
        ).scalar() or 0


async def available_media_ids(session, user_id: int, is_admin: bool, media_ids) -> set[int]:
    """Which of `media_ids` the user can play right now: finished, and theirs or shared."""
    ids = {i for i in media_ids if i is not None}
    if not ids:
        return set()
    conditions = [MediaDetails.id.in_(ids), MediaDetails.status == TaskStatus.COMPLETE]
    if not is_admin:
        conditions.append(
            or_(
                MediaDetails.owner_id == user_id,
                MediaDetails.id.in_(
                    select(MediaAccess.media_details_id).where(MediaAccess.user_id == user_id)
                ),
            )
        )
    rows = await session.execute(select(MediaDetails.id).where(and_(*conditions)))
    return {row[0] for row in rows}


def serialize_session(play: PlaySession, available: set[int]) -> dict:
    return {
        'session_uuid': str(play.session_uuid),
        'media_details_id': play.media_details_id,
        'title': play.title,
        'channel': play.channel,
        'media_type': play.media_type.value,
        'duration': play.duration,
        'started_at': play.started_at.isoformat(),
        'ended_at': play.ended_at.isoformat(),
        'listened_seconds': play.listened_seconds,
        'media_seconds': play.media_seconds,
        'start_position': play.start_position,
        'end_position': play.end_position,
        'max_position': play.max_position,
        'completed': play.completed,
        'source': play.source,
        'playlist_id': play.playlist_id,
        'device': play.device,
        'offline': play.offline,
        'imported': play.imported,
        'available': play.media_details_id in available,
    }


async def _serialize_all(session, plays: list[PlaySession], scope: HistoryScope, is_admin):
    available = await available_media_ids(
        session, scope.user_id, is_admin, (p.media_details_id for p in plays)
    )
    return [serialize_session(p, available) for p in plays]


def history_search_condition(query: str):
    """Snapshot title or channel matches `query`, with the library's `&&` / `||` syntax.

    A query of nothing but operators matches nothing, rather than everything.
    """
    condition = build_search_condition(query, columns=(PlaySession.title, PlaySession.channel))
    return false() if condition is None else condition


async def sessions_for_day(
    scope: HistoryScope, day: date, *, query: str | None = None, is_admin: bool = False
) -> dict:
    """Every play that started on one local day, in the order they happened.

    With `query`, only the plays matching it.
    """
    start, end = day_bounds_utc(scope.tz, day)
    conditions = [
        *scope.conditions(),
        PlaySession.started_at >= start,
        PlaySession.started_at < end,
    ]
    if query:
        conditions.append(history_search_condition(query))
    async with db.get_async_session() as session:
        plays = list(
            (
                await session.execute(
                    select(PlaySession)
                    .where(and_(*conditions))
                    .order_by(PlaySession.started_at.asc(), PlaySession.id.asc())
                    .limit(DAY_SESSION_LIMIT)
                )
            )
            .scalars()
            .all()
        )
        sessions = await _serialize_all(session, plays, scope, is_admin)
    return {
        'date': day.isoformat(),
        'sessions': sessions,
        'listened_seconds': sum(p.listened_seconds for p in plays if not p.imported),
    }


async def search_sessions(
    scope: HistoryScope,
    query: str,
    *,
    page: int = 1,
    page_size: int = 50,
    is_admin: bool = False,
) -> dict:
    """Plays whose snapshot title or channel matches, newest first.

    Same `&&` / `||` syntax as the library search box.
    """
    conditions = [*scope.conditions(), history_search_condition(query)]
    async with db.get_async_session() as session:
        total = (
            await session.execute(
                select(func.count()).select_from(PlaySession).where(and_(*conditions))
            )
        ).scalar() or 0
        plays = list(
            (
                await session.execute(
                    select(PlaySession)
                    .where(and_(*conditions))
                    .order_by(PlaySession.started_at.desc(), PlaySession.id.desc())
                    .offset((page - 1) * page_size)
                    .limit(page_size)
                )
            )
            .scalars()
            .all()
        )
        sessions = await _serialize_all(session, plays, scope, is_admin)
    return {
        'total': total,
        'page': page,
        'page_count': page_count(total, page_size),
        'sessions': sessions,
    }


async def clear_history(user_id: int) -> int:
    """Delete all of a user's history and refuse any session that began before now."""
    async with db.get_async_session() as session:
        result = await session.execute(delete(PlaySession).where(PlaySession.user_id == user_id))
        await session.execute(
            update(User).where(User.id == user_id).values(play_history_cleared_at=utc_now())
        )
        await session.commit()
        return result.rowcount
