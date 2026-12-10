# Electoral Intelligence Unified Frontend

Single modular React + Vite application hosting the **Analytics**, **Caller**, and reserved **Root Admin** portals under one build, one router, and one static deployment. All requests communicate directly with the Analytics Backend and Caller Service using explicit backend origins (no dev or production proxy).

## Portal Routes

| Path | Portal | Notes |
|---|---|---|
| `/analytics` | Analytics Landing Dashboard | Requires Analytics admin sign-in |
| `/analytics/gis` | Analytics GIS Map Explorer | Lazy-loaded Leaflet & PostGIS layers |
| `/caller` | Caller Workspace | Requires Caller or Admin sign-in |
| `/caller/workspace` | Caller Workspace (alias) | Same workspace view |
| `/caller/admin` | Caller Admin Console | Requires `admin` role in Caller session |
| `/root-admin/*` | Root Admin (Reserved) | Non-functional placeholder for future RBAC phase |
| `/`, `/gis/*`, `/admin/*` | Legacy Redirects | Preserves bookmarks and query parameters |

## Local Development

```bash
cd frontend
npm install
cp .env.example .env.local
npm run dev
```

The unified frontend runs on `http://localhost:5173` and connects directly to:
- `VITE_API_URL` (default local: `http://localhost:8000`)
- `VITE_GRAPHQL_API` (default local: `http://localhost:8000/graphql`)
- `VITE_CALLER_API_URL` (default local: `http://localhost:8001`)

Ensure `FRONTEND_ORIGINS` on Analytics Backend and `CALLER_FRONTEND_ORIGINS` on Caller Service include `http://localhost:5173` and `http://127.0.0.1:5173` (or your deployed frontend origin in production).

## Environment Variables

- `VITE_API_URL` (**required**): Base URL for Analytics Backend (REST auth + AI agent).
- `VITE_GRAPHQL_API` (optional): Explicit GraphQL URL (defaults to `${VITE_API_URL}/graphql`).
- `VITE_CALLER_API_URL` (**required**): Base URL for Caller Service (`/api/caller/*`).

Missing or invalid `http(s)://` URLs display a configuration error screen at startup rather than falling back to relative paths.

## Build & Single-Frontend Deployment

```bash
cd frontend
npm ci
npm run build
```

Output is written to `frontend/dist/`. Deploy using `frontend/railway.toml` and `frontend/Dockerfile` (see [RAILWAY_DEPLOYMENT.md](../RAILWAY_DEPLOYMENT.md)) with `VITE_API_URL`, `VITE_GRAPHQL_API`, and `VITE_CALLER_API_URL` set at build time, and SPA rewrite fallback from `/*` to `/index.html` so direct navigation and browser refresh work on `/analytics/*`, `/caller/*`, and `/root-admin/*`.
