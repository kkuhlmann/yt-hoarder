"""Where stream-only media shows up: the All and Stream-only views, never Downloads, and not
at all once the viewer has anything COMPLETE that keeps more of the same video.

Real SQL throughout, for the same reason as test_transcript_only_scope.py: the supersede
rule is a correlated subquery, so a mock would prove nothing.
"""

from datetime import UTC, datetime
from types import SimpleNamespace

import pytest
from sqlmodel import select

from database import db
from models import LIBRARY_MEDIA_TYPES, MediaAccess, MediaType, TaskStatus
from repositories import media_details as md_repo
from repositories import stats as stats_repo
from schemas import DownloadJobDTO
from serializers import serialize_download_job
from tasks.media import filter_completed_downloads_impl
from tests.transcript_seed import seed_media, seed_user

RELEASED = datetime(2025, 5, 6, tzinfo=UTC)
ALONE = 'https://www.youtube.com/watch?v=streamAlone'
UPGRADED = 'https://www.youtube.com/watch?v=nowAVideo01'
UPGRADING = 'https://www.youtube.com/watch?v=stillQueued'
DELETED = 'https://www.youtube.com/watch?v=videoGone01'
INDEXED = 'https://www.youtube.com/watch?v=indexedToo1'
THEIRS = 'https://www.youtube.com/watch?v=theirStream'

STREAM = MediaType.STREAM
COMPLETE = TaskStatus.COMPLETE.value


@pytest.fixture
def corpus(clean_database, pgvector_schema):
    session = db.get_sync_session()
    try:
        me = seed_user(session, 'me')
        other = seed_user(session, 'other')

        def media(url, *, owner=me, blocks=(), access=None, **kw):
            return seed_media(
                session,
                owner_id=owner,
                url=url,
                channel='Streams',
                title=url[-11:],
                released=RELEASED,
                blocks=list(blocks),
                grant_access_to=access,
                **kw,
            )

        ns = SimpleNamespace(me=me, other=other)
        ns.alone = media(ALONE, media_type=STREAM, access=me)
        ns.upgraded = media(UPGRADED, media_type=STREAM, access=me)
        ns.upgraded_video = media(UPGRADED, access=me)
        ns.upgrading = media(UPGRADING, media_type=STREAM, access=me)
        media(UPGRADING, access=me, status=TaskStatus.QUEUED.value)
        ns.deleted = media(DELETED, media_type=STREAM, access=me)
        media(DELETED, status=TaskStatus.DELETED.value)
        ns.indexed = media(INDEXED, media_type=STREAM, access=me)
        ns.indexed_transcript = media(
            INDEXED, media_type=MediaType.TRANSCRIPT, access=me, blocks=('a talk',)
        )
        # The other user's stream of a video only I downloaded: mine can't hide theirs.
        ns.theirs = media(THEIRS, owner=other, media_type=STREAM, access=other)
        ns.my_copy = media(THEIRS, access=me, blocks=('a lecture',))
        return ns
    finally:
        session.close()


async def _listed(user_id, **kwargs) -> set[int]:
    result = await md_repo.get_all_media_details(
        status=COMPLETE, page_size=None, user_id=user_id, rating_user_id=user_id, **kwargs
    )
    return {r['id'] for r in result['records']}


async def test_stream_view_hides_what_complete_fuller_media_replaced(corpus):
    listed = await _listed(corpus.me, media_types=[STREAM])

    # An upgrade still in flight, or one deleted again, leaves the stream watchable.
    assert listed == {corpus.alone, corpus.upgrading, corpus.deleted}


async def test_all_view_lists_every_type_once(corpus):
    listed = await _listed(corpus.me, media_types=None)

    assert listed == {
        corpus.alone,
        corpus.upgraded_video,
        corpus.upgrading,
        corpus.deleted,
        corpus.indexed_transcript,
        corpus.my_copy,
    }


async def test_downloads_view_never_lists_streams(corpus):
    listed = await _listed(corpus.me, media_types=list(LIBRARY_MEDIA_TYPES))

    assert listed == {corpus.upgraded_video, corpus.my_copy}


async def test_a_stream_never_supersedes_a_transcript(corpus):
    listed = await _listed(corpus.me, media_types=[MediaType.TRANSCRIPT])

    assert listed == {corpus.indexed_transcript}


async def test_supersede_is_decided_per_viewer(corpus):
    assert await _listed(corpus.other, media_types=[STREAM]) == {corpus.theirs}


async def test_admin_view_shows_every_stream(corpus):
    listed = await _listed(None, media_types=[STREAM])

    assert listed == {
        corpus.alone,
        corpus.upgraded,
        corpus.upgrading,
        corpus.deleted,
        corpus.indexed,
        corpus.theirs,
    }


async def test_groups_count_streams(corpus):
    result = await md_repo.get_media_groups(
        group_by='channel', user_id=corpus.me, rating_user_id=corpus.me, media_types=None
    )

    [group] = result['groups']
    assert group['stream_count'] == 3
    assert group['video_count'] == 2
    assert group['transcript_count'] == 1


async def test_stats_count_streams_only_when_asked(corpus):
    library = await md_repo.get_media_stats(
        user_id=corpus.me, status=COMPLETE, media_types=list(LIBRARY_MEDIA_TYPES)
    )
    everything = await md_repo.get_media_stats(user_id=corpus.me, status=COMPLETE)

    assert library['total_downloads'] == 2
    assert everything['total_downloads'] == 6


async def test_transcription_coverage_leaves_streams_out(corpus):
    stats_repo._cache.clear()
    stats = await stats_repo.get_transcription_stats()

    # Two videos and a transcript-only item; one video and the transcript have blocks.
    assert stats['total_media'] == 3
    assert stats['with_transcripts'] == 2


def test_superseded_lookups_agree_with_the_views(corpus):
    urls = [ALONE, UPGRADED, UPGRADING, DELETED, INDEXED, THEIRS]

    assert md_repo.sync_get_superseded_urls(urls, corpus.me, STREAM) == {
        UPGRADED,
        INDEXED,
        THEIRS,
    }
    assert md_repo.sync_get_superseded_urls(urls, corpus.other, STREAM) == set()
    assert md_repo.sync_get_superseded_urls(urls, corpus.me, MediaType.VIDEO) == set()


async def test_single_url_check_for_a_direct_request(corpus):
    assert await md_repo.is_superseded_for(UPGRADED, corpus.me, STREAM)
    assert not await md_repo.is_superseded_for(UPGRADING, corpus.me, STREAM)
    assert not await md_repo.is_superseded_for(UPGRADED, corpus.other, STREAM)


def _access_rows(user_id: int, media_id: int) -> int:
    session = db.get_sync_session()
    try:
        return len(
            session.execute(
                select(MediaAccess).where(
                    MediaAccess.user_id == user_id, MediaAccess.media_details_id == media_id
                )
            ).all()
        )
    finally:
        session.close()


def _job(url: str, user_id: int) -> dict:
    return serialize_download_job(
        DownloadJobDTO(url=url, media_type=STREAM, user_id=user_id, subscription_id=1)
    )


def test_subscription_filter_drops_superseded_stream_jobs_without_a_grant(corpus):
    new_url = 'https://www.youtube.com/watch?v=brandNew001'

    kept = filter_completed_downloads_impl([_job(THEIRS, corpus.me), _job(new_url, corpus.me)])

    assert [job['url'] for job in kept] == [new_url]
    assert _access_rows(corpus.me, corpus.theirs) == 0


def test_subscription_filter_shares_an_existing_stream(corpus):
    assert filter_completed_downloads_impl([_job(ALONE, corpus.other)]) == []
    assert _access_rows(corpus.other, corpus.alone) == 1
