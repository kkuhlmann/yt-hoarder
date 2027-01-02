"""Upload tokens over REST: the upload routes they open, and nothing beyond them."""

from datetime import timedelta

import pytest
from fastapi import Depends, FastAPI, Request
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text, update

import main
from config import settings
from database import db
from dependencies import get_upload_token
from main import app
from middleware.auth import OptionalAuthMiddleware
from models import PersonalAccessToken, User, utc_now
from rate_limit import (
    ALL_LIMITERS,
    EXTENSION_AUTH_FAIL_LIMITER,
    MCP_AUTH_FAIL_LIMITER,
    UPLOAD_AUTH_FAIL_LIMITER,
    UPLOAD_TOKEN_LIMITER,
)
from tests.alembic_runner import run_alembic, scratch_database

VIDEO_URL = 'https://www.youtube.com/watch?v=UpLoAdToKe1'
CHANNEL_URL = 'https://www.youtube.com/@UploadChannel'
DOWNLOAD_BODY = {'url': VIDEO_URL, 'media_type': 'VIDEO'}
SUBSCRIPTION_BODY = {'url': CHANNEL_URL, 'media_type': 'AUDIO', 'audio_only': True}
UNKNOWN_TOKEN = 'ytdlh_not-a-real-token'


@pytest.fixture
def mcp_served(mcp_on, monkeypatch):
    """Put the MCP endpoint behind its auth check, with no server a request could reach."""
    monkeypatch.setattr(main.mcp_endpoint, 'server', object())


def _create(client, scope='upload') -> str:
    response = client.post('/auth/tokens', json={'name': 'script', 'scope': scope})
    assert response.status_code == 201, response.text
    return response.json()['token']


def _bearer(token: str) -> dict:
    return {'Authorization': f'Bearer {token}'}


def _ping(client, token: str | None = None):
    return client.get('/uploads/ping', headers=_bearer(token) if token else None)


def _second_user(client) -> TestClient:
    reg = client.post('/auth/register', json={'username': 'user2', 'password': 'pass1234'})
    client.post(f'/auth/users/{reg.json()["id"]}/approve')
    client2 = TestClient(app)
    client2.post('/auth/login', json={'username': 'user2', 'password': 'pass1234'})
    return client2


def _update(model, **values):
    session = db.get_sync_session()
    try:
        session.execute(update(model).values(**values))
        session.commit()
    finally:
        session.close()


# --- what an upload token opens ---


@pytest.mark.parametrize('mcp_enabled', [True, False])
def test_an_upload_token_is_created_whether_mcp_is_on_or_off(
    authenticated_client, monkeypatch, mcp_enabled
):
    monkeypatch.setattr(settings.mcp, 'enabled', mcp_enabled)

    created = authenticated_client.post('/auth/tokens', json={'name': 'x', 'scope': 'upload'})

    assert created.status_code == 201
    assert created.json()['scope'] == 'upload'
    assert [t['scope'] for t in authenticated_client.get('/auth/tokens').json()] == ['upload']


def test_ping_names_the_tokens_user(authenticated_client):
    token = _create(authenticated_client)

    response = _ping(TestClient(app), token)

    assert response.status_code == 200
    assert response.json() == {'username': 'testadmin'}


def test_a_token_acts_as_its_own_user_whoever_holds_the_cookie(authenticated_client):
    token = _create(_second_user(authenticated_client))

    assert _ping(authenticated_client, token).json() == {'username': 'user2'}


def test_an_admins_upload_token_carries_no_admin_rights(authenticated_client):
    probe = FastAPI()
    probe.add_middleware(OptionalAuthMiddleware)

    @probe.get('/cookie')
    async def cookie_state(request: Request):
        return {'is_admin': request.state.is_admin}

    @probe.get('/token', dependencies=[Depends(get_upload_token)])
    async def token_state(request: Request):
        return {'is_admin': request.state.is_admin}

    token = _create(authenticated_client)
    client = TestClient(probe, cookies=authenticated_client.cookies)

    assert client.get('/cookie').json() == {'is_admin': True}
    assert client.get('/token', headers=_bearer(token)).json() == {'is_admin': False}


# --- and what it doesn't ---


@pytest.mark.parametrize(
    ('method', 'path', 'body'),
    [
        ('POST', '/ytdl/', DOWNLOAD_BODY),
        ('POST', '/subscriptions', SUBSCRIPTION_BODY),
        ('GET', '/extension/me', None),
        ('GET', '/extension/tasks', None),
        ('GET', '/media-details/', None),
        ('GET', '/media-details/semantic/search?semantic_search=x', None),
        ('DELETE', '/media-details/1', None),
        ('GET', '/subscriptions', None),
        ('DELETE', '/subscriptions/1', None),
        ('POST', '/subscriptions/1/check', None),
        ('GET', '/tasks', None),
        ('GET', '/tasks/stats', None),
        ('GET', '/tasks/some-task', None),
        ('GET', '/sse/progress', None),
        ('GET', '/auth/tokens', None),
        ('POST', '/auth/tokens', {'name': 'x', 'scope': 'upload'}),
        ('DELETE', '/auth/tokens/1', None),
        ('GET', '/auth/users', None),
    ],
)
def test_an_upload_token_opens_nothing_else(authenticated_client, method, path, body):
    token = _create(authenticated_client)

    response = TestClient(app).request(method, path, json=body, headers=_bearer(token))

    assert response.status_code == 401


def test_an_upload_token_does_not_authenticate_mcp(authenticated_client, mcp_served):
    token = _create(authenticated_client)

    response = TestClient(app).post('/mcp', json={}, headers=_bearer(token))

    assert response.status_code == 401


def test_an_upload_token_beside_a_cookie_does_not_add_a_download(authenticated_client):
    token = _create(authenticated_client)

    response = authenticated_client.post('/ytdl/', json=DOWNLOAD_BODY, headers=_bearer(token))

    assert response.status_code == 401


# --- what the upload routes refuse ---


def test_ping_without_a_token_is_refused(test_database):
    response = _ping(TestClient(app))

    assert response.status_code == 401
    assert 'upload token' in response.json()['detail']
    assert response.headers['WWW-Authenticate'].startswith('Bearer')


def test_the_cookie_does_not_authenticate_uploads(authenticated_client):
    assert _ping(authenticated_client).status_code == 401


@pytest.mark.parametrize('scope', ['extension', 'mcp'])
def test_a_token_of_another_scope_is_refused(authenticated_client, mcp_on, scope):
    token = _create(authenticated_client, scope=scope)

    assert _ping(TestClient(app), token).status_code == 401
    assert authenticated_client.get('/auth/tokens').json()[0]['last_used_at'] is None


@pytest.mark.parametrize(
    ('model', 'values'),
    [
        (PersonalAccessToken, {'expires_at': utc_now() - timedelta(seconds=1)}),
        (User, {'password_changed_at': utc_now() + timedelta(days=1)}),
        (User, {'must_change_password': True}),
        (User, {'is_approved': False}),
    ],
)
def test_the_token_validity_rules_apply(authenticated_client, model, values):
    token = _create(authenticated_client)
    _update(model, **values)

    assert _ping(TestClient(app), token).status_code == 401


def test_a_revoked_token_is_refused(authenticated_client):
    token = _create(authenticated_client)
    token_id = authenticated_client.get('/auth/tokens').json()[0]['id']

    authenticated_client.delete(f'/auth/tokens/{token_id}')

    assert _ping(TestClient(app), token).status_code == 401


# --- rate limits ---


def test_the_upload_budgets():
    assert (UPLOAD_TOKEN_LIMITER.limit, UPLOAD_TOKEN_LIMITER.window_seconds) == (240, 60)
    assert (UPLOAD_AUTH_FAIL_LIMITER.limit, UPLOAD_AUTH_FAIL_LIMITER.window_seconds) == (30, 300)
    assert UPLOAD_TOKEN_LIMITER in ALL_LIMITERS
    assert UPLOAD_AUTH_FAIL_LIMITER in ALL_LIMITERS


def test_failed_uploads_are_limited_without_blocking_the_extension_or_mcp(
    authenticated_client, mcp_served, monkeypatch
):
    for limiter in (UPLOAD_AUTH_FAIL_LIMITER, EXTENSION_AUTH_FAIL_LIMITER, MCP_AUTH_FAIL_LIMITER):
        monkeypatch.setattr(limiter, 'limit', 2)
    upload_token = _create(authenticated_client)
    extension_token = _create(authenticated_client, scope='extension')
    anonymous = TestClient(app)

    for _ in range(2):
        assert _ping(anonymous, UNKNOWN_TOKEN).status_code == 401
    blocked = _ping(anonymous, upload_token)

    assert blocked.status_code == 429
    assert int(blocked.headers['Retry-After']) >= 1
    extension = anonymous.get('/extension/me', headers=_bearer(extension_token))
    assert extension.status_code == 200
    assert anonymous.post('/mcp', json={}, headers=_bearer(UNKNOWN_TOKEN)).status_code == 401


def test_failures_of_the_extension_and_mcp_do_not_block_uploads(
    authenticated_client, mcp_served, monkeypatch
):
    for limiter in (UPLOAD_AUTH_FAIL_LIMITER, EXTENSION_AUTH_FAIL_LIMITER, MCP_AUTH_FAIL_LIMITER):
        monkeypatch.setattr(limiter, 'limit', 1)
    token = _create(authenticated_client)
    anonymous = TestClient(app)

    assert anonymous.get('/extension/me', headers=_bearer(UNKNOWN_TOKEN)).status_code == 401
    assert anonymous.post('/mcp', json={}, headers=_bearer(UNKNOWN_TOKEN)).status_code == 401

    assert _ping(anonymous, token).status_code == 200


def test_each_token_has_its_own_budget(authenticated_client, monkeypatch):
    monkeypatch.setattr(UPLOAD_TOKEN_LIMITER, 'limit', 2)
    token = _create(authenticated_client)
    other_token = _create(authenticated_client)
    anonymous = TestClient(app)

    for _ in range(2):
        assert _ping(anonymous, token).status_code == 200
    blocked = _ping(anonymous, token)

    assert blocked.status_code == 429
    assert int(blocked.headers['Retry-After']) >= 1
    assert _ping(anonymous, other_token).status_code == 200


# --- the migration ---


def _insert_user(conn) -> None:
    conn.execute(
        text(
            'INSERT INTO users (id, username, password_hash, is_admin, is_approved, created_at, '
            'must_change_password, keep_play_history) '
            "VALUES (1, 'u', 'x', true, true, now(), false, true)"
        )
    )


def _insert_token(conn, scope: str) -> None:
    conn.execute(
        text(
            'INSERT INTO personal_access_tokens '
            '(user_id, name, scope, token_hash, token_prefix, created_at) '
            "VALUES (1, 't', CAST(:scope AS tokenscope), :scope, 'p', now())"
        ),
        {'scope': scope},
    )


def _scopes(conn) -> list[str]:
    query = text('SELECT scope::text FROM personal_access_tokens ORDER BY id')
    return list(conn.execute(query).scalars())


def test_the_migration_runs_on_a_fresh_database(postgres_container, tmp_path):
    url = scratch_database(postgres_container, 'migration_upload_scope_fresh')

    run_alembic(url, tmp_path, 'upgrade', 'head')

    engine = create_engine(url)
    with engine.begin() as conn:
        _insert_user(conn)
        _insert_token(conn, 'UPLOAD')
        assert _scopes(conn) == ['UPLOAD']
    engine.dispose()


def test_the_migration_keeps_the_tokens_that_exist(postgres_container, tmp_path):
    url = scratch_database(postgres_container, 'migration_upload_scope_upgrade')
    run_alembic(url, tmp_path, 'upgrade', 'add_playlist_media_source_index')
    engine = create_engine(url)
    with engine.begin() as conn:
        _insert_user(conn)
        _insert_token(conn, 'MCP')
        _insert_token(conn, 'EXTENSION')

    run_alembic(url, tmp_path, 'upgrade', 'head')

    with engine.begin() as conn:
        _insert_token(conn, 'UPLOAD')
        assert _scopes(conn) == ['MCP', 'EXTENSION', 'UPLOAD']
    engine.dispose()
