# Optional Vercel web deployment

Vercel is an optional alternative host for `apps/web`; the default deployment keeps the web app on Railway. If you choose Vercel, its Next.js server-side proxy must reach the API over a public HTTPS origin because Vercel is outside Railway's private network. The proxy keeps `ADMIN_API_TOKEN` server-side and the browser calls only `/api/backend/*`.

## Create the Vercel project

1. Import this Git repository into Vercel.
2. Set **Root Directory** to `apps/web`. The app-local `vercel.json` pins `npm ci`, `npm run build`, and the Next.js framework preset.
3. Set the project Node.js version to **22.x** to match the web container toolchain.
4. Deploy only after the Railway API is reachable over HTTPS and its database migrations have succeeded.

`apps/web/next.config.ts` uses Next.js's normal Vercel build output when `VERCEL` is set. It keeps `output: "standalone"` for Docker/Railway.

## Server-side environment variables

Set these in Vercel project environment settings; do not use a `NEXT_PUBLIC_` prefix:

| Variable | Value |
|---|---|
| `BACKEND_API_URL` | Public HTTPS origin for the Railway API. Do not use a `*.railway.internal` URL or append `/api/v1`. |
| `ADMIN_API_TOKEN` | Same strong token configured on the Railway API. |
| `DASHBOARD_ACCESS_PASSWORD` | Strong dashboard login password. |
| `SESSION_SECRET` | Random secret of at least 32 characters for signed HTTP-only sessions. |

Keep Production and Preview isolated. Do not point untrusted Preview deployments at production or reuse production credentials by default. Vercel sets `NODE_ENV=production`; dashboard auth fails closed if password/session or production API protection is missing.

The backend proxy declares a 30-second maximum function duration and has a 20-second upstream request timeout; verify the Vercel plan permits it. Durable discovery jobs are enqueued and processed by the Railway worker outside Vercel.

This repository contains a Vercel-compatible app configuration, but no Vercel project or deployment was created from this workspace.
