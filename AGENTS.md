# AGENTS.md

Guidance for AI coding agents working in this repository.

`README.md` covers what the app does and how an end user installs it. This file is the map, plus the
few rules that apply everywhere. The invariants, traps and reasons behind each area live in
`.claude/rules/`.

## Deep-dive files

Each file in `.claude/rules/` carries `paths:` frontmatter, so Claude Code loads it only when you open
a matching file. **Other agents: read the matching file before you change anything in that area** —
most of what you can't get from the code is there, not here.

| Read when touching | File | Covers |
|---|---|---|
| `app/orchestrator/`, `app/tasks/`, `repositories/task_records/`, the ytdl, task and subscription routers | `orchestrator.md` | Lanes and the priority ladder, the subscription pipeline and Check now, the download chain, the cancel and resubmit rules, deferral, lane resizing, cron retargeting, fan-out throttling, the RESOLVING placeholder, lifecycle hooks, sprite generation, the no-file and in-place chains, clips cut from YouTube |
| `app/tasks/`, `models.py`, `services/transcript.py`, `services/in_place.py`, the media-details and ytdl code | `media-types.md` | The transcription pipeline, transcript-only and stream-only media, and changing an item's type in place: why each is the way it is |
| `app/repositories/`, `app/routers/`, `app/services/`, `models.py`, `main.py`, `migrations/` | `backend-domains.md` | Model constraints, the router map and SPA catch-all, the query-building convention, storage limits, the access-repo factory, `/semantic/search` scoping, embeddings, password recovery, migrations, the seeded `app_settings` row, no-file media in queries, play history |
| `frontend/` | `frontend.md`, then the `frontend-*.md` file for the area | Rules for every frontend file and an index of the rest: toolchain, testing, library surfaces, the media page and transcripts, playback, offline mode, auth, stats |
| Dockerfiles, compose files, workflows, `Taskfile.yml`, `setup.sh`, `config.py` | `deployment.md` | The compose-file chain, Taskfile container traps, multi-arch images and GHCR, config precedence and plumbing |
| `backend/tests/` | `testing.md` | Running the suite, the conftest fixture chain, and why each piece of it is load-bearing |
| `app/ytdlp/` | `ytdlp.md` | Player clients, Deno, the three throttling knobs, POT provider keys, cookie handling, impersonation |
| `app/mcp_server/`, `repositories/access_tokens.py`, `routers/tokens.py`, `routers/extension.py`, `routers/uploads.py` | `mcp.md` | Why the MCP transport must be stateless, Route not Mount, its own bearer auth, token scopes and the REST bearer paths of the extension and of uploads, the token validity rules, the logging restore, in-app link base URLs |
| `upload_urls.py`, `routers/uploads.py`, `repositories/uploads.py`, `services/uploads.py`, `services/media_probe.py`, `services/storage_quota.py`, `tasks/uploads.py` | `uploads.md` | Uploaded files: the made-up address and where it must be refused, skipping what was sent before, staging and the move into the library, telling what a file is, converting what doesn't play everywhere |
| `extension/`, `.github/workflows/extension*.yml` | `extension.md` | The browser extension: its permission model, background-only fetches, URL rules mirroring `ytdlp/urls.py`, per-browser manifests, finding the API base, release tags |

**New guidance goes in whichever file matches its scope.** Add it here only if it applies everywhere;
a new area gets a new rule file and a row in this table. Every rule file must keep its `paths:`
frontmatter: without it the file loads into *every* session, which is the problem this split exists
to solve.

## Architecture

**Backend** (`backend/app/`). `database.py` keeps **dual async/sync engines**: async for FastAPI and
the orchestrator control plane, sync for job bodies running in lane threads and in the ML child
process. All background work runs inside the uvicorn process via `orchestrator/`, on four lanes, and
Postgres `task_records` is the only durable task state. Job bodies live in `tasks/`, data access in
`repositories/`, and `routers/` has one router per domain.

**Media items** come in four `MediaType`s. `AUDIO` and `VIDEO` keep a file; `TRANSCRIPT` (indexed for
search, never kept) and `STREAM` (watched through YouTube) keep none. **An item is one row, and its
type changes in place**, so its id, and everything users hang off it (tags, ratings, resume position,
play history, clips, shares), survives every change.

**Frontend** (`frontend/app/`): Next 16, statically exported in production, with an offline mode
built on a service worker from `frontend/sw/`.

**Browser extension** (`extension/`): a separate npm package, one Manifest V3 WebExtension built for
Chrome and Firefox, versioned and released on its own `extension-v*` tags.

## Authentication & Access Control

JWT via HTTP-only cookies. First registered user is auto-admin and auto-approved; the rest need admin
approval. `middleware/auth.py` sets `request.state.user_id` / `is_admin` on every request;
`dependencies.py` enforces optional / required / admin.

**Access control is three-tier:** Owner (`entity.user_id`) → Shared (AccessTable row) → Admin. The
filter is `effective_user_id = None if (admin_view and is_admin) else user_id`, where None means no
filter at all. A shared user's "delete" removes only their own access row; the entity persists for the
owner. Tags and ratings are **per-user, not per-entity** — `Tag`, `MediaTag` and `MediaRating` all
carry `user_id`, so two users sharing a media row keep independent tags and ratings on it. Play
history (`/history`) is always the caller's own and ignores `admin_view`.

**Personal access tokens are scoped, and each scope opens one surface only.** `mcp` tokens
authenticate `/mcp`; `extension` tokens authenticate only `POST /ytdl/`, `POST /subscriptions`,
`GET /extension/me` and `GET /extension/tasks`; `upload` tokens authenticate only `/uploads`. Both
REST scopes go through route dependencies rather than the auth middleware. Every other REST route
stays cookie-only, and the cookie never authenticates MCP, `/extension` or `/uploads`. A token acts as
its user, never with admin view, and dies with a password change.

**Password recovery has no email integration**: every path is trust- or filesystem-based, and session
invalidation (the middleware drops any token whose `iat` predates `User.password_changed_at`) is the
load-bearing mechanism.

## yt-dlp

- **Every yt-dlp version bump goes through the `yt-dlp-upgrade` skill** — a hand edit of the floor
  in `backend/pyproject.toml`, a `uv lock --upgrade-package yt-dlp`, or a Dependabot PR moving it in
  `backend/uv.lock` — before the lock is committed or the PR merged. `player_client` is passed
  explicitly, so upstream's default-client changes never take effect on their own.
- For a download failing *right now* — empty files, 403s, `Signature solving failed`, a video stuck as
  not-yet-released — use the `yt-dlp-diagnostics` skill.

## Commands, tests and configuration

- `bash setup.sh` does interactive first-time setup, defaulting to the published GHCR image. Day to
  day this project uses [Taskfile](https://taskfile.dev/): run **`task help`** for the target list.
- Backend tests run on the **host** (`cd backend && uv run pytest`, or `task backend:test`) against a
  Postgres testcontainer, so Docker must be up. Frontend tests run via Vitest (`task frontend:test`),
  co-located next to their source as `*.test.ts` / `*.test.tsx`.
- `config.yml` is the single source of settings (`config.sample.yml` is the annotated set), and
  **it outranks env vars**, the opposite of what you'd expect. Runtime settings, lane widths and the
  subscription cadence among them, live in the single-row `app_settings` table and are edited in the
  Settings UI — never in `config.yml`.

## Code Style

- **Default to no comment. Fewer, higher-value comments beat more of them.** Before writing one, ask
  whether the code can say it via naming/structure instead — if so, don't add it. A comment earns its
  place only when it captures something the code can't: a non-obvious constraint, an invariant, a
  workaround, or a reason a "cleaner" alternative would be wrong. This cuts both ways: don't add
  low-value comments, and delete existing ones that don't clear the bar when you're already touching
  that code.
  - Bad — restates the line below it: `# Return the final tags` above a tag-select query, or
    `# Initialize SQLAlchemy database engines` above `db.initialize_database()`. Delete on sight.
  - Good — states a constraint the code can't: `# Race condition: another worker already created a task
    for this URL. The partial unique index (ix_task_records_active_unique) prevents duplicates.`
    Worth keeping.
- **Don't narrate history** ("this used to do X", "previously we..."). That belongs in the commit message,
  not the code, and it rots as the codebase moves on. The one exception: when the past behavior is the
  only thing that makes a present-day invariant make sense — and even then, keep the present-day
  constraint as the point, with the history as one clause in service of it, not a changelog entry. (E.g.
  explaining a cache is keyed on a value's *contents* because that value used to be a fresh object
  literal each render — enough to stop someone from "simplifying" it back to an identity check.)
- **Docstrings get a different bar than inline comments, not a free pass.** Their audience is a caller who
  won't read the implementation, so describing parameters/return shape/side effects is their actual job —
  that's not a WHAT-violation. But a docstring that only restates the function name in prose (e.g.
  `"""Get all subscriptions for a user."""` above `get_all_subscriptions_impl(user_id)`) adds nothing a
  signature didn't already say, and should go. FastAPI route docstrings are a further special case: they
  render in the generated OpenAPI/Swagger UI as end-user-facing API documentation, so judge them as
  documentation for API consumers, not narration for code readers.
- Backend: Ruff formatter, single quotes, 100 char lines; repository queries follow the convention in
  `backend-domains.md`. Frontend: ESLint flat config, TypeScript strict, and lint must stay at
  **0 errors** (the React Compiler rules held at `warn` are explained in `frontend-toolchain.md`).

## README Maintenance

`README.md` targets **end users**; this file targets **developers and agents**. When a change touches
user-facing behavior, config options, architecture, compose setup, dev commands, or troubleshooting,
check whether the README needs the same update.
