"""Router tests for /history: recording sessions, browsing them, pausing and clearing."""

import uuid
from datetime import UTC, date, datetime, time, timedelta

from fastapi.testclient import TestClient
from sqlalchemy import delete, select, update

from database import db
from main import app
from models import MediaAccess, MediaDetails, MediaType, PlaySession, SourceType, TaskStatus, User


def _body(media_id=1, *, minutes_ago=10, listened=300.0, **overrides):
    now = datetime.now(UTC)
    body = {
        'media_details_id': media_id,
        'started_at': (now - timedelta(minutes=minutes_ago)).isoformat(),
        'ended_at': now.isoformat(),
        'listened_seconds': listened,
        'media_seconds': listened,
        'start_position': 0,
        'end_position': listened,
        'max_position': listened,
        'source': 'library',
    }
    body.update(overrides)
    return body


def _record(client, body, session_uuid=None):
    session_uuid = session_uuid or str(uuid.uuid4())
    return session_uuid, client.put(f'/history/sessions/{session_uuid}', json=body)


def _today_params(**extra):
    return {'date': datetime.now(UTC).date().isoformat(), **extra}


def _rows():
    with db.get_sync_session() as session:
        return list(session.execute(select(PlaySession).order_by(PlaySession.id)).scalars())


def _second_user(client, *, share_media=None):
    reg = client.post('/auth/register', json={'username': 'user2', 'password': 'pass123'})
    user2_id = reg.json()['id']
    client.post(f'/auth/users/{user2_id}/approve')
    if share_media is not None:
        with db.get_sync_session() as session:
            session.add(
                MediaAccess(
                    user_id=user2_id, media_details_id=share_media, source_type=SourceType.DIRECT
                )
            )
            session.commit()
    client2 = TestClient(app)
    client2.post('/auth/login', json={'username': 'user2', 'password': 'pass123'})
    return user2_id, client2


def test_record_requires_login(test_database):
    _, resp = _record(TestClient(app), _body())
    assert resp.status_code == 401


def test_record_then_browse_day(authenticated_client):
    session_uuid, resp = _record(authenticated_client, _body(listened=120))
    assert resp.status_code == 200
    assert resp.json() == {'recorded': True}

    day = authenticated_client.get('/history/day', params=_today_params()).json()
    assert len(day['sessions']) == 1
    play = day['sessions'][0]
    assert play['session_uuid'] == session_uuid
    assert play['title'] == 'Rick Astley - Never Gonna Give You Up (Official Music Video)'
    assert play['channel'] == 'Rick Astley'
    assert play['media_type'] == 'AUDIO'
    assert play['listened_seconds'] == 120
    assert play['available'] is True
    assert day['listened_seconds'] == 120


def test_heartbeats_only_grow_totals(authenticated_client):
    session_uuid, _ = _record(authenticated_client, _body(listened=200))
    # A late, smaller heartbeat (an outbox replay) must not shrink the session.
    _record(authenticated_client, _body(listened=50, minutes_ago=10), session_uuid)
    _record(authenticated_client, _body(listened=260, minutes_ago=10), session_uuid)

    rows = _rows()
    assert len(rows) == 1
    assert rows[0].listened_seconds == 260
    assert rows[0].max_position == 260


def test_snapshot_comes_from_the_media_row_not_the_client(authenticated_client):
    _record(authenticated_client, _body(title='spoofed', channel='spoofed'))
    assert _rows()[0].title.startswith('Rick Astley')


def test_listened_time_is_clamped_to_the_wall_clock(authenticated_client):
    _record(authenticated_client, _body(minutes_ago=1, listened=10_000))
    row = _rows()[0]
    assert row.listened_seconds <= 60 + 120 + 1


def test_completed_when_the_end_is_reached(authenticated_client):
    with db.get_sync_session() as session:
        session.execute(update(MediaDetails).where(MediaDetails.id == 1).values(duration=200.0))
        session.commit()
    _record(authenticated_client, _body(listened=150, max_position=150))
    _record(authenticated_client, _body(listened=190, max_position=191))
    completed = sorted(r.completed for r in _rows())
    assert completed == [False, True]

    _record(authenticated_client, _body(listened=20, max_position=20, ended=True))
    assert sum(r.completed for r in _rows()) == 2


def test_other_users_private_media_is_not_found(authenticated_client):
    _, client2 = _second_user(authenticated_client)
    _, resp = _record(client2, _body(media_id=1))
    assert resp.status_code == 404
    assert _rows() == []


def test_another_users_session_uuid_is_not_found(authenticated_client):
    session_uuid, _ = _record(authenticated_client, _body())
    _, client2 = _second_user(authenticated_client, share_media=1)
    _, resp = _record(client2, _body(listened=999), session_uuid)
    assert resp.status_code == 404
    assert _rows()[0].listened_seconds == 300


def test_unknown_playlist_is_stored_as_null(authenticated_client):
    _, resp = _record(authenticated_client, _body(source='playlist', playlist_id=9999))
    assert resp.status_code == 200
    assert _rows()[0].playlist_id is None


def test_pausing_stops_recording(authenticated_client):
    assert authenticated_client.get('/auth/me').json()['keep_play_history'] is True

    resp = authenticated_client.put('/auth/me/play-history', json={'enabled': False})
    assert resp.status_code == 200
    assert resp.json()['keep_play_history'] is False
    assert authenticated_client.get('/auth/me').json()['keep_play_history'] is False

    _, resp = _record(authenticated_client, _body())
    assert resp.json() == {'recorded': False}
    assert _rows() == []

    authenticated_client.put('/auth/me/play-history', json={'enabled': True})
    _, resp = _record(authenticated_client, _body())
    assert resp.json() == {'recorded': True}


def test_clear_deletes_and_refuses_older_sessions(authenticated_client):
    old_uuid, _ = _record(authenticated_client, _body(minutes_ago=30))
    resp = authenticated_client.delete('/history')
    assert resp.json() == {'deleted': 1}
    assert _rows() == []

    # Another device still heartbeating a session from before the clear.
    _, resp = _record(authenticated_client, _body(minutes_ago=30, listened=400), old_uuid)
    assert resp.json() == {'recorded': False}

    later = datetime.now(UTC) + timedelta(seconds=1)
    _, resp = _record(
        authenticated_client,
        _body(started_at=later.isoformat(), ended_at=(later + timedelta(seconds=30)).isoformat()),
    )
    assert resp.json() == {'recorded': True}


def test_admin_view_is_ignored(authenticated_client):
    _, client2 = _second_user(authenticated_client, share_media=1)
    _record(client2, _body())

    resp = authenticated_client.get('/history/day', params=_today_params(admin_view=True))
    assert resp.json()['sessions'] == []
    assert len(client2.get('/history/day', params=_today_params()).json()['sessions']) == 1


def test_invalid_time_zone_is_rejected(authenticated_client):
    resp = authenticated_client.get('/history/day', params=_today_params(tz='Mars/Olympus'))
    assert resp.status_code == 400


def test_search_supports_and_or(authenticated_client):
    _record(authenticated_client, _body(media_id=1))
    _record(authenticated_client, _body(media_id=2))

    def titles(q):
        resp = authenticated_client.get('/history/search', params={'q': q})
        return sorted(s['channel'] for s in resp.json()['sessions'])

    assert titles('rick astley') == ['MusRest', 'Rick Astley']
    assert titles('remastered && 4K') == ['MusRest']
    assert titles('official || remastered') == ['MusRest', 'Rick Astley']
    assert titles('nothing like this') == []


def test_hard_deleted_media_keeps_its_snapshot(authenticated_client):
    with db.get_sync_session() as session:
        user_id = session.execute(select(User.id)).scalar_one()
        media = MediaDetails(
            url='https://example.com/gone',
            media_type=MediaType.VIDEO,
            title='Gone video',
            channel='Gone channel',
            status=TaskStatus.COMPLETE,
            owner_id=user_id,
        )
        session.add(media)
        session.flush()
        session.add(MediaAccess(user_id=user_id, media_details_id=media.id))
        session.commit()
        media_id = media.id

    _record(authenticated_client, _body(media_id=media_id))
    with db.get_sync_session() as session:
        session.execute(delete(MediaDetails).where(MediaDetails.id == media_id))
        session.commit()

    play = authenticated_client.get('/history/day', params=_today_params()).json()['sessions'][0]
    assert play['media_details_id'] is None
    assert play['title'] == 'Gone video'
    assert play['available'] is False


def test_deleting_a_user_deletes_their_history(authenticated_client):
    user2_id, client2 = _second_user(authenticated_client, share_media=1)
    _record(client2, _body())
    with db.get_sync_session() as session:
        session.execute(delete(User).where(User.id == user2_id))
        session.commit()
    assert _rows() == []


def test_stats_endpoints_answer(authenticated_client):
    _record(authenticated_client, _body())
    for path in ('summary', 'calendar', 'rhythm', 'top', 'on-this-day'):
        resp = authenticated_client.get(f'/history/{path}', params={'tz': 'Europe/Berlin'})
        assert resp.status_code == 200, path
    resp = authenticated_client.get('/history/over-time', params={'granularity': 'week'})
    assert resp.status_code == 200
    assert len(resp.json()['periods']) == 52


def _old_play(day: date, *, title='Old video', channel='Old channel'):
    """A play long enough ago that recording would refuse it."""
    started = datetime.combine(day, time(12))
    with db.get_sync_session() as session:
        user_id = session.execute(select(User.id)).scalar_one()
        session.add(
            PlaySession(
                session_uuid=uuid.uuid4(),
                user_id=user_id,
                title=title,
                channel=channel,
                media_type=MediaType.VIDEO,
                started_at=started,
                ended_at=started + timedelta(minutes=5),
                listened_seconds=300,
                media_seconds=300,
                source='library',
            )
        )
        session.commit()


def _calendar(client, **params):
    resp = client.get('/history/calendar', params=params)
    assert resp.status_code == 200, resp.text
    return resp.json()


def test_calendar_narrows_to_search(authenticated_client):
    _record(authenticated_client, _body(media_id=1))
    _record(authenticated_client, _body(media_id=2))

    assert [d['count'] for d in _calendar(authenticated_client)['data']] == [2]
    matching = _calendar(authenticated_client, q='remastered')
    assert [d['count'] for d in matching['data']] == [1]
    assert matching['max_count'] == 1

    nothing = _calendar(authenticated_client, q='nothing like this')
    assert nothing['data'] == []
    assert nothing['max_count'] == 0
    assert nothing['first_date'] is None
    assert _calendar(authenticated_client, q='&&')['data'] == []


def test_calendar_pages_back(authenticated_client):
    today = datetime.now(UTC).date()
    old_day = today - timedelta(days=730)
    _old_play(old_day)
    _record(authenticated_client, _body())

    latest = _calendar(authenticated_client)
    assert [d['date'] for d in latest['data']] == [today.isoformat()]
    assert latest['first_date'] == old_day.isoformat()
    assert latest['end_date'] == today.isoformat()

    window = _calendar(
        authenticated_client,
        start=(old_day - timedelta(days=100)).isoformat(),
        end=(old_day + timedelta(days=100)).isoformat(),
    )
    assert [d['date'] for d in window['data']] == [old_day.isoformat()]
    assert window['start_date'] == (old_day - timedelta(days=100)).isoformat()

    future = _calendar(authenticated_client, end=(today + timedelta(days=30)).isoformat())
    assert future['end_date'] == today.isoformat()


def test_calendar_first_date_follows_search(authenticated_client):
    old_day = datetime.now(UTC).date() - timedelta(days=500)
    _old_play(old_day, title='Ancient remastered upload')
    _record(authenticated_client, _body(media_id=1))

    assert _calendar(authenticated_client, q='remastered')['first_date'] == old_day.isoformat()
    assert _calendar(authenticated_client, q='rick')['first_date'] is not None
    assert (
        _calendar(authenticated_client, q='official')['first_date']
        == datetime.now(UTC).date().isoformat()
    )


def test_calendar_rejects_bad_ranges(authenticated_client):
    today = datetime.now(UTC).date()

    def status_of(**params):
        return authenticated_client.get('/history/calendar', params=params).status_code

    assert status_of(start=today.isoformat(), end=(today - timedelta(days=1)).isoformat()) == 422
    assert status_of(start=(today - timedelta(days=400)).isoformat()) == 422
    assert status_of(start=(today - timedelta(days=370)).isoformat()) == 200


def test_day_narrows_to_search(authenticated_client):
    _record(authenticated_client, _body(media_id=1, listened=100.0))
    _record(authenticated_client, _body(media_id=2, listened=200.0))

    day = authenticated_client.get('/history/day', params=_today_params(q='remastered')).json()
    assert [s['channel'] for s in day['sessions']] == ['MusRest']
    assert day['listened_seconds'] == 200.0

    everything = authenticated_client.get('/history/day', params=_today_params()).json()
    assert len(everything['sessions']) == 2
    assert (
        authenticated_client.get('/history/day', params=_today_params(q='&&')).json()['sessions']
        == []
    )
