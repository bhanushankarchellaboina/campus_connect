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

The API root at `/` returns service and endpoint information. Available routes:

- `GET /api/events`
- `GET /api/events/<id>`
- `POST /api/registrations`
- `GET /api/me/registrations?user_id=<id>`
- `GET /api/events/<id>/registrations`

## Deploy to Render

1. Push this repository to GitHub.
2. In Render, choose **New → Blueprint** and connect the repository. Render reads `render.yaml` from the repository root.
3. Enter `SUPABASE_URL` and `SUPABASE_PUBLISHABLE_KEY` when prompted. Use your Supabase project URL and a publishable/anon key, never a service role key.
4. Deploy. Render installs `backend/requirements.txt`, runs Gunicorn, and checks `/` for service health.

The blueprint creates a web service named `campus-connect-api`. You can change the name in `render.yaml` before connecting it.
## React frontend

`frontend/` contains the Vite + React campus event hub. Configure `frontend/.env` from `.env.example` if Flask is not on localhost, then run `npm install` and `npm run dev`.

Before enabling create/edit/delete and capacity-safe registration, apply `backend/migrations/001_event_capacity_and_profiles.sql` to the Supabase project. This adds event fields and attendee details expected by the interface and the transaction function used by registration.

## Deploy the frontend to Vercel

Import this repository in Vercel with `frontend` as the **Root Directory**. Use the Vite framework preset, `npm install`, `npm run build`, and `dist` as the output directory. The SPA fallback is configured in `frontend/vercel.json`.

Set `VITE_API_URL` in Vercel for Production, Preview, and Development to the exact public HTTPS URL shown on the Render service page. Verify `GET <VITE_API_URL>/` returns this Flask API's JSON health response and `GET <VITE_API_URL>/api/events` returns HTTP 200 JSON before deploying the frontend. Do not infer the URL from the Render service name. Redeploy after changing the value. Keep Supabase keys in Render only, never in Vercel or the frontend.
