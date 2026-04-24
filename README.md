# QuickLend PH — lending website

A complete working lending website built with Flask. Users can register, apply
for loans, make payments, and view history. Admins can approve or reject
applications and see portfolio stats.

## Features
- Register / login / logout with hashed passwords
- Loan calculator (simple interest)
- Apply for loans (amount, term, purpose)
- User dashboard: outstanding balance, active count, total borrowed
- Loan detail page with payment form and history
- Admin console: stats, approve/reject, user list
- SQLite locally, Postgres (Supabase) in production via `DATABASE_URL`

## Run locally

```bash
pip install -r requirements.txt
python lendingwebsitetest.py
```

Visit http://127.0.0.1:5000

Admin login: `admin@lend.ph` / `admin123`
(change via `ADMIN_EMAIL` and `ADMIN_PASSWORD` env vars)

## Environment variables
| Var | Purpose | Default |
|---|---|---|
| `DATABASE_URL` | Postgres connection string. If empty, uses local SQLite. | *(unset)* |
| `SECRET_KEY` | Flask session secret. Set in production. | dev fallback |
| `ADMIN_EMAIL` | Admin account email (created on first boot). | `admin@lend.ph` |
| `ADMIN_PASSWORD` | Admin account password. | `admin123` |

## Deploy to Supabase + Vercel

These steps need your own Supabase and Vercel accounts — I cannot log in for you.

### 1. Create a Supabase project
1. Go to https://supabase.com → New project.
2. Once ready, open **Project Settings → Database → Connection string → URI**.
3. Copy the `postgresql://...` string. That is your `DATABASE_URL`.

### 2. Push this folder to GitHub
```bash
cd "c:/Users/Cyrhiel/Music/LEND"
git init
git add .
git commit -m "Initial commit: QuickLend PH lending website"
# create a new repo on github.com first, then:
git remote add origin https://github.com/<you>/<repo>.git
git branch -M main
git push -u origin main
```

### 3. Deploy on Vercel
1. Go to https://vercel.com → **Add New → Project** → import the GitHub repo.
2. Framework preset: **Other**. Root directory: leave default.
3. Under **Environment Variables**, add:
   - `DATABASE_URL` = the Supabase URI from step 1
   - `SECRET_KEY` = a random long string (e.g. run `python -c "import secrets; print(secrets.token_hex(32))"`)
   - `ADMIN_EMAIL` = your admin email
   - `ADMIN_PASSWORD` = a strong password
4. Click **Deploy**. Vercel picks up `vercel.json` and serves `api/index.py`.

First request triggers `init_db()` which creates tables in Supabase and seeds
the admin user.

### Notes / limitations
- Vercel's Python runtime is serverless; every cold start opens a fresh DB
  connection. Fine for light traffic, but for production scale add a pooler
  (Supabase provides a connection pooler URL — prefer that over the direct
  connection string for serverless).
- Session data lives in the signed Flask cookie, so no server-side session
  store is needed.
- Static files in `/static` are served by the Flask app through the catch-all
  route in `vercel.json`. For heavier traffic, move them to Vercel's CDN by
  adding a static route before the catch-all.

## Project layout
```
lendingwebsitetest.py   # Flask app (routes, DB wrapper, business logic)
templates/              # Jinja2 templates
static/style.css        # Styles
api/index.py            # Vercel entrypoint
vercel.json             # Vercel build + routing config
requirements.txt        # Python deps
```
