# CivicLens AI

**A civic issue reporting and operations prototype.** Residents submit local problems—including road damage, water supply, traffic signals, and public safety—with a map pin and optional photo. Authorized city staff review a separate citywide queue, update report status, and use map, chart, and AI-assisted triage views.

**Live demo:** [civiclens-ai-green.vercel.app](https://civiclens-ai-green.vercel.app): click **Try as a resident** or **Try as city staff**. No sign-up needed; all people and reports in the demo are fictional.

### What makes it more than a CRUD app

- **AI triage pipeline:** Claude with structured JSON output when an API key is configured, plus a local scikit-learn classifier as an always-available fallback. Personal data is redacted before any text leaves the app.
- **Location-aware duplicate detection:** text similarity, distance and recency combined, so three reports of the same pothole are linked and raise its priority.
- **Human-in-the-loop feedback:** every AI suggestion is logged next to the staff's final decision. Those decisions feed retraining, and the AI workspace shows the staff agreement rate.
- **MLOps basics:** versioned model artifacts with a model card, cross-validated per-category metrics, and a CI quality gate that fails the build if macro-F1 drops.
- **Production habits:** rate limiting, structured logs, an open-redirect guard, migrations on serverless cold start (with an advisory lock), and 54 automated tests.

See [docs/AI_SYSTEM.md](docs/AI_SYSTEM.md) for the full design.

> **Prototype notice:** this is a portfolio/demo application, not a municipal production service. The included classifier is trained on a small hand-written dataset. Model output and rule-based priority suggestions are not validated for operational decisions; staff must review them. Do not enter sensitive personal information.

## Product tour

| Public landing | Resident workspace | Staff operations |
|---|---|---|
| ![CivicLens landing page](docs/screenshots/landing.png) | ![Resident report workspace](docs/screenshots/citizen.png) | ![City staff operations dashboard](docs/screenshots/staff.png) |

If screenshots are not included in a source distribution, run the app using the instructions below and capture these three pages at desktop width.

### Resident journey

1. Register a resident account or sign in.
2. Describe an issue, choose or request an AI category suggestion, pin the location, and optionally attach a photo.
3. See only your own reports, current status, the report history, and staff updates.
4. After a report is resolved, provide an optional 1–5 rating and comment.

### City staff journey

1. A staff account is provisioned by a project administrator; there is no public staff sign-up.
2. Sign in to open the staff-only operations dashboard.
3. Filter/search the citywide queue, inspect report details and map locations, assign a department and staff owner, and update status or priority.
4. Review the report event history and the prototype SLA-overdue indicators.
5. Use the staff-only AI workspace to run the triage pipeline, check the model card and per-category metrics, see where staff corrected the AI, and spot clusters of open reports.

## Architecture

```mermaid
flowchart LR
    Citizen[Resident browser] -->|session login, report form| Django[Django web app]
    Staff[Staff browser] -->|staff-only workspace| Django
    Django --> Auth[Django authentication and role checks]
    Django --> API[DRF APIs]
    Django --> DB[(SQLite local / PostgreSQL deployment)]
    Django --> Uploads[Local media or S3-compatible object storage]
    API --> Triage[AI triage service]
    Triage -->|redacted text| LLM[Claude structured output]
    Triage -->|fallback| Classifier[TF-IDF + Logistic Regression]
    Triage --> Dupes[Geo + text duplicate search]
    Triage --> Log[(AIPrediction log + staff feedback)]
    Django --> Map[Esri World Street Map tiles via Leaflet]
    Django --> Charts[Chart.js visualizations]
```

### Technology choices

- **Django + Django REST Framework:** existing API and server-rendered experience; one deployment and no separate SPA build is needed for this prototype.
- **PostgreSQL in Compose; SQLite for local setup:** local onboarding remains lightweight, while the container stack exercises a production-style relational database.
- **Leaflet + Esri World Street Map:** clickable report pins using Esri's public street basemap and its required source attribution. Tile access depends on internet connectivity and Esri's usage terms; production deployments with significant traffic should select a provider and plan that meet their needs.
- **Chart.js:** accessible, responsive category and status visualizations based on database records.
- **Claude (optional) + scikit-learn:** the LLM gives better accuracy and multilingual understanding; the TF-IDF + logistic regression model keeps the app working without an API key or during outages. Current classifier baseline: macro-F1 ≈ 0.60 (5-fold CV, 198 examples). It is not a claim of real-world accuracy.
- **Guided onboarding:** role-specific quick tours help residents and staff learn the interface. The tour works offline; it is not a conversational LLM.

## Run locally

Requirements: Python 3.12+ and pip.

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
python manage.py migrate
python manage.py createsuperuser
python manage.py runserver
```

Open [http://127.0.0.1:8000/](http://127.0.0.1:8000/). Use the account you created to sign in. A normal registration creates a resident, never a staff account. The first staff account is the Django superuser created with `createsuperuser`; additional staff should be granted the `is_staff` flag through Django admin or a controlled management process.

Local development settings have a deliberately insecure fallback secret. Set `DJANGO_SECRET_KEY` and `DJANGO_DEBUG=False` before exposing the app beyond a local development machine. Copy `.env.example` for environment variable names; Django does not read `.env` automatically outside Docker Compose.

## Run with Docker Compose

Requires Docker Engine and the Compose plugin.

```bash
cp .env.example .env
# Replace the example Django and PostgreSQL secrets in .env before use.
docker compose up --build
docker compose exec web python manage.py createsuperuser
```

Visit [http://localhost:8000/](http://localhost:8000/). Compose starts PostgreSQL with a persistent named volume, waits for its health check, then the web container applies migrations, collects static assets, and starts Gunicorn. Uploaded photos persist in a separate volume. Stop with `docker compose down`; named volumes (and their data) are retained. **Do not use `docker compose down -v` unless you intend to delete those volumes.**

For a real host, put the web service behind HTTPS, configure `DJANGO_ALLOWED_HOSTS` and `DJANGO_CSRF_TRUSTED_ORIGINS` for the deployment domain, use unique generated secrets, set `DJANGO_DEBUG=False`, and enable `DJANGO_SECURE_SSL_REDIRECT=True` only when TLS termination and forwarded-protocol headers are correctly configured. Back up PostgreSQL and uploaded media; the included Compose file is a demonstrator, not a complete managed production platform.

## Deploy to Vercel

Vercel detects this Django project through `WSGI_APPLICATION` and the Python dependencies; no custom `vercel.json` or build command is needed. It collects `STATIC_ROOT` assets during deployment. Do not use SQLite or the function filesystem for persistent app data.

1. Import `tarun-jaiin/civiclens-ai` from the Vercel dashboard and keep the project root at the repository root.
2. Add a managed PostgreSQL database through Vercel Marketplace (for example, Neon) and make its pooled PostgreSQL URL available to the project as `DATABASE_URL`.
3. Add `DJANGO_SECRET_KEY` (generate one with `python -c "import secrets; print(secrets.token_urlsafe(50))"`), `DJANGO_DEBUG=False`, and `DJANGO_SECURE_SSL_REDIRECT=True`. Add any custom domain to `DJANGO_ALLOWED_HOSTS` and its `https://` origin to `DJANGO_CSRF_TRUSTED_ORIGINS`. Vercel deployment hostnames are added automatically.
4. Optional: add `ANTHROPIC_API_KEY` to turn on LLM triage (the local classifier is used without it). Demo mode is on by default on Vercel; set `CIVICLENS_DEMO_MODE=false` for a non-demo deployment.
5. Deploy from Vercel. Pending migrations are applied automatically when the first instance starts.
6. Create the first staff account using a local environment with the production database variables loaded: `python manage.py createsuperuser`. Resident registration remains public.

No object-storage service is required. Photo uploads are disabled on Vercel by default because function filesystems are ephemeral; they remain available locally. If durable report photos are needed later, configure an S3-compatible provider by setting `AWS_STORAGE_BUCKET_NAME`, `AWS_ACCESS_KEY_ID`, and `AWS_SECRET_ACCESS_KEY` together, plus `AWS_S3_ENDPOINT_URL` and `AWS_S3_REGION_NAME` when your provider requires them. Vercel Functions use an ephemeral writable `/tmp`, used for the classifier's generated model cache. Database migrations are not run during builds, because the build cannot reach the database. Instead each new serverless instance applies pending migrations at start-up (guarded by a PostgreSQL advisory lock) and, in demo mode, seeds the demo data once. Set `CIVICLENS_AUTO_MIGRATE=false` to turn this off and migrate manually. Review Vercel and database provider quotas or charges before sharing the app publicly.

## Deploy a portfolio demo to Render

The included [render.yaml](render.yaml) is a Render Blueprint for a free web service and PostgreSQL database. To deploy:

1. Push this repository to GitHub and sign in to Render.
2. In Render, choose **New → Blueprint**, select this GitHub repository, and apply the `render.yaml` blueprint.
3. Wait for the web service to finish its first build and migration, then open its `onrender.com` URL.
4. Open the web service's Shell in Render and run `python manage.py createsuperuser` to create the first staff account. Resident self-registration remains available on the public site.

The app accepts Render's `DATABASE_URL` as well as the separate PostgreSQL environment variables used by Docker Compose. The Blueprint uses free-tier resources for demonstration only: free services can sleep, database retention and availability are limited by the provider's current free-tier terms, and uploaded files on an ephemeral web filesystem are not durable. Do not use this deployment for real citizen data. For an operational service, choose a paid database and persistent media storage, set up backups, and review hosting, privacy, and map-tile terms.

## Roles and routes

| Route | Access | Purpose |
|---|---|---|
| `/` | Public | Product overview and clear resident/staff entry points |
| `/register/` | Public | Resident self-registration |
| `/login/` | Public | Sign in; staff are routed to operations, residents to their reports |
| `/citizen/` | Authenticated resident | Submit, map, and follow your own reports |
| `/dashboard/` | Authenticated staff (`is_staff`) | Citywide filters, charts, report map, department assignment, and SLA overview |
| `/complaint/<id>/` | Owner or staff | Report details, event history, and AI suggestion; staff can assign and update |
| `/assistant/` | Authenticated staff | AI workspace: triage sandbox, model card, monitoring, hotspots, staff corrections |
| `/demo/<resident\|staff>/` | Public (POST, demo mode only) | One-click sign-in to fictional demo accounts |
| `/api/` | See API auth rules | Existing DRF endpoints |

Unauthorized users are redirected or denied. Residents cannot view another resident's report or use staff status-update actions.

## API endpoints

- `POST /api/auth/register/` — backwards-compatible token registration
- `POST /api/auth/login/` — DRF token login
- `GET /api/auth/profile/` — authenticated profile
- `GET, POST /api/complaints/` — authenticated; residents see/create their own reports, staff can view the citywide list
- `GET /api/complaints/<id>/` — authenticated report detail subject to ownership
- `POST /api/ai/predict/` — authenticated; residents receive matches from their own reports, staff can compare the citywide queue
- `GET /api/ai/status/` — model version, algorithm and evaluation metrics
- `GET /api/ai/monitoring/` — staff-only prediction monitoring and hotspots
- `GET /api/analytics/dashboard/` — staff-only aggregate dashboard counts
- `GET /api/schema/` — machine-readable OpenAPI schema
- `GET /healthz/` — application and database readiness check

The browser UI uses Django session authentication and CSRF-protected form posts. The existing token-authenticated API remains available.

## Validation

```bash
python manage.py check
python manage.py makemigrations --check --dry-run
python manage.py test
python manage.py evaluate_model --min-macro-f1 0.55
```

Retrain the classifier (optionally including staff-confirmed labels) with `python manage.py train_model --include-feedback --min-macro-f1 0.55`. Load demo data locally with `python manage.py seed_demo` and set `CIVICLENS_DEMO_MODE=true` to show the one-click demo buttons.

GitHub Actions runs these checks for pull requests and pushes to `main`. The OpenAPI schema is available at `/api/schema/`; `/healthz/` checks application and database readiness.

## Known limitations and next steps

- Small hand-written ML corpus: the staff-feedback loop is the route to real labelled data. Add a time-split held-out test set before claiming model quality.
- AI predictions and rule-based priority are advisory; human decisions must remain authoritative.
- Duplicate detection uses character TF-IDF with distance and recency. Sentence embeddings (pgvector) would catch paraphrases with little word overlap.
- The public demo lets anyone act as demo staff. Disable it with `CIVICLENS_DEMO_MODE=false` for any real deployment.
- The map uses browser/network-hosted Esri World Street Map tiles; production traffic may require a contracted tile plan or self-hosting.
- No email/SMS delivery or persistent notification center. Assignment, event history, feedback, and SLA indicators are prototype workflows; SLA targets are hard-coded examples and must be replaced with approved local policy before operational use.
- Uploaded-image serving and database backups need deployment-specific storage/retention policies.
- Add automated browser tests and a formal accessibility review before presenting this as production-ready.

See [docs/SDLC_AND_DEMO.md](docs/SDLC_AND_DEMO.md) for a step-by-step development, GitHub review, Vercel release, and interview demo guide.
