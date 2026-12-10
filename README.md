# SIZAS — Autonomous Code Intelligence Studio

SIZAS is a modular-monolith foundation for an AI-assisted code debugging and repair application. The repository keeps the Next.js interface and FastAPI API as separate applications while leaving room for shared product features to live in one backend.

## Architecture

- `frontend/` — Next.js App Router, React, and TypeScript.
- `backend/` — FastAPI application, PostgreSQL models and migrations, Google OIDC, and API routes.
- The frontend's `/api/health` and `/api/auth/*` routes proxy to FastAPI using the server-only `BACKEND_API_URL` setting.
- Google identity is keyed by Google's stable `sub`; OAuth tokens are verified and discarded, transaction secrets are encrypted, and sessions are opaque server-backed cookies.
- PostgreSQL (SQLAlchemy 2.x and Psycopg 3) is required for application persistence. `GET /health` runs `SELECT 1` and returns `{"status":"ok"}` when the database is reachable; `GET /api/v1/health` retains its existing database status response.
- Projects and every task child record carry database-enforced user ownership. Project API queries are scoped to the authenticated session user. Project ZIP archives are validated and extracted into private per-user/per-project directories under `AGENT_WORKSPACE_ROOT`; original workspace files remain on disk, while redacted retrieval chunks and embeddings are stored in PostgreSQL.
- The single-agent engine uses Gemini native function calling, a bounded LangGraph observe/retrieve/plan/execute/replan/verify workflow, a PostgreSQL checkpointer for resumable execution, and PostgreSQL execution records. File changes are proposals until explicitly approved.
- Gemini function calling and Google OpenID Connect are configured through environment variables; no credentials are included.

## Agent engine

The agent is enabled by setting `GEMINI_API_KEY` in `backend\.env`. It requires an authenticated user and a project owned by that user. The agent workspace is private and is located at:

```text
<AGENT_WORKSPACE_ROOT>\<authenticated-user-id>\<owned-project-id>\
```

`AGENT_WORKSPACE_ROOT` defaults to `backend\data\workspaces`. Create a project in the dashboard and import a ZIP archive from its project page before starting an investigation. Archive import is bounded by `AGENT_MAX_ARCHIVE_BYTES` and `AGENT_MAX_ARCHIVE_UNCOMPRESSED_BYTES`; traversal, symbolic links, secret files, dependency directories, and unsupported binary content are rejected or skipped. The engine only accesses that authenticated user's project workspace.

Create a task with `POST /api/v1/agent/tasks`, passing `project_id`, `objective`, and any `approved_checks`. The only executable checks are fixed Python test/compile and frontend test/lint/typecheck/build commands; each must be explicitly approved when creating the task. Start it with `POST /api/v1/agent/tasks/{task_id}/start`. Gemini dynamically selects native tools based on persisted observations and retrieved code evidence; the compiled LangGraph workflow checkpoints task-scoped state in PostgreSQL and can resume after an approval pause or interrupted request. The engine persists each observation, retrieval result, tool selection, tool result, replan, and verification step. Task status, steps, logs, report, and proposed changes are exposed under `/api/v1/agent/tasks/{task_id}`. State-changing endpoints require the existing Origin and CSRF protections.

At task start, supported text files are chunked and embedded with `GEMINI_EMBEDDING_MODEL` (default `gemini-embedding-001`). `POST /api/v1/projects/{project_id}/index` can trigger the same owner-scoped, incremental indexing manually; the project page includes this action. Retrieval filters by authenticated user, project, and embedding model. This PostgreSQL installation does not provide pgvector, so vectors are stored as 768-dimensional float32 `BYTEA` values and ranked with exact cosine similarity in Python. This fallback is bounded by `AGENT_RAG_MAX_CHUNKS` and does not provide an approximate-nearest-neighbor index; pgvector is not required or claimed to be enabled. Retrieval references and concise snippets are shown in task details; private model reasoning is not exposed.

The application-owned RAG table is managed by Alembic (`0005_project_code_chunks`). LangGraph's checkpointer creates and upgrades its own `checkpoints`, `checkpoint_writes`, `checkpoint_blobs`, and `checkpoint_migrations` tables through `PostgresSaver.setup()` on first task execution; these library-owned tables are excluded from Alembic application-schema comparisons.

The agent cannot run arbitrary shell commands or directly write files. It may create a proposed text-file change; inspect it with `GET /api/v1/agent/tasks/{task_id}/changes`, then explicitly approve or reject it through the corresponding change endpoint. Approved edits use an atomic replacement and preserve a backup under `.sizas-backups`. The model is bounded to five reasoning iterations, ten tool calls, configured timeouts, and configured input/output/file and retrieval limits. Unit tests use injected deterministic planner and embedding providers; production task execution returns a configuration error if Gemini credentials are absent.

## Prerequisites

- Node.js 20.9 or later and npm.
- Python 3.12 or later (the current environment uses Python 3.14).
- A running PostgreSQL server and an application database role. The health endpoint performs a real database query.

## Run locally

### Backend

```powershell
cd backend
if (-not (Test-Path .env)) { Copy-Item .env.example .env }
py -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements-dev.txt
notepad .env
alembic upgrade head
uvicorn app.main:app --reload --no-access-log
```

Set `DATABASE_URL` in `backend\.env` before migrating. Use a PostgreSQL connection URL such as `postgresql+psycopg://sizas_app:<URL-encoded-password>@localhost:5432/sizas`; the template intentionally does not assume a username or password.
The API is available at `http://127.0.0.1:8000`; its health endpoint is `http://127.0.0.1:8000/api/v1/health`.

### Render deployment

Set the Render service Root Directory to `backend`, configure `DATABASE_URL` and other required secrets in the Render dashboard, and keep `DATABASE_POOL_SIZE` at `5`. Set the Health Check Path to `/health`.

Use this exact Start Command:

```text
alembic upgrade head && uvicorn app.main:app --host 0.0.0.0 --port $PORT
```

### PostgreSQL on Windows

Check the PostgreSQL service and client path before running client commands:

```powershell
Get-Service *postgres*
$Psql = 'F:\postresql\bin\psql.exe'
Test-Path $Psql
```

In an elevated PowerShell terminal, start the installed service if needed:

```powershell
Start-Service -Name 'postgresql-x64-18'
Get-Service -Name 'postgresql-x64-18'
```

Start the service only if it is stopped, using an elevated PowerShell terminal:

```powershell
Get-Service -Name 'postgresql-x64-18'
Start-Service -Name 'postgresql-x64-18'
```

Connect using PostgreSQL administrator credentials that are already available to you. `-W` prompts for the password without putting it on the command line:

```powershell
$PgAdminUser = Read-Host 'PostgreSQL administrator role'
& $Psql -h 127.0.0.1 -p 5432 -U $PgAdminUser -d postgres -W
```

Inspect whether the intended application role and `sizas` database already exist before making changes. Create only missing resources; do not reset existing role passwords or drop/recreate the database. Use an existing authorized application role and ensure it has the required schema/table privileges. URL-encode special characters in its password in `DATABASE_URL`, then save that value in `backend\.env`; do not commit the file.

From `backend\` with the virtual environment active, verify a real SQL query, apply/verify migrations, and start the API:

```powershell
python -c "from sqlalchemy import text; from app.db.session import get_session_factory; db = get_session_factory()(); print(db.execute(text('SELECT version()')).scalar_one().split()[0]); db.close()"
alembic upgrade head
alembic current
uvicorn app.main:app --reload --no-access-log
```

In another PowerShell terminal, verify the live API health:

```powershell
Invoke-RestMethod http://127.0.0.1:8000/api/v1/health
```

The database and migration commands require the service running and a configured `DATABASE_URL`. If the service is absent, `Test-Path $Psql` is false, or administrator credentials are unavailable, install/configure PostgreSQL or ask its administrator for access; SIZAS does not guess credentials or fall back to SQLite.

Project endpoints are `GET/POST /api/v1/projects` and `GET/PATCH/DELETE /api/v1/projects/{project_id}`. Reads require a valid session; writes require the configured frontend `Origin` and a CSRF token from `GET /api/v1/auth/csrf`.

### Frontend

In another terminal:

```powershell
cd frontend
if (-not (Test-Path .env.local)) { Copy-Item .env.example .env.local }
npm ci
npm run dev
```

Open `http://localhost:3000`. The Next.js dev logger omits the OAuth callback route, and Uvicorn access logging is disabled in the commands above because callback URLs contain one-time authorization code and state values. After Google sign-in, the dashboard shows real user-scoped project and task data. Use Projects to create, search, and manage project workspaces; Agent Workspace to submit a task and explicitly select permitted validation checks; and Tasks to review, search, and filter persisted execution history. Task details show persisted execution steps, logs, proposed changes, approvals, and reports. All application API requests pass through the same-origin, route-allowlisted Next.js proxy; it forwards only the SIZAS session cookie and CSRF/origin headers. The application shell checks backend health through `/api/health`. Set `BACKEND_API_URL` in `frontend/.env.local` if the backend is hosted elsewhere.

The local application is not usable for Google sign-in until the real Google OAuth client ID and secret are configured. Agent execution additionally requires a real `GEMINI_API_KEY`; missing Gemini credentials return a clear service error and are never replaced with a mock in production routes.

## Checks

```powershell
# From backend/
python -m pytest
python -m compileall -q app migrations tests
python -m pip check
alembic check

# From frontend/
npm test
npm run lint
npx tsc --noEmit
npm run build
```

## Google OAuth setup

1. In Google Cloud Console, select or create a project and enable the Google Identity / OAuth APIs.
2. Configure the OAuth consent screen, add the app name and support email, and add your account as a test user while the app is in testing.
3. Create an OAuth client ID with application type **Web application**.
4. Add `http://localhost:3000` as an authorized JavaScript origin.
5. Add `http://localhost:3000/api/auth/google/callback` as an authorized redirect URI. It must exactly match `GOOGLE_REDIRECT_URI`.
6. Copy the real client ID and client secret into `backend/.env`; never put either credential in frontend variables or source files.
7. For deployment, use HTTPS origins and callback URLs, register those exact values in Google Cloud Console, set `APP_ENV=production`, and set the matching `FRONTEND_ORIGIN`, `GOOGLE_REDIRECT_URI`, and frontend `BACKEND_API_URL`.

The callback uses OIDC `state`, `nonce`, and PKCE. It verifies the Google token signature, issuer, audience, expiry, nonce, and verified email before creating/updating the account. No login is simulated: the sign-in endpoint returns `503` until both Google credentials are configured.
OAuth failures show a safe diagnosis in the landing-page message when the backend can identify a failure stage. The frontend accepts only fixed reason codes; the backend logs only a failure stage, HTTP status, and allowlisted Google error code. Provider descriptions, authorization codes, tokens, cookies, and OAuth state are never forwarded to the browser or written to these diagnostics.

Protected API handlers should use the shared `get_current_user` identity dependency; state-changing handlers must additionally use `require_csrf`. Resource queries must scope ownership to the authenticated user's server-derived `id`, never a client-supplied `user_id`. The frontend proxy forwards only the SIZAS session/state cookies and the CSRF header.

### Administrator access

All accounts receive the `user` role by default. To grant administrator access, first have the intended user sign in, then use an authorized PostgreSQL administrator to read that account's stable Google subject with a parameterized query such as `SELECT google_sub FROM users WHERE email = $1;`, binding the verified account email as the parameter. Add the resulting subject to `ADMIN_GOOGLE_SUBS` in `backend\.env` (comma-separated for multiple subjects) and have the user sign in again. The verified Google subject, not a client-supplied role or email, is used to grant the stored `admin` role. Removing a subject from the allowlist does not silently demote an existing administrator; revoke access by changing that user's `role` to `user` through an authorized database operation. The admin API exposes aggregate counts only and is independently protected by the backend role check.

## Configuration still required

- For a new environment, set `DATABASE_URL` to a running PostgreSQL database and apply the migrations before using persistent APIs or signing in. The development database configured for this workspace was verified on PostgreSQL 18.6; never copy its local credentials into source control.
- Add a Gemini API key to `backend\.env` to enable real agent execution.
- Configure Google OAuth client ID/secret and the authorized redirect URI using the steps above.
- Keep local `.env` files private; only the `.env.example` templates belong in source control.
