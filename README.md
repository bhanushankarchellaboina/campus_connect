# Campus Connect API

A Flask API for reading events and creating or listing event registrations with Supabase.

## Local setup

Use Python 3.12 or newer. From the repository root:

```powershell
py -3.12 -m venv .venv
.venv\Scripts\Activate.ps1
python -m pip install -r backend/requirements.txt
Copy-Item backend/.env.example backend/.env
python backend/app.py
```

Set `SUPABASE_URL` and `SUPABASE_PUBLISHABLE_KEY` in `backend/.env` before starting the app. Never commit `.env` files or service role keys.

The API root at `/` returns service and endpoint information. `GET /health` checks Supabase connectivity and access to the events table. Available routes:

- `GET /api/events`
- `GET /api/events/<id>`
- `POST /api/registrations`
- `GET /api/me/registrations?user_id=<id>`
- `GET /api/events/<id>/registrations`

## Deploy to Render

1. Push this repository to GitHub.
2. In Render, choose **New → Blueprint** and connect the repository. Render reads `render.yaml` from the repository root.
3. Enter `SUPABASE_URL` and `SUPABASE_PUBLISHABLE_KEY` when prompted. Use your Supabase project URL and a publishable/anon key, never a service role key.
4. Deploy. Render installs `backend/requirements.txt`, runs Gunicorn, and checks `/health` for API and Supabase health.

The blueprint creates a web service named `campus-connect-api`. You can change the name in `render.yaml` before connecting it.
## React frontend

`frontend/` contains the Vite + React campus event hub. Configure `frontend/.env` from `.env.example` if Flask is not on localhost, then run `npm install` and `npm run dev`.

Apply `backend/migrations/001_event_capacity_and_profiles.sql`, then `backend/migrations/002_auth_and_authorization.sql`, in the Supabase SQL Editor. The second migration adds Supabase Auth profiles, organizer ownership, and database-enforced access policies. New accounts start as students; an administrator must grant organizer access.

## Deploy the frontend to Vercel

Import this repository in Vercel with `frontend` as the **Root Directory**. Use the Vite framework preset, `npm install`, `npm run build`, and `dist` as the output directory. The SPA fallback is configured in `frontend/vercel.json`.

Set `VITE_API_URL`, `VITE_SUPABASE_URL`, and `VITE_SUPABASE_PUBLISHABLE_KEY` in Vercel. Use the Supabase project's publishable/anon key in the frontend; never put a service role key in Vercel or the frontend. Redeploy after changing these values.

To grant an account organizer access after the user signs up, run this as a Supabase administrator (replace the email):

```sql
update public.profiles p
set role = 'organizer'
from auth.users u
where p.user_id = u.id and lower(u.email) = lower('organizer@campus.edu');
```
