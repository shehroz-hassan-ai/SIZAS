# SIZAS frontend

The Next.js App Router application lives here. For full-stack setup, see the
[project README](../README.md).

```powershell
Copy-Item .env.example .env.local
npm install
npm run dev
```

The server-side `/api/health` route proxies to FastAPI. Set
`BACKEND_API_URL` in `.env.local` when the backend is not at
`http://127.0.0.1:8000`.

Run `npm test`, `npm run lint`, and `npm run build` for frontend checks.
