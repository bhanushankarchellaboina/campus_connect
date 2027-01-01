# CampusConnect frontend

## Local development

```powershell
npm install
Copy-Item .env.example .env
npm run dev
```

The local API defaults to `http://localhost:5000`. Configure the Supabase URL and publishable key in `frontend/.env` for email/password authentication. Database reads and writes go through Flask using the signed-in user's access token.

## Deploy to Vercel

Import this Git repository in Vercel and configure:

- **Root Directory:** `frontend`
- **Framework Preset:** Vite
- **Install Command:** `npm install`
- **Build Command:** `npm run build`
- **Output Directory:** `dist`

`vercel.json` contains the build/output settings and an SPA fallback. Set these project environment variables in each environment you deploy:

```text
VITE_API_URL=https://<the-flask-service-url-from-render>.onrender.com
VITE_SUPABASE_URL=https://<your-project>.supabase.co
VITE_SUPABASE_PUBLISHABLE_KEY=<your-supabase-publishable-key>
```

Copy the exact public URL from the Render service page. Do not infer it from the service name. Redeploy Vercel after changing a variable because Vite embeds `VITE_*` values at build time. Use only the Supabase publishable key in the frontend, never a service role key.

For local development, keep `VITE_API_URL=http://localhost:5000` in `frontend/.env`.

## Flask and Supabase

The Flask API should be deployed on Render from the repository root using the existing `render.yaml`; its health check is `GET /health`, which verifies Supabase access to the events table. Set `SUPABASE_URL` and `SUPABASE_PUBLISHABLE_KEY` in Render's environment settings.

The Flask API allows cross-origin requests and the GET, POST, PUT, PATCH, DELETE, and OPTIONS methods used by this frontend. Browser requests use JSON and no cookies. The API URL must use HTTPS in production.

Apply `../backend/migrations/001_event_capacity_and_profiles.sql`, then `../backend/migrations/002_auth_and_authorization.sql`, to the same Supabase project configured in Render. New users sign up as students. An admin must set `profiles.role` to `organizer` before that account can publish events. Existing events have no verified owner; an admin must assign `owner_id` to an organizer account before that organizer can manage them.
