# Google sign-in setup

## Google Cloud Console

- Create an OAuth client with type **Web application**.
- Add each frontend origin to **Authorized JavaScript origins**:
  - Local development: `http://localhost:3000`
  - The production Vercel URL and any custom domain
  - Each Vercel preview origin that needs sign-in
- Add the matching callback URI to **Authorized redirect URIs** for every origin:
  - `http://localhost:3000/api/auth/google/callback`
  - `https://<frontend-domain>/api/auth/google/callback`
- Google requires redirect URI matches to be exact; wildcard callback URIs are not supported.
- If the OAuth consent screen is in testing mode, add each test Google account to the test-user list.

## Backend (local or Render)

- Set `GOOGLE_CLIENT_ID` to the Web application client ID.
- Set `GOOGLE_CLIENT_SECRET` to its matching secret. Keep it only in the backend environment.
- Optionally set `GOOGLE_CLIENT_IDS` to comma-separated extra audiences accepted during ID-token validation. The authorization-code flow still uses `GOOGLE_CLIENT_ID`.
- Set `ALLOWED_ORIGINS` to comma-separated origins, for example:
  `http://localhost:3000,https://your-app.vercel.app,https://your-project-*.vercel.app`
- Keep preview patterns project-specific; do not allow every `*.vercel.app` origin.
- `GOOGLE_REDIRECT_URI` remains the fallback for direct backend flows. The frontend auth proxy uses its request origin, checks it against `ALLOWED_ORIGINS`, and uses the same callback URI for authorization and token exchange.
- Restart the Render service after changing environment variables.
- The backend startup check requires both `GOOGLE_CLIENT_ID` and `GOOGLE_CLIENT_SECRET`. It logs whether they are set and only the first six characters of the client ID.
- `GET /api/v1/auth/config-check` returns only `client_id_set` and `origins_configured` booleans.

## Frontend (Vercel)

- Set `BACKEND_API_URL` to the deployed backend base URL.
- This frontend does not create Google tokens in the browser, so it does not need a `NEXT_PUBLIC_GOOGLE_CLIENT_ID`; the backend `GOOGLE_CLIENT_ID` is the single source of truth.
- Redeploy after changing Vercel environment variables; Next.js build-time variables are baked into the deployment.

## Adding an environment or domain

Add the origin to backend `ALLOWED_ORIGINS`, then register its origin and exact callback URI in Google Cloud Console. No application code change is needed. Vercel preview origins can use a project-specific allowed-origin pattern, but Google Console still requires each exact redirect URI.
