import calendar
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from enum import Enum

from sqlalchemy import and_, asc, case, delete, desc, exists, func, literal, or_
from sqlalchemy import select as sa_select
from sqlalchemy import update as sa_update
from sqlalchemy.dialects import postgresql
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import InstrumentedAttribute, aliased, joinedload
from sqlmodel import select

from database import db
from local_time import local_bounds_utc, local_ts
from logger import logger
from models import (
    IN_PLACE_SOURCES,
    LIBRARY_MEDIA_TYPES,
    NO_FILE_MEDIA_TYPES,
    STREAM_SUPERSEDING_TYPES,
    Clip,
    DownloadJob,
    MediaAccess,
    MediaDetails,
    MediaRating,
    MediaTag,
    MediaType,
    PlaybackState,
    Playlist,
    PlaylistMedia,
    PlaySession,
    SourceType,
    Tag,
    TaskRecord,
    TaskStatus,
    TranscriptBlock,
    utc_now,
)
from repositories.pagination import page_count
from services.cleanup import delete_file
from upload_urls import is_upload_url
from ytdlp.files import delete_thumbnail, kept_thumbnail_path, move_thumbnail
from ytdlp.urls import youtube_video_id

# Chunk size for url IN (...) lookups — a whole-channel enumeration can be thousands
# of URLs, well past Postgres' bind-parameter ceiling.
_URL_BATCH_SIZE = 1000

# Sentinels for group buckets that have no natural key
UNKNOWN_CHANNEL = 'Unknown channel'
UNTAGGED_KEY = 'untagged'
UNTAGGED_LABEL = 'Untagged'

# group_by date dimension -> MediaDetails column
_GROUP_DATE_FIELDS = {
    'downloaded': MediaDetails.downloaded_at,
    'released': MediaDetails.release_timestamp,
}
# When the viewer played an item. Per-user, from play_sessions, and in the viewer's own
# time zone, so it is handled apart from the MediaDetails columns above.
WATCHED_DATE_FIELD = 'watched'
WATCHED_LEVELS = ('year', 'month', 'day')

# Fields the upsert functions copy onto an existing row (None values are skipped).
_UPSERT_FIELDS = [
    'channel',
    'title',
    'playlist_index',
    'file_path',
    'file_size_bytes',
    'summary',
    'release_timestamp',
    'duration',
    'thumbnail_path',
    'status',
    'download_task_record_id',
    'transcript_task_record_id',
]


def _copy_upsert_fields(source: MediaDetails, target: MediaDetails) -> None:
    """Copy non-None upsert fields from source onto target.

    `status` gets special treatment: TaskStatus.NONE is the model default and means
    "not provided" — copying it would clobber a real status (e.g. COMPLETE) written
    by a concurrent chain between our existence check and this update.
    """
    for key in _UPSERT_FIELDS:
        value = getattr(source, key, None)
        if value is None:
            continue
        if key == 'status' and value == TaskStatus.NONE:
            continue
        setattr(target, key, value)


# --- Shared helpers ---


def build_search_condition(
    search: str,
    columns: Sequence[InstrumentedAttribute] = (MediaDetails.channel, MediaDetails.title),
):
    """Parse a search string into a match clause over `columns` (channel/title by default).

    Splits on '||' (OR) then '&&' (AND); '&&' binds tighter than '||'. Each term
    is a case-insensitive substring match against any one of `columns`. Single '&' /
    '|' are treated as literal characters (only the doubled forms are operators),
    so titles like 'Law & Order' keep matching literally. A single-term search
    collapses to exactly the previous behavior. Returns None when no non-empty
    terms survive (e.g. search is just '&&', '||', or whitespace).
    """
    or_groups = []
    for raw_group in search.split('||'):
        term_clauses = [
            or_(*(column.ilike(f'%{term}%') for column in columns))
            for term in (t.strip() for t in raw_group.split('&&'))
            if term
        ]
        if term_clauses:
            or_groups.append(and_(*term_clauses))
    if not or_groups:
        return None
    return or_(*or_groups)


def _date_folder_conditions(
    date_field: str | None,
    year: int | None,
    month: int | None,
    day: int | None,
    tz: str,
    viewer_id: int | None,
) -> list:
    """The range a date group folder selects: a year, a month, or (watched only) a day."""
    if not year:
        return []
    if date_field in _GROUP_DATE_FIELDS:
        field = _GROUP_DATE_FIELDS[date_field]
        if month:
            start = datetime(year, month, 1)
            end = datetime(year + 1, 1, 1) if month == 12 else datetime(year, month + 1, 1)
        else:
            start, end = datetime(year, 1, 1), datetime(year + 1, 1, 1)
        return [and_(field >= start, field < end)]
    if date_field == WATCHED_DATE_FIELD and viewer_id is not None:
        start, end = local_bounds_utc(tz, year, month, day if month else None)
        played = select(PlaySession.media_details_id).where(
            and_(
                PlaySession.user_id == viewer_id,
                PlaySession.started_at >= start,
                PlaySession.started_at < end,
            )
        )
        return [MediaDetails.id.in_(played)]
    return []


def _never_played_conditions(user_id: int) -> list:
    """Neither a recorded play nor a resume position.

    The resume half matters: playback_state keeps updating while history is paused and
    survives a history clear, and an item showing a progress bar is not unplayed.
    """
    return [
        # NOT IN over a NULL yields NULL for every row, hence the is_not(None).
        ~MediaDetails.id.in_(
            select(PlaySession.media_details_id).where(
                PlaySession.user_id == user_id, PlaySession.media_details_id.is_not(None)
            )
        ),
        ~MediaDetails.id.in_(
            select(PlaybackState.media_details_id).where(
                PlaybackState.user_id == user_id, PlaybackState.last_accessed.is_not(None)
            )
        ),
    ]


def play_counts_subquery(user_id: int):
    """(media_details_id, play_count) over one user's history, imported plays included."""
    return (
        sa_select(
            PlaySession.media_details_id.label('media_details_id'),
            func.sum(PlaySession.plays).label('play_count'),
        )
        .where(PlaySession.user_id == user_id, PlaySession.media_details_id.is_not(None))
        .group_by(PlaySession.media_details_id)
        .subquery()
    )


def _build_access_condition(user_id: int, status: str | None, include_owned: bool):
    """Scope a media query to what one user may see."""
    if status in (TaskStatus.DELETED.value, TaskStatus.SKIPPED.value):
        # DELETED records have no MediaAccess rows (removed during soft delete).
        # SKIPPED records should only show the owner's own skipped media.
        return MediaDetails.owner_id == user_id

    accessible_ids = select(MediaAccess.media_details_id).where(MediaAccess.user_id == user_id)
    if include_owned:
        return or_(MediaDetails.id.in_(accessible_ids), MediaDetails.owner_id == user_id)
    return MediaDetails.id.in_(accessible_ids)


def _accessible_to(user_id: int, media):
    """`media` (MediaDetails or an alias of it) is the user's own or shared with them."""
    shared = select(MediaAccess.media_details_id).where(MediaAccess.user_id == user_id)
    return or_(media.owner_id == user_id, media.id.in_(shared))


def _supersedes(full, lesser_type: MediaType):
    """What makes `full` (MediaDetails or an alias) supersede a `lesser_type` row of its URL.

    A transcript-only row gives way to downloaded media the user can search, so only a full
    row with transcript blocks counts: a downloaded video still awaiting its transcript
    leaves the entry visible meanwhile, and one deleted without keeping its transcript
    brings it back. A stream-only row gives way to anything COMPLETE that keeps more of the
    video, so an upgrade still in flight, or one that failed, leaves the item watchable.
    URL and access are the caller's to add.
    """
    if lesser_type == MediaType.TRANSCRIPT:
        return and_(
            full.media_type.in_(LIBRARY_MEDIA_TYPES),
            exists().where(TranscriptBlock.media_details_id == full.id),
        )
    return and_(
        full.media_type.in_(STREAM_SUPERSEDING_TYPES),
        full.status == TaskStatus.COMPLETE,
    )


def _not_superseded_condition(user_id: int):
    """Hide a transcript-only or stream-only row the user has superseded (see _supersedes).

    Decided per viewer, since the fuller media may be shared with one user and not another.
    """
    full = aliased(MediaDetails)
    superseded = exists().where(
        and_(
            full.url == MediaDetails.url,
            _accessible_to(user_id, full),
            or_(
                *(
                    and_(MediaDetails.media_type == lesser, _supersedes(full, lesser))
                    for lesser in NO_FILE_MEDIA_TYPES
                )
            ),
        )
    )
    return or_(MediaDetails.media_type.not_in(NO_FILE_MEDIA_TYPES), ~superseded)


def _build_media_conditions(
    *,
    user_id: int | None = None,
    status: str | None = None,
    search: str | None = None,
    tag_ids: list[int] | None = None,
    min_rating: int | None = None,
    rating_user_id: int | None = None,
    channel: str | None = None,
    untagged: bool = False,
    date_field: str | None = None,
    date_year: int | None = None,
    date_month: int | None = None,
    date_day: int | None = None,
    tz: str = 'UTC',
    never_played: bool = False,
    include_owned: bool = False,
    channels: list[str] | None = None,
    released_from: datetime | None = None,
    released_to: datetime | None = None,
    title_contains: str | None = None,
    media_types: Sequence[MediaType] | None = None,
    has_transcript: bool = False,
    media_ids: Sequence[int] | None = None,
) -> list:
    """Build WHERE conditions shared by get_all_media_details and get_media_stats.

    Only adds a status condition when status is truthy. The channel / untagged /
    date_field+date_year(+date_month) params support drilling into a group folder
    (see get_media_groups) by reusing this single list query path.

    include_owned widens the access branch to "shared with me OR mine", stating the
    Owner -> Shared -> Admin tier directly instead of inferring it from status. The
    transcript search needs it: it spans every status, so it never reaches the
    owner_id branch below, and a soft delete removes every MediaAccess row for the
    media including the owner's.

    channels / released_from / released_to narrow by any of several channels and by an
    upload-date range (released_to exclusive), for MCP transcript search. An empty
    channels list matches nothing rather than everything: a caller whose channel names
    all failed to resolve must not silently get the whole library back.

    title_contains is `search` restricted to the title: the same `&&` / `||` syntax, but
    never matching the channel name.

    media_types limits the result to those types; the library passes LIBRARY_MEDIA_TYPES,
    while the transcript search passes none so transcript-only rows stay searchable.
    has_transcript keeps only rows with transcript blocks (the Transcripts view).

    media_ids keeps only those rows, for MCP's search inside a shortlist. Like channels,
    an empty list matches nothing. Ids the user cannot see still fail the access branch,
    so passing one never reveals anything.

    date_field='watched' (with date_year, date_month, date_day, in `tz`) keeps what
    rating_user_id played in that local year/month/day. never_played keeps what they have
    neither a play nor a resume position for. Both follow the viewer even in the admin
    all-users view, as tags and ratings do.

    A user-scoped query always drops transcript-only and stream-only rows the user has
    superseded with fuller media (_not_superseded_condition). The admin all-users view
    (user_id None) shows every row, duplicates included.
    """
    conditions = []

    if status:
        conditions.append(MediaDetails.status == status)

    conditions.extend(_type_and_transcript_conditions(media_types, has_transcript))

    if user_id is not None:
        conditions.append(_build_access_condition(user_id, status, include_owned))
        conditions.append(_not_superseded_condition(user_id))

    if search:
        search_condition = build_search_condition(search)
        if search_condition is not None:
            conditions.append(search_condition)

    if tag_ids and rating_user_id is not None:
        tagged_media_ids = (
            select(MediaTag.media_details_id)
            .where(and_(MediaTag.user_id == rating_user_id, MediaTag.tag_id.in_(tag_ids)))
            .distinct()
        )
        conditions.append(MediaDetails.id.in_(tagged_media_ids))

    if min_rating is not None and rating_user_id is not None:
        rated_media_ids = select(MediaRating.media_details_id).where(
            and_(
                MediaRating.user_id == rating_user_id,
                MediaRating.rating >= min_rating,
            )
        )
        conditions.append(MediaDetails.id.in_(rated_media_ids))

    # --- Group-folder drill-down filters ---

    if channel is not None:
        # Matches the coalesced key used in get_media_groups so the
        # "Unknown channel" bucket (NULL channel) drills in correctly.
        conditions.append(func.coalesce(MediaDetails.channel, UNKNOWN_CHANNEL) == channel)

    if untagged and rating_user_id is not None:
        conditions.append(
            ~MediaDetails.id.in_(
                select(MediaTag.media_details_id).where(MediaTag.user_id == rating_user_id)
            )
        )

    conditions.extend(
        _date_folder_conditions(date_field, date_year, date_month, date_day, tz, rating_user_id)
    )

    if never_played and rating_user_id is not None:
        conditions.extend(_never_played_conditions(rating_user_id))

    conditions.extend(_channel_and_release_conditions(channels, released_from, released_to))
    conditions.extend(_title_conditions(title_contains))
    if media_ids is not None:
        conditions.append(MediaDetails.id.in_(media_ids))
    return conditions


def _title_conditions(title_contains: str | None) -> list:
    if not title_contains:
        return []
    condition = build_search_condition(title_contains, columns=(MediaDetails.title,))
    return [] if condition is None else [condition]


def _type_and_transcript_conditions(
    media_types: Sequence[MediaType] | None, has_transcript: bool
) -> list:
    conditions = []
    if media_types is not None:
        conditions.append(MediaDetails.media_type.in_(media_types))
    if has_transcript:
        conditions.append(exists().where(TranscriptBlock.media_details_id == MediaDetails.id))
    return conditions


def _channel_and_release_conditions(
    channels: list[str] | None, released_from: datetime | None, released_to: datetime | None
) -> list:
    conditions = []
    if channels is not None:
        conditions.append(func.coalesce(MediaDetails.channel, UNKNOWN_CHANNEL).in_(channels))
    if released_from is not None:
        conditions.append(MediaDetails.release_timestamp >= released_from)
    if released_to is not None:
        conditions.append(MediaDetails.release_timestamp < released_to)
    return conditions


def build_media_scope_subquery(**filters) -> tuple[str, dict] | None:
    """Render the media-list filter as a SQL subquery plus its bound params.

    The transcript search is raw SQL — transcript_embeddings has no ORM model — so
    this is how it reuses the exact conditions the list uses instead of re-deriving
    them in a second dialect. Returns None when nothing is being filtered, which
    keeps the search's SQL byte-identical to its unscoped form.

    render_postcompile is required: without it the tag_ids IN (...) expanding
    bindparam renders as a [POSTCOMPILE_...] token no driver can bind. literal_binds
    would be an injection hole — the search string is user input.
    """
    conditions = _build_media_conditions(**filters)
    if not conditions:
        return None
    stmt = sa_select(MediaDetails.id).where(and_(*conditions))
    compiled = stmt.compile(
        dialect=postgresql.dialect(paramstyle='named'),
        compile_kwargs={'render_postcompile': True},
    )
    return str(compiled), dict(compiled.params)


async def count_scoped_media(**filters) -> int:
    """Count the media the same filters select. Drives the search's query-shape choice."""
    conditions = _build_media_conditions(**filters)
    stmt = sa_select(func.count()).select_from(MediaDetails)
    if conditions:
        stmt = stmt.where(and_(*conditions))
    async with db.get_async_session() as session:
        result = await session.execute(stmt)
        return result.scalar_one()


@dataclass(frozen=True)
class TranscribedChannel:
    channel: str
    video_count: int
    undated_count: int
    first_release: datetime | None
    last_release: datetime | None


def _transcribed_media_conditions(user_id: int, **filters) -> list:
    """Media the user can see that have at least one transcript block, narrowed by `filters`.

    include_owned for the same reason transcript search passes it: a soft delete
    drops the owner's MediaAccess row, but they keep the transcript. rating_user_id is
    what makes tag and rating filters apply at all, to the user's own tags and ratings.
    """
    return _build_media_conditions(
        user_id=user_id,
        rating_user_id=user_id,
        include_owned=True,
        has_transcript=True,
        **filters,
    )


async def get_transcribed_channels(user_id: int) -> list[TranscribedChannel]:
    """Per-channel counts and upload-date span of the user's transcribed media, largest first."""
    channel_key = func.coalesce(MediaDetails.channel, UNKNOWN_CHANNEL)
    stmt = (
        sa_select(
            channel_key,
            func.count(),
            func.count().filter(MediaDetails.release_timestamp.is_(None)),
            func.min(MediaDetails.release_timestamp),
            func.max(MediaDetails.release_timestamp),
        )
        .where(and_(*_transcribed_media_conditions(user_id)))
        .group_by(channel_key)
        .order_by(func.count().desc(), channel_key)
    )
    async with db.get_async_session() as session:
        result = await session.execute(stmt)
        return [TranscribedChannel(*row) for row in result.all()]


@dataclass(frozen=True)
class TranscribedMedia:
    media: MediaDetails
    block_count: int
    text_chars: int
    transcript_end: float | None


async def list_transcribed_media(
    user_id: int, *, newest_first: bool, offset: int, limit: int, **filters
) -> tuple[int, list[TranscribedMedia]]:
    """One page of the user's transcribed media by upload date, and how many there are.

    Undated media come last in either order. `filters` are `_build_media_conditions`'s.
    """
    conditions = _transcribed_media_conditions(user_id, **filters)
    if newest_first:
        order = (MediaDetails.release_timestamp.desc().nulls_last(), MediaDetails.id.desc())
    else:
        order = (MediaDetails.release_timestamp.asc().nulls_last(), MediaDetails.id.asc())
    count_stmt = sa_select(func.count()).select_from(MediaDetails).where(and_(*conditions))
    page_stmt = (
        select(MediaDetails).where(and_(*conditions)).order_by(*order).offset(offset).limit(limit)
    )
    async with db.get_async_session() as session:
        total = (await session.execute(count_stmt)).scalar_one()
        page = list((await session.execute(page_stmt)).scalars().all())
        sizes: dict[int, tuple] = {}
        if page:
            sizes_stmt = (
                sa_select(
                    TranscriptBlock.media_details_id,
                    func.count(),
                    func.coalesce(func.sum(func.length(TranscriptBlock.text)), 0),
                    func.max(TranscriptBlock.end_time),
                )
                .where(TranscriptBlock.media_details_id.in_([m.id for m in page]))
                .group_by(TranscriptBlock.media_details_id)
            )
            sizes = {row[0]: tuple(row[1:]) for row in await session.execute(sizes_stmt)}
    return total, [TranscribedMedia(m, *sizes.get(m.id, (0, 0, None))) for m in page]


def _unpack_joined_results(result, has_playback_join: bool) -> tuple[list, dict[int, dict]]:
    """Unpack query results, handling the different shapes from add_columns JOIN vs plain query.

    Returns (records, playback_from_join) where playback_from_join maps
    media_id -> {playback_position, last_accessed, play_count}.
    """
    if has_playback_join:
        rows = result.unique().all()
        records = [row[0] for row in rows]
        playback_from_join = {
            row[0].id: {
                'playback_position': row[1],
                'last_accessed': row[2],
                'play_count': row[3],
            }
            for row in rows
        }
    else:
        records = result.unique().scalars().all()
        playback_from_join = {}

    return records, playback_from_join


def upgrade_task_info(media: MediaDetails, record: TaskRecord | None) -> dict | None:
    """The download turning this no-file item into audio or video, when one is linked.

    An item changing type keeps its old type until the download lands, so the list shows
    its progress here rather than as the item's own status.
    """
    if (
        record is None
        or media.media_type not in NO_FILE_MEDIA_TYPES
        or record.media_type not in LIBRARY_MEDIA_TYPES
        # A download that landed changed the item's type; one skipped never changed it.
        or record.status in (TaskStatus.COMPLETE, TaskStatus.SKIPPED, TaskStatus.DELETED)
    ):
        return None
    return {
        'status': record.status.value,
        'progress': record.percent_complete,
        'media_type': record.media_type.value,
        'task_id': record.task_id,
        'record_id': record.id,
    }


def _serialize_media_record(
    record: MediaDetails,
    *,
    playback_data: dict,
    transcript_count: int | None = None,
    rating: int | None = None,
    tags: list[dict] | None = None,
) -> dict:
    """Serialize one MediaDetails record with merged playback state and task progress."""
    record_dict = record.model_dump(mode='json')

    # Merge per-user playback state from the JOIN
    record_dict['playback_position'] = playback_data.get('playback_position')
    record_dict['last_accessed'] = (
        playback_data['last_accessed'].isoformat() if playback_data.get('last_accessed') else None
    )
    record_dict['play_count'] = playback_data.get('play_count') or 0

    # Add joined task record data for real-time progress
    if record.transcript_task_record:
        record_dict['transcript_task_progress'] = record.transcript_task_record.percent_complete
        record_dict['transcript_task_status'] = record.transcript_task_record.status.value
    if record.download_task_record:
        record_dict['download_task_progress'] = record.download_task_record.percent_complete
        record_dict['download_task_status'] = record.download_task_record.status.value
    record_dict['upgrade_task'] = upgrade_task_info(record, record.download_task_record)
    record_dict['youtube_id'] = youtube_video_id(record.url)
    record_dict['needs_details'] = is_upload_url(record.url) and not record.channel

    if transcript_count is not None:
        record_dict['transcript_block_count'] = transcript_count

    # Add per-user rating and tags
    record_dict['rating'] = rating
    record_dict['tags'] = tags or []

    return record_dict


async def _fetch_ratings_and_tags(
    session, record_ids: list[int], rating_user_id: int | None
) -> tuple[dict[int, int], dict[int, list[dict]]]:
    """Batch-load one user's ratings and tags for a page of media.

    Returns ({media_id: rating}, {media_id: [{id, name}]}). Two queries total,
    regardless of page size.
    """
    ratings_map: dict[int, int] = {}
    tags_map: dict[int, list[dict]] = {}

    if rating_user_id is None or not record_ids:
        return ratings_map, tags_map

    rating_stmt = sa_select(MediaRating.media_details_id, MediaRating.rating).where(
        and_(
            MediaRating.user_id == rating_user_id,
            MediaRating.media_details_id.in_(record_ids),
        )
    )
    rating_result = await session.execute(rating_stmt)
    ratings_map = {row.media_details_id: row.rating for row in rating_result}

    tags_stmt = (
        sa_select(MediaTag.media_details_id, Tag.id, Tag.name)
        .join(Tag, MediaTag.tag_id == Tag.id)
        .where(
            and_(
                MediaTag.user_id == rating_user_id,
                MediaTag.media_details_id.in_(record_ids),
            )
        )
        .order_by(Tag.name)
    )
    tags_result = await session.execute(tags_stmt)
    for media_id, tag_id, tag_name in tags_result:
        tags_map.setdefault(media_id, []).append({'id': tag_id, 'name': tag_name})

    return ratings_map, tags_map


# --- Async functions for FastAPI ---


async def get_media_stats(
    search: str | None = None,
    status: str | None = None,
    user_id: int | None = None,
    media_types: Sequence[MediaType] | None = None,
    has_transcript: bool = False,
) -> dict:
    """Get media library statistics, optionally filtered by search and status.

    Args:
        search: Optional search string to filter by channel/title (ILIKE)
        status: Optional status filter (defaults to COMPLETE, except in has_transcript mode)
        user_id: Optional user ID to filter by media_access. None = no filter (admin view).
        media_types / has_transcript: as for _build_media_conditions. has_transcript is the
            Transcripts view, which spans every status like the transcript search does.

    Returns:
        dict with total_downloads, total_transcript_blocks, downloads_with_transcripts
    """
    async with db.get_async_session() as session:
        conditions = _build_media_conditions(
            user_id=user_id,
            status=None if has_transcript else status or TaskStatus.COMPLETE,
            search=search,
            media_types=media_types,
            has_transcript=has_transcript,
            include_owned=has_transcript,
        )
        where_clause = and_(*conditions)

        # Count matching downloads
        downloads_stmt = select(func.count()).select_from(MediaDetails).where(where_clause)
        downloads_result = await session.execute(downloads_stmt)
        total_downloads = downloads_result.scalar() or 0

        # Subquery for matching media IDs (used to scope transcript queries)
        matching_ids = select(MediaDetails.id).where(where_clause).subquery()

        # Count transcript blocks for matching media
        blocks_stmt = (
            select(func.count())
            .select_from(TranscriptBlock)
            .where(TranscriptBlock.media_details_id.in_(select(matching_ids.c.id)))
        )
        blocks_result = await session.execute(blocks_stmt)
        total_transcript_blocks = blocks_result.scalar() or 0

        # Count matching downloads with at least one transcript block
        with_transcripts_stmt = select(
            func.count(func.distinct(TranscriptBlock.media_details_id))
        ).where(TranscriptBlock.media_details_id.in_(select(matching_ids.c.id)))
        with_transcripts_result = await session.execute(with_transcripts_stmt)
        downloads_with_transcripts = with_transcripts_result.scalar() or 0

        return {
            'total_downloads': total_downloads,
            'total_transcript_blocks': total_transcript_blocks,
            'downloads_with_transcripts': downloads_with_transcripts,
        }


# --- Media grouping (folder view) ---


def _group_agg_columns(range_field) -> list:
    """Standard per-group aggregate columns. range_field drives min/max date."""
    return [
        func.count().label('count'),
        func.sum(MediaDetails.duration).label('total_duration'),
        func.sum(MediaDetails.file_size_bytes).label('total_size_bytes'),
        func.min(range_field).label('min_date'),
        func.max(range_field).label('max_date'),
        func.sum(case((MediaDetails.media_type == MediaType.VIDEO, 1), else_=0)).label(
            'video_count'
        ),
        func.sum(case((MediaDetails.media_type == MediaType.AUDIO, 1), else_=0)).label(
            'audio_count'
        ),
        func.sum(case((MediaDetails.media_type == MediaType.TRANSCRIPT, 1), else_=0)).label(
            'transcript_count'
        ),
        func.sum(case((MediaDetails.media_type == MediaType.STREAM, 1), else_=0)).label(
            'stream_count'
        ),
    ]


def _build_group(key: str, label: str, row, sample_ids: list[int]) -> dict:
    return {
        'key': key,
        'label': label,
        'count': int(row.count or 0),
        'total_duration': float(row.total_duration) if row.total_duration is not None else 0.0,
        'total_size_bytes': int(row.total_size_bytes) if row.total_size_bytes is not None else 0,
        'min_date': row.min_date.isoformat() if row.min_date else None,
        'max_date': row.max_date.isoformat() if row.max_date else None,
        'video_count': int(row.video_count or 0),
        'audio_count': int(row.audio_count or 0),
        'transcript_count': int(row.transcript_count or 0),
        'stream_count': int(row.stream_count or 0),
        'sample_media_ids': list(sample_ids),
    }


def _paginate(stmt, page: int, page_size: int | None):
    if page_size:
        stmt = stmt.offset((page - 1) * page_size).limit(page_size)
    return stmt


async def _count_distinct_groups(session, key_expr, conditions) -> int:
    sub = sa_select(key_expr.label('gkey')).where(and_(*conditions)).group_by(key_expr).subquery()
    return (await session.execute(sa_select(func.count()).select_from(sub))).scalar() or 0


async def _fetch_samples(
    session, key_expr, conditions, page_keys, *, joins=None, order_by=None
) -> dict:
    """Return {raw_group_key: [up to 4 sample media ids]} for the given keys.

    Defaults to the most-recent media per key, those with a thumbnail first so a folder
    mixing transcript-only items (which never have one) still gets a real collage.
    `order_by` lets a caller pick a different notion of "first four" — playlists pass
    PlaylistMedia.position so their collage shows the opening tracks rather than the
    newest ones.
    """
    if not page_keys:
        return {}
    if order_by is None:
        order_by = (
            MediaDetails.thumbnail_path.is_(None),
            MediaDetails.created_at.desc(),
            MediaDetails.id.desc(),
        )
    rn = func.row_number().over(partition_by=key_expr, order_by=order_by).label('rn')
    inner = sa_select(MediaDetails.id.label('mid'), key_expr.label('gkey'), rn).select_from(
        MediaDetails
    )
    for join in joins or []:
        inner = inner.join(*join)
    inner = inner.where(and_(*conditions, key_expr.in_(page_keys))).subquery()
    rows = (
        await session.execute(
            sa_select(inner.c.gkey, inner.c.mid)
            .where(inner.c.rn <= 4)
            .order_by(inner.c.gkey, inner.c.rn)
        )
    ).all()
    out: dict = {}
    for gkey, mid in rows:
        out.setdefault(gkey, []).append(mid)
    return out


async def _media_groups_by_channel(session, base_conditions, page, page_size) -> dict:
    key_expr = func.coalesce(MediaDetails.channel, UNKNOWN_CHANNEL)
    cols = [key_expr.label('gkey'), *_group_agg_columns(MediaDetails.release_timestamp)]
    total = await _count_distinct_groups(session, key_expr, base_conditions)
    stmt = _paginate(
        sa_select(*cols)
        .where(and_(*base_conditions))
        .group_by(key_expr)
        .order_by(func.count().desc(), key_expr.asc()),
        page,
        page_size,
    )
    rows = (await session.execute(stmt)).all()
    samples = await _fetch_samples(session, key_expr, base_conditions, [r.gkey for r in rows])
    groups = [_build_group(r.gkey, r.gkey, r, samples.get(r.gkey, [])) for r in rows]
    return {'page_count': page_count(total, page_size), 'groups': groups}


async def _media_groups_by_date(
    session, base_conditions, group_by, level, parent, page, page_size
) -> dict:
    field = _GROUP_DATE_FIELDS[group_by]
    level = level or 'year'
    conditions = [*list(base_conditions), field.isnot(None)]
    if level == 'month' and parent:
        conditions.append(func.extract('year', field) == int(parent))
    key_expr = func.date_trunc(level, field)
    cols = [key_expr.label('gkey'), *_group_agg_columns(field)]
    total = await _count_distinct_groups(session, key_expr, conditions)
    # Years newest-first; months chronological (Jan -> Dec) within the selected year.
    order = key_expr.asc() if level == 'month' else key_expr.desc()
    stmt = _paginate(
        sa_select(*cols).where(and_(*conditions)).group_by(key_expr).order_by(order),
        page,
        page_size,
    )
    rows = (await session.execute(stmt)).all()
    samples = await _fetch_samples(session, key_expr, conditions, [r.gkey for r in rows])
    groups = []
    for r in rows:
        bucket = r.gkey
        if level == 'year':
            key = label = str(bucket.year)
        else:
            key = f'{bucket.year}-{bucket.month:02d}'
            label = calendar.month_name[bucket.month]
        groups.append(_build_group(key, label, r, samples.get(bucket, [])))
    return {'page_count': page_count(total, page_size), 'groups': groups}


def _watched_parent_range(level: str, parent: str | None, tz: str):
    """Local range a month or day level drills into, as naive UTC, or None at year level."""
    if level == 'year':
        return None
    try:
        if level == 'month':
            return local_bounds_utc(tz, int(parent))
        year, month = (int(part) for part in parent.split('-'))
        return local_bounds_utc(tz, year, month)
    except (AttributeError, TypeError, ValueError) as e:
        expected = '<year>' if level == 'month' else '<year>-<month>'
        msg = f'level={level} requires parent={expected}'
        raise ValueError(msg) from e


async def _media_groups_by_watched(
    session, base_conditions, rating_user_id, tz, level, parent, page, page_size
) -> dict:
    """Folders by the local year / month / day the viewer played each item, newest first.

    Built from distinct (media, bucket) pairs, so an item played three times on one day
    counts once in that day's folder, and an item played on two days sits in both.
    """
    if rating_user_id is None:
        return {'page_count': 1, 'groups': []}
    level = level or 'year'
    if level not in WATCHED_LEVELS:
        msg = f'Invalid level for watched: {level}'
        raise ValueError(msg)

    play_conditions = [
        PlaySession.user_id == rating_user_id,
        PlaySession.media_details_id.is_not(None),
    ]
    parent_range = _watched_parent_range(level, parent, tz)
    if parent_range:
        start, end = parent_range
        play_conditions += [PlaySession.started_at >= start, PlaySession.started_at < end]
    bucket = func.date_trunc(level, local_ts(PlaySession.started_at, tz))
    pairs = (
        sa_select(PlaySession.media_details_id.label('mid'), bucket.label('bucket'))
        .where(and_(*play_conditions))
        .distinct()
        .subquery()
    )
    pair_join = (pairs, pairs.c.mid == MediaDetails.id)
    key_expr = pairs.c.bucket

    total_sub = (
        sa_select(key_expr)
        .select_from(MediaDetails)
        .join(*pair_join)
        .where(and_(*base_conditions))
        .group_by(key_expr)
        .subquery()
    )
    total = (await session.execute(sa_select(func.count()).select_from(total_sub))).scalar() or 0
    stmt = _paginate(
        sa_select(key_expr.label('gkey'), *_group_agg_columns(MediaDetails.release_timestamp))
        .select_from(MediaDetails)
        .join(*pair_join)
        .where(and_(*base_conditions))
        .group_by(key_expr)
        .order_by(key_expr.desc()),
        page,
        page_size,
    )
    rows = (await session.execute(stmt)).all()
    samples = await _fetch_samples(
        session, key_expr, base_conditions, [r.gkey for r in rows], joins=[pair_join]
    )
    groups = []
    for r in rows:
        b = r.gkey
        if level == 'year':
            key = label = str(b.year)
        elif level == 'month':
            key, label = f'{b.year}-{b.month:02d}', calendar.month_name[b.month]
        else:
            key = f'{b.year}-{b.month:02d}-{b.day:02d}'
            label = f'{calendar.day_name[b.weekday()]} {b.day}'
        groups.append(_build_group(key, label, r, samples.get(b, [])))
    return {'page_count': page_count(total, page_size), 'groups': groups}


async def _media_groups_by_tag(session, base_conditions, rating_user_id, page, page_size) -> dict:
    if rating_user_id is None:
        return {'page_count': 1, 'groups': []}

    tag_join = (
        MediaTag,
        and_(MediaTag.media_details_id == MediaDetails.id, MediaTag.user_id == rating_user_id),
    )
    tag_name_join = (Tag, Tag.id == MediaTag.tag_id)
    cols = [
        Tag.id.label('gkey'),
        Tag.name.label('tag_name'),
        *_group_agg_columns(MediaDetails.release_timestamp),
    ]
    total_sub = (
        sa_select(Tag.id)
        .select_from(MediaDetails)
        .join(*tag_join)
        .join(*tag_name_join)
        .where(and_(*base_conditions))
        .group_by(Tag.id)
        .subquery()
    )
    total = (await session.execute(sa_select(func.count()).select_from(total_sub))).scalar() or 0
    stmt = _paginate(
        sa_select(*cols)
        .select_from(MediaDetails)
        .join(*tag_join)
        .join(*tag_name_join)
        .where(and_(*base_conditions))
        .group_by(Tag.id, Tag.name)
        .order_by(func.count().desc(), Tag.name.asc()),
        page,
        page_size,
    )
    rows = (await session.execute(stmt)).all()
    samples = await _fetch_samples(
        session, Tag.id, base_conditions, [r.gkey for r in rows], joins=[tag_join, tag_name_join]
    )
    groups = [_build_group(str(r.gkey), r.tag_name, r, samples.get(r.gkey, [])) for r in rows]

    # Untagged bucket (media with no tags for this user) — only on the first page.
    if page == 1:
        untagged_conditions = [
            *list(base_conditions),
            ~MediaDetails.id.in_(
                sa_select(MediaTag.media_details_id).where(MediaTag.user_id == rating_user_id)
            ),
        ]
        u_row = (
            await session.execute(
                sa_select(*_group_agg_columns(MediaDetails.release_timestamp)).where(
                    and_(*untagged_conditions)
                )
            )
        ).one()
        if u_row.count:
            u_samples = (
                (
                    await session.execute(
                        sa_select(MediaDetails.id)
                        .where(and_(*untagged_conditions))
                        .order_by(MediaDetails.created_at.desc(), MediaDetails.id.desc())
                        .limit(4)
                    )
                )
                .scalars()
                .all()
            )
            groups.append(_build_group(UNTAGGED_KEY, UNTAGGED_LABEL, u_row, list(u_samples)))

    return {'page_count': page_count(total, page_size), 'groups': groups}


async def get_media_groups(
    *,
    group_by: str,
    level: str | None = None,
    parent: str | None = None,
    status: str | None = TaskStatus.COMPLETE.value,
    search: str | None = None,
    tag_ids: list[int] | None = None,
    min_rating: int | None = None,
    user_id: int | None = None,
    rating_user_id: int | None = None,
    page: int = 1,
    page_size: int | None = None,
    media_types: Sequence[MediaType] | None = None,
    has_transcript: bool = False,
    tz: str = 'UTC',
    never_played: bool = False,
) -> dict:
    """Aggregate media into folder groups with per-group stats.

    group_by: 'channel' | 'tag' | 'downloaded' | 'released' | 'watched'. Date dimensions
    use level ('year' | 'month'); 'month' requires parent=<year>. 'watched' goes one
    deeper, to 'day' with parent=<year>-<month>, in the viewer's `tz`. Filters (status, search,
    tag_ids, min_rating, user access) are applied via _build_media_conditions, so grouping
    respects the active library filters.

    media_types / has_transcript are as for _build_media_conditions, so the Transcripts
    view's folders count exactly what its list and the transcript search will show.

    Returns {'page_count': int, 'groups': [ {key, label, count, total_duration,
    total_size_bytes, min_date, max_date, video_count, audio_count, transcript_count,
    sample_media_ids} ]}.
    """
    base_conditions = _build_media_conditions(
        user_id=user_id,
        status=None if has_transcript else status,
        search=search,
        tag_ids=tag_ids,
        min_rating=min_rating,
        rating_user_id=rating_user_id,
        media_types=media_types,
        has_transcript=has_transcript,
        include_owned=has_transcript,
        never_played=never_played,
    )
    async with db.get_async_session() as session:
        if group_by == WATCHED_DATE_FIELD:
            return await _media_groups_by_watched(
                session, base_conditions, rating_user_id, tz, level, parent, page, page_size
            )
        if group_by == 'tag':
            return await _media_groups_by_tag(
                session, base_conditions, rating_user_id, page, page_size
            )
        if group_by in _GROUP_DATE_FIELDS:
            return await _media_groups_by_date(
                session, base_conditions, group_by, level, parent, page, page_size
            )
        if group_by == 'channel':
            return await _media_groups_by_channel(session, base_conditions, page, page_size)
        msg = f'Invalid group_by: {group_by}'
        raise ValueError(msg)


async def get_media_details_by_url_and_media_type(
    url: str, media_type_value: str, task_status_exclude: TaskStatus = TaskStatus.DELETED
) -> MediaDetails | None:
    async with db.get_async_session() as session:
        stmt = select(MediaDetails).where(
            and_(
                MediaDetails.url == url,
                MediaDetails.media_type == media_type_value,
                MediaDetails.status != task_status_exclude,
            )
        )
        result = await session.execute(stmt)
        return result.scalar_one_or_none()


async def get_deleted_media_by_url_type_owner(
    url: str, media_type_value: str, owner_id: int
) -> MediaDetails | None:
    """Get the owner's soft-deleted (DELETED) MediaDetails for a URL/media type.

    The default get_media_details_by_url_and_media_type excludes DELETED rows, so this
    is the lookup used to detect an owner re-requesting a video they deliberately deleted.
    """
    async with db.get_async_session() as session:
        stmt = select(MediaDetails).where(
            and_(
                MediaDetails.url == url,
                MediaDetails.media_type == media_type_value,
                MediaDetails.status == TaskStatus.DELETED,
                MediaDetails.owner_id == owner_id,
            )
        )
        result = await session.execute(stmt)
        return result.scalar_one_or_none()


def has_playable_file(media: MediaDetails) -> bool:
    """Whether the app holds a finished file of this item it can stream or cut.

    Only downloaded media does. A transcript-only item never does, even mid-chain while
    its `file_path` holds the audio staged for Whisper: that file is not the media and is
    deleted once the transcript lands.
    """
    return (
        media.status == TaskStatus.COMPLETE
        and bool(media.file_path)
        and media.media_type in LIBRARY_MEDIA_TYPES
    )


async def get_media_details_by_id(id: int) -> MediaDetails | None:
    async with db.get_async_session() as session:
        stmt = select(MediaDetails).where(MediaDetails.id == id)
        result = await session.execute(stmt)
        return result.scalar_one_or_none()


async def get_media_details_by_ids(ids: Sequence[int]) -> list[MediaDetails]:
    if not ids:
        return []
    async with db.get_async_session() as session:
        stmt = select(MediaDetails).where(MediaDetails.id.in_(ids))
        result = await session.execute(stmt)
        return list(result.scalars().all())


async def get_media_details_by_transcript_task_record_id(
    task_record_id: int,
) -> MediaDetails | None:
    async with db.get_async_session() as session:
        stmt = select(MediaDetails).where(MediaDetails.transcript_task_record_id == task_record_id)
        result = await session.execute(stmt)
        return result.scalar_one_or_none()


async def get_media_details_by_download_task_record_id(
    task_record_id: int,
) -> MediaDetails | None:
    async with db.get_async_session() as session:
        stmt = select(MediaDetails).where(MediaDetails.download_task_record_id == task_record_id)
        result = await session.execute(stmt)
        return result.scalar_one_or_none()


async def soft_delete_media_details_by_id(id: int) -> int:
    """
    Soft delete a MediaDetails record:
    - Deletes the media file from disk, and its thumbnail
    - Marks the record as DELETED (preserves record for skip logic)
    - Clears file_path and transcript fields

    Returns:
        Number of records modified (0 or 1)
    """
    async with db.get_async_session() as session:
        stmt = select(MediaDetails).where(MediaDetails.id == id)
        result = await session.execute(stmt)
        md = result.scalar_one_or_none()

        if not md:
            return 0

        delete_thumbnail(md.thumbnail_path)

        if md.file_path:
            delete_file(md.file_path, cleanup_sidecars=True)
            logger.info(f'Deleted file: {md.file_path}')

        md.status = TaskStatus.DELETED
        md.file_path = None
        md.file_size_bytes = None
        md.thumbnail_path = None
        md.transcript_task_record_id = None

        await session.commit()
        logger.info(f'Soft deleted MediaDetails with id: {id}')
        return 1


async def transfer_ownership(media_details_id: int, new_owner_id: int) -> bool:
    """Transfer ownership of a MediaDetails record to a new user.

    Updates only owner_id — status, file_path, transcripts all stay unchanged.
    Returns True if the record was found and updated, False otherwise.
    """
    async with db.get_async_session() as session:
        stmt = select(MediaDetails).where(MediaDetails.id == media_details_id)
        result = await session.execute(stmt)
        md = result.scalar_one_or_none()

        if not md:
            return False

        md.owner_id = new_owner_id
        await session.commit()
        return True


_PLAYBACK_SORT_FIELDS = {'last_accessed', 'playback_position'}


def _order_media(stmt, sort_by, sort_direction, ps_alias, plays_alias, rating_alias):
    """Apply the list's ORDER BY; per-user fields come from the joined aliases.

    Ties always break on id, in the same direction, so pages never overlap.
    """
    ascending = sort_direction == 'asc'
    tiebreak = MediaDetails.id.asc() if ascending else MediaDetails.id.desc()
    if sort_by == 'play_count' and plays_alias is not None:
        # Unplayed counts as 0, so ascending lists the never-played first.
        column = func.coalesce(plays_alias.c.play_count, 0)
        return stmt.order_by(asc(column) if ascending else desc(column), tiebreak)
    if sort_by == 'rating' and rating_alias is not None:
        column = rating_alias.c.rating
        ordered = asc(column) if ascending else desc(column)
        return stmt.order_by(ordered.nullslast(), tiebreak)
    if sort_by in _PLAYBACK_SORT_FIELDS and ps_alias is not None:
        column = ps_alias.c[sort_by]
    elif sort_by and hasattr(MediaDetails, sort_by):
        column = getattr(MediaDetails, sort_by)
    else:
        logger.debug(f'Using default sort (sort_by={sort_by})')
        return stmt.order_by(MediaDetails.id.desc())
    ordered = asc(column).nullsfirst() if ascending else desc(column).nullslast()
    return stmt.order_by(ordered, tiebreak)


async def get_all_media_details(
    search: str | None = None,
    status: str | None = None,
    page: int = 1,
    page_size: int = 25,
    sort_by: str | None = None,
    sort_direction: str = 'desc',
    user_id: int | None = None,
    playback_user_id: int | None = None,
    tag_ids: list[int] | None = None,
    min_rating: int | None = None,
    rating_user_id: int | None = None,
    channel: str | None = None,
    untagged: bool = False,
    date_field: str | None = None,
    date_year: int | None = None,
    date_month: int | None = None,
    date_day: int | None = None,
    tz: str = 'UTC',
    never_played: bool = False,
    media_types: Sequence[MediaType] | None = None,
    has_transcript: bool = False,
) -> dict:
    """Get all MediaDetails with optional filtering and pagination.

    Args:
        user_id: Optional user ID to filter by media_access. None = no filter (admin view).
        tag_ids: Optional list of tag IDs — filter to media with ANY of these tags.
        min_rating: Optional minimum star rating (1-5).
        rating_user_id: User whose tags/ratings to use for filtering and serialization.
        channel / untagged / date_field+date_year(+date_month, +date_day): group-folder
            drill-down filters (see get_media_groups); date_day and tz serve 'watched' only.
        never_played: only what playback_user_id has never played (see
            _never_played_conditions).
        sort_by='play_count' orders by how often playback_user_id has played each item.
        media_types / has_transcript: as for _build_media_conditions. has_transcript is the
            Transcripts view: every status, with the same widened access as the search.
    """
    logger.info(
        f'get_all_media_details called with sort_by={sort_by}, sort_direction={sort_direction}'
    )
    async with db.get_async_session() as session:
        # Build query with eager loading of task records
        conditions = _build_media_conditions(
            user_id=user_id,
            status=None if has_transcript else status,
            search=search,
            tag_ids=tag_ids,
            min_rating=min_rating,
            rating_user_id=rating_user_id,
            channel=channel,
            untagged=untagged,
            date_field=date_field,
            date_year=date_year,
            date_month=date_month,
            date_day=date_day,
            tz=tz,
            never_played=never_played,
            media_types=media_types,
            has_transcript=has_transcript,
            include_owned=has_transcript,
        )
        stmt = select(MediaDetails).options(
            joinedload(MediaDetails.transcript_task_record),
            joinedload(MediaDetails.download_task_record),
        )
        if conditions:
            stmt = stmt.where(and_(*conditions))

        # Count total records (need separate query without joinedload)
        count_stmt = select(func.count()).select_from(
            select(MediaDetails.id).where(and_(*conditions) if conditions else True).subquery()
        )
        count_result = await session.execute(count_stmt)
        count_records = count_result.scalar()

        # LEFT JOIN PlaybackState when we need playback data for this user
        ps_alias = None
        plays_alias = None
        if playback_user_id is not None:
            ps_alias = (
                select(PlaybackState).where(PlaybackState.user_id == playback_user_id).subquery()
            )
            plays_alias = play_counts_subquery(playback_user_id)
            stmt = stmt.outerjoin(ps_alias, MediaDetails.id == ps_alias.c.media_details_id)
            stmt = stmt.outerjoin(plays_alias, MediaDetails.id == plays_alias.c.media_details_id)
            stmt = stmt.add_columns(
                ps_alias.c.playback_position,
                ps_alias.c.last_accessed,
                func.coalesce(plays_alias.c.play_count, 0),
            )

        # LEFT JOIN MediaRating for rating sort
        rating_alias = None
        if sort_by == 'rating' and rating_user_id is not None:
            rating_alias = (
                select(MediaRating).where(MediaRating.user_id == rating_user_id).subquery()
            )
            stmt = stmt.outerjoin(rating_alias, MediaDetails.id == rating_alias.c.media_details_id)

        stmt = _order_media(stmt, sort_by, sort_direction, ps_alias, plays_alias, rating_alias)

        # Apply pagination
        if page_size is not None:
            stmt = stmt.offset((page - 1) * page_size).limit(page_size)

        result = await session.execute(stmt)
        records, playback_from_join = _unpack_joined_results(result, ps_alias is not None)

        record_ids = [r.id for r in records]

        transcript_counts = {}
        if records:
            count_stmt = (
                sa_select(
                    TranscriptBlock.media_details_id,
                    func.count(TranscriptBlock.id).label('count'),
                )
                .where(TranscriptBlock.media_details_id.in_(record_ids))
                .group_by(TranscriptBlock.media_details_id)
            )
            count_result = await session.execute(count_stmt)
            transcript_counts = {row.media_details_id: row.count for row in count_result}

        ratings_map, tags_map = await _fetch_ratings_and_tags(session, record_ids, rating_user_id)

        serialized_records = [
            _serialize_media_record(
                record,
                playback_data=playback_from_join.get(record.id, {}),
                transcript_count=transcript_counts.get(record.id, 0),
                rating=ratings_map.get(record.id),
                tags=tags_map.get(record.id, []),
            )
            for record in records
        ]

        return {
            'count_records': count_records,
            'page_count': page_count(count_records, page_size),
            'records': serialized_records,
        }


async def hard_delete_media_details_by_id(id: int) -> int:
    """Hard delete a MediaDetails record (true row deletion).

    Only works on records with status=DELETED (safety check).
    Cascade will automatically delete transcript blocks and embeddings.

    Returns:
        Number of records deleted (0 or 1)
    """
    async with db.get_async_session() as session:
        stmt = select(MediaDetails).where(
            and_(MediaDetails.id == id, MediaDetails.status == TaskStatus.DELETED)
        )
        result = await session.execute(stmt)
        md = result.scalar_one_or_none()

        if not md:
            return 0

        delete_thumbnail(md.thumbnail_path)
        await session.delete(md)
        await session.commit()
        logger.info(f'Hard deleted MediaDetails with id: {id}')
        return 1


async def update_one(id: int, updated_params: dict) -> MediaDetails | None:
    """Update a MediaDetails record by ID and return the updated record."""
    async with db.get_async_session() as session:
        stmt = select(MediaDetails).where(MediaDetails.id == id)
        result = await session.execute(stmt)
        md = result.scalar_one_or_none()

        if not md:
            return None

        for key, value in updated_params.items():
            if hasattr(md, key):
                setattr(md, key, value)

        await session.commit()
        await session.refresh(md)
        return md


def _upsert_lookup_stmt(url: str, media_type):
    """The (url, media_type) unique key behind uq_media_details_url_type.

    Shared by the async and sync upserts so the key definition cannot drift; both
    re-run it after an IntegrityError to find the row that won the insert race.
    """
    return select(MediaDetails).where(
        and_(MediaDetails.url == url, MediaDetails.media_type == media_type)
    )


async def upsert_media_details(media_details: MediaDetails) -> MediaDetails:
    """Insert if not exists, otherwise update existing. Uses url + media_type as unique key.

    Safe under concurrent inserts: if a parallel chain wins the insert race on
    uq_media_details_url_type, falls back to updating the winner's row instead of
    raising IntegrityError.
    """
    stmt = _upsert_lookup_stmt(media_details.url, media_details.media_type)
    async with db.get_async_session() as session:
        result = await session.execute(stmt)
        existing = result.scalar_one_or_none()

        if existing is None:
            session.add(media_details)
            try:
                await session.flush()
            except IntegrityError:
                # Concurrent insert won the race (our flush blocked on the unique
                # index until it committed) — update the winner's row instead.
                await session.rollback()
                result = await session.execute(stmt)
                existing = result.scalar_one_or_none()
                if existing is None:
                    raise
            else:
                await session.commit()
                await session.refresh(media_details)
                return media_details

        _copy_upsert_fields(media_details, existing)
        await session.commit()
        await session.refresh(existing)
        return existing


# --- Sync functions (job bodies run in lane threads / the ML child) ---


def sync_get_media_details_by_url_and_media_type(
    url: str, media_type_value: str
) -> MediaDetails | None:
    """Sync version: Get MediaDetails by URL and media type."""
    with db.sync_session() as session:
        stmt = select(MediaDetails).where(
            and_(MediaDetails.url == url, MediaDetails.media_type == media_type_value)
        )
        result = session.execute(stmt)
        return result.scalar_one_or_none()


# Statuses a cancel may overwrite. COMPLETE/SKIPPED/DELETED/NOT_READY must survive —
# notably so cancelling a transcript task cannot disown a finished download.
_CANCELLABLE_MEDIA_STATUSES = (
    TaskStatus.NONE,
    TaskStatus.QUEUED,
    TaskStatus.IN_PROGRESS,
    TaskStatus.POSTPROCESSING,
    TaskStatus.RETRY,
)


def _cancel_media_stmt(url: str, media_type_value: str | None):
    return (
        sa_update(MediaDetails)
        .where(
            and_(
                MediaDetails.url == url,
                MediaDetails.media_type == media_type_value,
                MediaDetails.status.in_(_CANCELLABLE_MEDIA_STATUSES),
            )
        )
        .values(status=TaskStatus.CANCELLED)
    )


async def mark_download_cancelled(url: str, media_type_value: str | None) -> int:
    """Give a cancelled download's media row a terminal status.

    Cancel is the one lifecycle path that never wrote one: before_start/on_success/
    on_failure all set MediaDetails.status, so a cancelled row keeps whatever populate
    left (NONE) or IN_PROGRESS. NONE is not in _FILTER_SKIP_STATUSES, so every later
    subscription tick re-includes the URL and spawns a populate job that can never
    produce a download — the CANCELLED TaskRecord blocks task creation — forever.

    Returns:
        Number of rows marked (0 if the row is already in a terminal state)
    """
    async with db.get_async_session() as session:
        result = await session.execute(_cancel_media_stmt(url, media_type_value))
        return result.rowcount


def sync_mark_download_cancelled(url: str, media_type_value: str | None) -> int:
    """Sync version of mark_download_cancelled (runs from lane-thread hooks)."""
    with db.sync_session() as session:
        return session.execute(_cancel_media_stmt(url, media_type_value)).rowcount


def sync_get_in_flight_transcript_only_urls() -> list[str]:
    """URLs whose staged transcript files may still be needed: transcript-only items in
    flight, and stream-only items being indexed in place, which stay COMPLETE meanwhile."""
    stmt = sa_select(MediaDetails.url).where(
        or_(
            and_(
                MediaDetails.media_type == MediaType.TRANSCRIPT,
                MediaDetails.status.in_(_CANCELLABLE_MEDIA_STATUSES),
            ),
            _changing_to_condition(MediaType.TRANSCRIPT, IN_PLACE_RUNNING_STATUSES),
        )
    )
    with db.sync_session() as session:
        return list(session.execute(stmt).scalars())


def sync_get_thumbnail_paths_under(directory: str) -> set[str]:
    """Every thumbnail_path stored under `directory`, for the orphan sweep."""
    stmt = sa_select(MediaDetails.thumbnail_path).where(
        MediaDetails.thumbnail_path.startswith(directory.rstrip('/') + '/', autoescape=True)
    )
    with db.sync_session() as session:
        return set(session.execute(stmt).scalars())


def _finish_transcript_only_stmts(
    url: str, status: TaskStatus, thumbnail_path: str | None = None
) -> tuple:
    """Record how a transcript-only item's transcript ended, its staged files already gone.

    file_path always clears, since whatever it pointed at was staged and has been deleted.
    `thumbnail_path` is the kept thumbnail of a COMPLETE one; it only ever sets the column,
    so a late hook without one can't clear a thumbnail an earlier run kept.
    The status moves only off an in-flight one, the same guard a cancel uses, so a late
    hook can't knock a COMPLETE row back.
    """
    row = and_(MediaDetails.url == url, MediaDetails.media_type == MediaType.TRANSCRIPT)
    values: dict = {'status': status}
    if status == TaskStatus.COMPLETE:
        values['downloaded_at'] = utc_now()
    cleared: dict = {'file_path': None, 'file_size_bytes': None}
    if thumbnail_path:
        cleared['thumbnail_path'] = thumbnail_path
    return (
        sa_update(MediaDetails).where(row).values(**cleared),
        sa_update(MediaDetails)
        .where(and_(row, MediaDetails.status.in_(_CANCELLABLE_MEDIA_STATUSES)))
        .values(**values),
    )


async def finish_transcript_only(url: str, status: TaskStatus) -> None:
    """See _finish_transcript_only_stmts. For the cancel endpoints."""
    async with db.get_async_session() as session:
        for stmt in _finish_transcript_only_stmts(url, status):
            await session.execute(stmt)
        await session.commit()


def sync_finish_transcript_only(
    url: str, status: TaskStatus, thumbnail_path: str | None = None
) -> None:
    """See _finish_transcript_only_stmts. For TranscriptHooks."""
    with db.sync_session() as session:
        for stmt in _finish_transcript_only_stmts(url, status, thumbnail_path):
            session.execute(stmt)


def sync_finish_stream_only(
    media_details_id: int,
    *,
    placeholder_task_id: str | None,
    record: TaskRecord,
    thumbnail_path: str | None,
) -> int | None:
    """End a stream-only item, its task record and media row COMPLETE in one transaction.

    With a placeholder, the RESOLVING row becomes the record, but only while it is still
    RESOLVING, so a cancel that landed during resolution wins: None comes back and nothing
    is written. Without one (a subscription job) `record`, already COMPLETE, is inserted.
    One transaction, so a crash leaves the placeholder RESOLVING for startup recovery to
    re-run populate, never a COMPLETE record over an unfinished row.

    Returns:
        The task record's id, or None when the placeholder was no longer RESOLVING.
    """
    with db.sync_session() as session:
        if placeholder_task_id:
            record_id = session.execute(
                sa_update(TaskRecord)
                .where(
                    and_(
                        TaskRecord.task_id == placeholder_task_id,
                        TaskRecord.status == TaskStatus.RESOLVING,
                    )
                )
                .values(
                    status=TaskStatus.COMPLETE,
                    status_message=record.status_message,
                    percent_complete=100,
                    title=record.title,
                    channel=record.channel,
                    release_timestamp=record.release_timestamp,
                    pending_payload=None,
                    updated_at=utc_now(),
                )
                .returning(TaskRecord.id)
            ).scalar_one_or_none()
            if record_id is None:
                return None
        else:
            session.add(record)
            session.flush()
            record_id = record.id

        values: dict = {
            'status': TaskStatus.COMPLETE,
            'downloaded_at': func.coalesce(MediaDetails.downloaded_at, utc_now()),
            'download_task_record_id': record_id,
        }
        if thumbnail_path:
            values['thumbnail_path'] = thumbnail_path
        session.execute(
            sa_update(MediaDetails).where(MediaDetails.id == media_details_id).values(**values)
        )
        return record_id


def _superseded_urls_stmt(urls: list[str], user_id: int | None, media_type: MediaType):
    conditions = [MediaDetails.url.in_(urls), _supersedes(MediaDetails, media_type)]
    if user_id is not None:
        conditions.append(_accessible_to(user_id, MediaDetails))
    return sa_select(MediaDetails.url).where(and_(*conditions)).distinct()


async def is_superseded_for(url: str, user_id: int, media_type: MediaType | None) -> bool:
    """Whether a `media_type` row of `url` would be hidden from the user on arrival.

    The router's single-URL form of _not_superseded_condition. Only no-file types are ever
    superseded.
    """
    if media_type not in NO_FILE_MEDIA_TYPES:
        return False
    async with db.get_async_session() as session:
        result = await session.execute(_superseded_urls_stmt([url], user_id, media_type))
        return result.first() is not None


def sync_get_superseded_urls(
    urls: list[str], user_id: int | None, media_type: MediaType | None
) -> set[str]:
    """Which of `urls` a `media_type` row would be hidden for, per _not_superseded_condition.

    The subscription filter's batched form: a no-file job for one of these is dropped.
    user_id None (an unowned subscription) counts every fuller row as visible.
    """
    if media_type not in NO_FILE_MEDIA_TYPES:
        return set()
    found: set[str] = set()
    unique_urls = list(dict.fromkeys(urls))

    with db.sync_session() as session:
        for start in range(0, len(unique_urls), _URL_BATCH_SIZE):
            chunk = unique_urls[start : start + _URL_BATCH_SIZE]
            found.update(
                session.execute(_superseded_urls_stmt(chunk, user_id, media_type)).scalars()
            )

    return found


def sync_get_media_details_by_urls(
    urls: list[str], media_type_value: str | None
) -> dict[str, MediaDetails]:
    """Sync version: map url -> MediaDetails for one media type.

    Chunked so a whole-channel enumeration (thousands of URLs) stays under Postgres'
    bind-parameter ceiling. Backed by uq_media_details_url_type.

    Args:
        urls: Video URLs, already normalized to the form MediaDetails is keyed on
        media_type_value: The media type value ('AUDIO'/'VIDEO') or None

    Returns:
        Dict of url -> MediaDetails for the URLs that exist
    """
    found: dict[str, MediaDetails] = {}
    unique_urls = list(dict.fromkeys(urls))

    with db.sync_session() as session:
        for start in range(0, len(unique_urls), _URL_BATCH_SIZE):
            chunk = unique_urls[start : start + _URL_BATCH_SIZE]
            stmt = select(MediaDetails).where(
                and_(MediaDetails.url.in_(chunk), MediaDetails.media_type == media_type_value)
            )
            for md in session.execute(stmt).scalars():
                found[md.url] = md

    return found


def sync_upsert_deferred_media(
    media_details: MediaDetails, next_check_at: datetime
) -> MediaDetails:
    """Sync version: upsert a NOT_READY row for a video that can't be downloaded yet.

    status and next_check_at are written explicitly because neither travels through the
    shared upsert: next_check_at is absent from _UPSERT_FIELDS (the download path must
    never disturb the re-check clock).

    Args:
        media_details: The row to upsert; status is forced to NOT_READY
        next_check_at: Earliest time a subscription tick should re-evaluate this URL

    Returns:
        The persisted MediaDetails
    """
    media_details.status = TaskStatus.NOT_READY
    persisted = sync_upsert_media_details(media_details)
    sync_update_one(persisted.id, {'next_check_at': next_check_at})
    persisted.next_check_at = next_check_at
    return persisted


def sync_clear_deferral(url: str, media_type_value: str | None) -> int:
    """Sync version: drop the deferral once a NOT_READY video resolves.

    Resets status to NONE and next_check_at to NULL so the normal persist path can take
    over. Needed because _copy_upsert_fields deliberately refuses to write status when
    it is NONE, so a plain upsert cannot clear NOT_READY on its own.

    Returns:
        Number of rows cleared (0 or 1)
    """
    with db.sync_session() as session:
        stmt = select(MediaDetails).where(
            and_(
                MediaDetails.url == url,
                MediaDetails.media_type == media_type_value,
                MediaDetails.status == TaskStatus.NOT_READY,
            )
        )
        row = session.execute(stmt).scalar_one_or_none()
        if row is None:
            return 0
        row.status = TaskStatus.NONE
        row.next_check_at = None
        return 1


def sync_get_media_details_by_id(id: int) -> MediaDetails | None:
    """Sync version: Get MediaDetails by ID."""
    with db.sync_session() as session:
        stmt = select(MediaDetails).where(MediaDetails.id == id)
        result = session.execute(stmt)
        return result.scalar_one_or_none()


def sync_update_one(id: int, updated_params: dict) -> int:
    """Sync version: Update a MediaDetails record by ID."""
    with db.sync_session() as session:
        stmt = select(MediaDetails).where(MediaDetails.id == id)
        result = session.execute(stmt)
        md = result.scalar_one_or_none()

        if not md:
            return 0

        for key, value in updated_params.items():
            if hasattr(md, key):
                setattr(md, key, value)

        return 1


def sync_upsert_media_details(media_details: MediaDetails) -> MediaDetails:
    """Sync version: Insert if not exists, otherwise update existing.

    Safe under concurrent inserts: if a parallel chain wins the insert race on
    uq_media_details_url_type, falls back to updating the winner's row instead of
    raising IntegrityError.
    """
    stmt = _upsert_lookup_stmt(media_details.url, media_details.media_type)
    with db.sync_session() as session:
        result = session.execute(stmt)
        existing = result.scalar_one_or_none()

        if existing is None:
            session.add(media_details)
            try:
                session.flush()
            except IntegrityError:
                # Concurrent insert won the race (our flush blocked on the unique
                # index until it committed) — update the winner's row instead.
                session.rollback()
                result = session.execute(stmt)
                existing = result.scalar_one_or_none()
                if existing is None:
                    raise
            else:
                session.refresh(media_details)
                return media_details

        _copy_upsert_fields(media_details, existing)
        session.flush()
        session.refresh(existing)
        return existing


def sync_delete_by_url_and_media_type(media_details: MediaDetails) -> int:
    """Sync version: Delete MediaDetails by URL and media type."""
    with db.sync_session() as session:
        stmt = delete(MediaDetails).where(
            and_(
                MediaDetails.url == media_details.url,
                MediaDetails.media_type == media_details.media_type,
            )
        )
        result = session.execute(stmt)
        return result.rowcount


def sync_update_by_id(media_id: int, **updates) -> MediaDetails | None:
    """Update a MediaDetails record by ID and return the updated record.

    Consolidates the common pattern of: fetch by ID, apply updates, save.

    Args:
        media_id: The primary key ID of the MediaDetails
        **updates: Keyword arguments for fields to update

    Returns:
        The updated MediaDetails or None if not found
    """
    with db.sync_session() as session:
        stmt = select(MediaDetails).where(MediaDetails.id == media_id)
        result = session.execute(stmt)
        md = result.scalar_one_or_none()

        if not md:
            return None

        for key, value in updates.items():
            if hasattr(md, key):
                setattr(md, key, value)

        session.flush()
        session.refresh(md)
        return md


# --- In-place type changes ---
#
# An owner's request for a fuller type turns their own no-file row into it instead of making
# a second row (models.is_in_place), and a downgrade turns a row back. Either way the row keeps
# its id, so everything hung off it (tags, ratings, play history, shares) stays with the item.

# Statuses in which a chain may still write to the row it is linked to.
IN_PLACE_RUNNING_STATUSES = (
    TaskStatus.RESOLVING,
    TaskStatus.QUEUED,
    TaskStatus.IN_PROGRESS,
    TaskStatus.RETRY,
    TaskStatus.POSTPROCESSING,
)


# A row its owner filtered out or deleted: nobody wants what it stands for.
_UNWANTED_STATUSES = (TaskStatus.SKIPPED, TaskStatus.DELETED)


class InPlaceOutcome(str, Enum):
    FLIPPED = 'FLIPPED'
    # Someone else's row of the target type got there first; the item's users were given it.
    GRANTED = 'GRANTED'
    # The row was deleted or changed while the chain ran.
    GONE = 'GONE'


def _linked_record_in(record_id_column, target: MediaType, statuses):
    return exists().where(
        and_(
            TaskRecord.id == record_id_column,
            TaskRecord.media_type == target,
            TaskRecord.status.in_(statuses),
        )
    )


def _changing_to_condition(target: MediaType, statuses):
    """A no-file row an in-place chain is turning into `target`.

    A promote's download record is COMPLETE once it has staged the captions or audio, and
    the row stays a stream until its transcript lands, so for TRANSCRIPT the transcript
    record counts too.
    """
    linked = [_linked_record_in(MediaDetails.download_task_record_id, target, statuses)]
    if target == MediaType.TRANSCRIPT:
        linked.append(_linked_record_in(MediaDetails.transcript_task_record_id, target, statuses))
    return and_(MediaDetails.media_type.in_(IN_PLACE_SOURCES[target]), or_(*linked))


def _busy_condition():
    """The row's linked download or transcript is still running, so a second chain on it
    would race the first one's flip."""
    return or_(
        *(
            exists().where(
                and_(
                    TaskRecord.id == column,
                    TaskRecord.status.in_(IN_PLACE_RUNNING_STATUSES),
                )
            )
            for column in (
                MediaDetails.download_task_record_id,
                MediaDetails.transcript_task_record_id,
            )
        )
    )


def _candidates_stmt(urls: list[str], user_id: int, target: MediaType):
    return select(MediaDetails).where(
        and_(
            MediaDetails.url.in_(urls),
            MediaDetails.owner_id == user_id,
            MediaDetails.status == TaskStatus.COMPLETE,
            MediaDetails.media_type.in_(IN_PLACE_SOURCES[target]),
        )
    )


def _pick_candidates(rows, target: MediaType) -> dict[str, MediaDetails]:
    """One row per URL, in IN_PLACE_SOURCES' order of preference."""
    order = IN_PLACE_SOURCES[target]
    picked: dict[str, MediaDetails] = {}
    for row in rows:
        current = picked.get(row.url)
        if current is None or order.index(row.media_type) < order.index(current.media_type):
            picked[row.url] = row
    return picked


async def get_owned_in_place_candidate(
    url: str, user_id: int | None, target: MediaType | None
) -> MediaDetails | None:
    """The user's own COMPLETE no-file row of `url` that a request for `target` changes."""
    if user_id is None or target not in IN_PLACE_SOURCES:
        return None
    async with db.get_async_session() as session:
        rows = (await session.execute(_candidates_stmt([url], user_id, target))).scalars().all()
    return _pick_candidates(rows, target).get(url)


def sync_get_owned_in_place_candidates(
    urls: list[str], user_id: int | None, target: MediaType | None
) -> dict[str, MediaDetails]:
    """Batched get_owned_in_place_candidate: url -> the row a `target` job changes."""
    if user_id is None or target not in IN_PLACE_SOURCES:
        return {}
    unique_urls = list(dict.fromkeys(urls))
    rows: list[MediaDetails] = []
    with db.sync_session() as session:
        for start in range(0, len(unique_urls), _URL_BATCH_SIZE):
            chunk = unique_urls[start : start + _URL_BATCH_SIZE]
            rows.extend(session.execute(_candidates_stmt(chunk, user_id, target)).scalars())
    return _pick_candidates(rows, target)


async def is_busy(media_details_id: int) -> bool:
    async with db.get_async_session() as session:
        stmt = sa_select(MediaDetails.id).where(
            and_(MediaDetails.id == media_details_id, _busy_condition())
        )
        return (await session.execute(stmt)).first() is not None


def sync_is_busy(media_details_id: int) -> bool:
    with db.sync_session() as session:
        stmt = sa_select(MediaDetails.id).where(
            and_(MediaDetails.id == media_details_id, _busy_condition())
        )
        return session.execute(stmt).first() is not None


async def get_row_changing_to(url: str, target: MediaType | None) -> MediaDetails | None:
    """The row an in-place chain is turning into `target` for this URL, if one is running."""
    if target not in IN_PLACE_SOURCES:
        return None
    stmt = select(MediaDetails).where(
        and_(
            MediaDetails.url == url,
            _changing_to_condition(target, IN_PLACE_RUNNING_STATUSES),
        )
    )
    async with db.get_async_session() as session:
        return (await session.execute(stmt)).scalars().first()


def sync_get_rows_changing_to(urls: list[str], target: MediaType | None) -> dict[str, MediaDetails]:
    """Batched get_row_changing_to: url -> the row being changed into `target`."""
    if target not in IN_PLACE_SOURCES:
        return {}
    found: dict[str, MediaDetails] = {}
    unique_urls = list(dict.fromkeys(urls))
    with db.sync_session() as session:
        for start in range(0, len(unique_urls), _URL_BATCH_SIZE):
            chunk = unique_urls[start : start + _URL_BATCH_SIZE]
            stmt = select(MediaDetails).where(
                and_(
                    MediaDetails.url.in_(chunk),
                    _changing_to_condition(target, IN_PLACE_RUNNING_STATUSES),
                )
            )
            for row in session.execute(stmt).scalars():
                found.setdefault(row.url, row)
    return found


def sync_get_dismissed_urls(
    urls: list[str], user_id: int | None, target: MediaType | None
) -> set[str]:
    """Which of `urls` have a row the user can see whose owner dropped `target` from it.

    Any type and status: a downgraded item has changed type, so the row that remembers the
    drop is no longer of the type a subscription asks for. user_id None (an unowned
    subscription) counts every row.
    """
    if target is None:
        return set()
    found: set[str] = set()
    unique_urls = list(dict.fromkeys(urls))
    with db.sync_session() as session:
        for start in range(0, len(unique_urls), _URL_BATCH_SIZE):
            chunk = unique_urls[start : start + _URL_BATCH_SIZE]
            conditions = [
                MediaDetails.url.in_(chunk),
                MediaDetails.dismissed_media_types.contains([MediaType(target).value]),
            ]
            if user_id is not None:
                conditions.append(_accessible_to(user_id, MediaDetails))
            stmt = sa_select(MediaDetails.url).where(and_(*conditions)).distinct()
            found.update(session.execute(stmt).scalars())
    return found


def _has_running_chain(session, media: MediaDetails) -> bool:
    record_ids = [
        rid for rid in (media.download_task_record_id, media.transcript_task_record_id) if rid
    ]
    if not record_ids:
        return False
    stmt = sa_select(TaskRecord.id).where(
        and_(TaskRecord.id.in_(record_ids), TaskRecord.status.in_(IN_PLACE_RUNNING_STATUSES))
    )
    return session.execute(stmt).first() is not None


def _copy_access_rows(session, src_id: int, dst_id: int, owner_id: int | None) -> None:
    """Give everyone who can see `src_id` (and `owner_id`, directly) the same on `dst_id`."""
    rows = session.execute(
        sa_select(MediaAccess.user_id, MediaAccess.source_type, MediaAccess.source_id).where(
            MediaAccess.media_details_id == src_id
        )
    ).all()
    now = utc_now()
    values = [
        {
            'user_id': user_id,
            'media_details_id': dst_id,
            'source_type': source_type,
            'source_id': source_id,
            'created_at': now,
        }
        for user_id, source_type, source_id in rows
    ]
    if owner_id is not None:
        values.append(
            {
                'user_id': owner_id,
                'media_details_id': dst_id,
                'source_type': SourceType.DIRECT.value,
                'source_id': 0,
                'created_at': now,
            }
        )
    if values:
        session.execute(
            postgresql.insert(MediaAccess)
            .values(values)
            .on_conflict_do_nothing(constraint='uq_media_access_user_media_source')
        )


def sync_finish_in_place(
    media_details_id: int,
    from_type: MediaType,
    target: MediaType,
    *,
    file_path: str | None = None,
    file_size: int | None = None,
    duration: float | None = None,
) -> InPlaceOutcome:
    """Turn the row into `target` once its chain has delivered, in one transaction.

    Guarded on the row still being the COMPLETE `from_type` row the chain started on. A
    `target` row of the URL that is COMPLETE or still running wins: the item's users get
    access to it instead, and the caller discards what its chain produced. One left behind
    by a chain that ended (a populate that stood down, a failure, a deletion) only holds the
    unique key, so it is deleted; its users get the item, unless they skipped or deleted
    that row, which the ordinary download path likewise deletes without a grant.
    """
    with db.sync_session() as session:
        row = session.execute(
            select(MediaDetails).where(MediaDetails.id == media_details_id).with_for_update()
        ).scalar_one_or_none()
        if row is None or row.media_type != from_type or row.status != TaskStatus.COMPLETE:
            return InPlaceOutcome.GONE

        other = session.execute(
            _upsert_lookup_stmt(row.url, target).with_for_update()
        ).scalar_one_or_none()
        if other is not None:
            if other.status == TaskStatus.COMPLETE or _has_running_chain(session, other):
                _copy_access_rows(session, row.id, other.id, row.owner_id)
                return InPlaceOutcome.GRANTED
            if other.status not in _UNWANTED_STATUSES:
                # Its users asked for this type and never got it: they get the item now.
                _copy_access_rows(session, other.id, row.id, other.owner_id)
            session.execute(delete(MediaDetails).where(MediaDetails.id == other.id))
            session.flush()

        row.media_type = target
        if file_path is not None:
            row.file_path = file_path
            row.file_size_bytes = file_size
        if duration is not None and row.duration is None:
            row.duration = duration
        row.downloaded_at = utc_now()
        row.dismissed_media_types = [
            value for value in row.dismissed_media_types if value != target.value
        ]
        return InPlaceOutcome.FLIPPED


def sync_file_path_in_use(file_path: str) -> bool:
    with db.sync_session() as session:
        stmt = sa_select(MediaDetails.id).where(MediaDetails.file_path == file_path)
        return session.execute(stmt).first() is not None


class DowngradeBlocked(Exception):  # noqa: N818 — a refusal the router turns into a 409, not an error
    """A row of the downgrade's target type is still being worked on, so the two can't merge."""


def _dropped_types(row: MediaDetails, target: MediaType, had_blocks: bool) -> list[str]:
    """The row's dismissed types once it drops to `target`: its own type, and its transcript
    too when it ends with none."""
    dropped = {*row.dismissed_media_types, row.media_type.value}
    if target == MediaType.STREAM and had_blocks:
        dropped.add(MediaType.TRANSCRIPT.value)
    return sorted(dropped)


def _fold_media_into(session, src: MediaDetails, dst: MediaDetails, *, move_blocks: bool) -> None:
    """Move what users hung off `src` onto `dst`, then delete `src`.

    Where both rows have something per user, `dst`'s stays: its tags gain `src`'s, its
    rating is kept, and its resume position yields only to a later one.
    """
    now = utc_now()
    _copy_access_rows(session, src.id, dst.id, src.owner_id)
    session.execute(
        postgresql.insert(MediaTag)
        .from_select(
            ['user_id', 'media_details_id', 'tag_id', 'created_at'],
            sa_select(MediaTag.user_id, literal(dst.id), MediaTag.tag_id, literal(now)).where(
                MediaTag.media_details_id == src.id
            ),
        )
        .on_conflict_do_nothing(constraint='uq_media_tags_user_media_tag')
    )
    session.execute(
        postgresql.insert(MediaRating)
        .from_select(
            ['user_id', 'media_details_id', 'rating', 'created_at', 'updated_at'],
            sa_select(
                MediaRating.user_id,
                literal(dst.id),
                MediaRating.rating,
                MediaRating.created_at,
                MediaRating.updated_at,
            ).where(MediaRating.media_details_id == src.id),
        )
        .on_conflict_do_nothing(constraint='uq_media_ratings_user_media')
    )
    later = aliased(PlaybackState)
    session.execute(
        sa_update(PlaybackState)
        .where(
            and_(
                PlaybackState.media_details_id == dst.id,
                later.media_details_id == src.id,
                later.user_id == PlaybackState.user_id,
                later.last_accessed.is_not(None),
                or_(
                    PlaybackState.last_accessed.is_(None),
                    later.last_accessed > PlaybackState.last_accessed,
                ),
            )
        )
        .values(playback_position=later.playback_position, last_accessed=later.last_accessed)
    )
    session.execute(
        postgresql.insert(PlaybackState)
        .from_select(
            ['user_id', 'media_details_id', 'playback_position', 'last_accessed'],
            sa_select(
                PlaybackState.user_id,
                literal(dst.id),
                PlaybackState.playback_position,
                PlaybackState.last_accessed,
            ).where(PlaybackState.media_details_id == src.id),
        )
        .on_conflict_do_nothing(constraint='uq_playback_state_user_media')
    )
    for model in (PlaySession, Clip, DownloadJob):
        session.execute(
            sa_update(model).where(model.media_details_id == src.id).values(media_details_id=dst.id)
        )
    if (
        move_blocks
        and not session.execute(
            sa_select(TranscriptBlock.id).where(TranscriptBlock.media_details_id == dst.id).limit(1)
        ).first()
    ):
        # Embeddings are keyed on the block, so they follow it.
        session.execute(
            sa_update(TranscriptBlock)
            .where(TranscriptBlock.media_details_id == src.id)
            .values(media_details_id=dst.id)
        )
    session.execute(delete(MediaDetails).where(MediaDetails.id == src.id))


def _leave_playlists(session, media_details_id: int) -> None:
    """Take the item out of every playlist, closing up the positions after it.

    Playlists hold only items with a file. A media row is in a playlist at most once
    (uq_playlist_media), so each playlist closes one gap.
    """
    # Every writer of a playlist's positions locks the playlist before its rows.
    session.execute(
        sa_select(Playlist.id)
        .where(
            Playlist.id.in_(
                sa_select(PlaylistMedia.playlist_id).where(
                    PlaylistMedia.media_details_id == media_details_id
                )
            )
        )
        .order_by(Playlist.id)
        .with_for_update()
    )
    entries = session.execute(
        sa_select(PlaylistMedia.playlist_id, PlaylistMedia.position).where(
            PlaylistMedia.media_details_id == media_details_id
        )
    ).all()
    if not entries:
        return
    session.execute(delete(PlaylistMedia).where(PlaylistMedia.media_details_id == media_details_id))
    now = utc_now()
    for playlist_id, position in entries:
        session.execute(
            sa_update(PlaylistMedia)
            .where(
                and_(PlaylistMedia.playlist_id == playlist_id, PlaylistMedia.position > position)
            )
            .values(position=PlaylistMedia.position - 1)
        )
        session.execute(
            sa_update(Playlist).where(Playlist.id == playlist_id).values(updated_at=now)
        )


def _downgrade_target_row(session, url: str, target: MediaType) -> MediaDetails | None:
    """The COMPLETE `target` row of the URL a downgrade merges into, if any.

    One still being worked on can't be merged into. Any other (deleted, skipped, failed,
    cancelled, or never resolved) is only in the way of the unique key, so it goes: merged
    into, it would take the item out of the library with it.
    """
    other = session.execute(_upsert_lookup_stmt(url, target).with_for_update()).scalar_one_or_none()
    if other is None:
        return None
    if _has_running_chain(session, other):
        raise DowngradeBlocked
    if other.status == TaskStatus.COMPLETE:
        return other
    delete_thumbnail(other.thumbnail_path)
    session.execute(delete(MediaDetails).where(MediaDetails.id == other.id))
    session.flush()
    return None


def _downgrade_once(media_details_id: int, target: MediaType) -> tuple[int, list[str]] | None:
    """One attempt at sync_downgrade_media: (surviving id, files to delete), or None."""
    moved: tuple[str, str] | None = None
    try:
        with db.sync_session() as session:
            row = session.execute(
                select(MediaDetails).where(MediaDetails.id == media_details_id).with_for_update()
            ).scalar_one_or_none()
            if row is None:
                return None
            had_blocks = (
                session.execute(
                    sa_select(TranscriptBlock.id)
                    .where(TranscriptBlock.media_details_id == row.id)
                    .limit(1)
                ).first()
                is not None
            )
            dropped = _dropped_types(row, target, had_blocks)
            doomed = [row.file_path] if row.file_path else []
            # Here rather than before the call, so a refused downgrade leaves them alone.
            _leave_playlists(session, row.id)

            other = _downgrade_target_row(session, row.url, target)

            dest = other or row
            if row.thumbnail_path and (other is None or not other.thumbnail_path):
                kept = move_thumbnail(row.thumbnail_path, kept_thumbnail_path(row.url, target))
                if kept:
                    moved = (row.thumbnail_path, kept)
                dest.thumbnail_path = kept
            elif row.thumbnail_path and row.thumbnail_path != dest.thumbnail_path:
                doomed.append(row.thumbnail_path)

            if other is not None:
                other.dismissed_media_types = sorted({*other.dismissed_media_types, *dropped})
                _fold_media_into(session, row, other, move_blocks=target == MediaType.TRANSCRIPT)
                return other.id, doomed

            if target == MediaType.STREAM:
                session.execute(
                    delete(TranscriptBlock).where(TranscriptBlock.media_details_id == row.id)
                )
                row.transcript_task_record_id = None
            row.media_type = target
            row.file_path = None
            row.file_size_bytes = None
            # Its download is done with; linked, it would read as the item's next change.
            row.download_task_record_id = None
            row.dismissed_media_types = dropped
            session.flush()
            return row.id, doomed
    except Exception:
        if moved:
            move_thumbnail(moved[1], moved[0])
        raise


def sync_downgrade_media(media_details_id: int, target: MediaType) -> int | None:
    """Turn a row into the lesser `target` type in place: the file and, for a stream, the
    transcript go; the row, and everything users hung off it, stays.

    When a `target` row of the URL already exists the two merge into it instead (see
    _fold_media_into), since the key allows one per type; a deleted one is cleared out of
    the way first, and one still being worked on raises DowngradeBlocked. The thumbnail
    moves to its kept path, as for any item without a file. Run in a thread.

    Returns:
        The id of the row the item now is, or None if it no longer exists.
    """
    for attempt in range(2):
        try:
            result = _downgrade_once(media_details_id, target)
        except IntegrityError:
            # A `target` row was inserted under us, past the lock on a row that wasn't
            # there yet; the second attempt finds it and merges.
            if attempt:
                raise
            logger.info(f'Downgrading media {media_details_id}: a {target.value} row appeared')
            continue
        if result is None:
            return None
        survivor, doomed = result
        for path in doomed:
            delete_file(path, cleanup_sidecars=True)
        return survivor
    return None
