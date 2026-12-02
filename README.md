# AgriConnect

AgriConnect is a Django marketplace and community site for local farmers and buyers. The application uses SQLite at `db.sqlite3` for local development.

## Requirements

- Python 3.10 or newer
- pip

## Install and run (Windows PowerShell)

```powershell
py -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
pip install -r requirements.txt
$env:AGRICONNECT_SECRET_KEY = (python -c "import secrets; print(secrets.token_urlsafe(50))")
python manage.py migrate
python manage.py createsuperuser
python manage.py runserver
```

Open `http://127.0.0.1:8000/`. `createsuperuser` is optional for normal browsing but useful for administration.

The SQLite database and uploaded media are local state and are excluded from Git. A fresh clone gets the schema by running `migrate`, but does not contain the private transferred records or uploaded files. Keep database backups, migration fixtures and uploads in a protected location. Do not commit them.

## Configuration

Local development keeps using the existing `BASE_DIR / 'db.sqlite3'` and `BASE_DIR / 'media'`. Setting `DATABASE_URL` selects PostgreSQL; without it, SQLite is selected only while `AGRICONNECT_DEBUG` is true. Production settings fail closed if PostgreSQL is not configured. Uploaded files use filesystem storage and need no cloud credentials. The existing local SQLite database is not copied, replaced, or migrated by these settings.

Optional mail settings are `AGRICONNECT_EMAIL_HOST_USER`, `AGRICONNECT_GMAIL_APP_PASSWORD`, and `AGRICONNECT_DEFAULT_FROM_EMAIL`. They are not required to run the app; without SMTP credentials Django uses its console email backend.

## Render deployment

Create a Render PostgreSQL database and web service separately in the Render Dashboard; this repository does not provision either resource automatically. Connect the web service to the database using Render's internal database URL as `DATABASE_URL`. The first deploy creates the database schema by applying the existing Django migrations; it does not import records from the local SQLite database.

Set these web-service environment variables in Render:

- `AGRICONNECT_SECRET_KEY`: generate a fresh secret in Render; never reuse or commit it.
- `AGRICONNECT_DEBUG`: `false`.
- `DATABASE_URL`: the internal URL for the Render PostgreSQL database.
- `AGRICONNECT_ALLOWED_HOSTS`: comma-separated custom domain hostnames if using custom domains. Render's `RENDER_EXTERNAL_HOSTNAME` is added automatically.
- `AGRICONNECT_CSRF_TRUSTED_ORIGINS`: optional comma-separated full HTTPS origins for custom domains. The Render service's HTTPS origin is added automatically.

For Render, use build command `bash build.sh`, pre-deploy command `python manage.py migrate --noinput`, and start command `gunicorn AgriConnect.wsgi:application --bind 0.0.0.0:$PORT`. The build script installs `requirements.txt` and collects static files. Keep migrations in the pre-deploy command where your Render plan supports it; pre-deploy commands are available on paid web services. On a plan without pre-deploy support, use build command `bash build.sh && python manage.py migrate --noinput` so the schema is ready before the service starts. Do not put migrations in the start command.

WhiteNoise serves collected static files from `staticfiles/`; the source `static/` directory is retained. Product images, profile pictures, and documents use filesystem storage under `media/`; Django serves those files for this temporary demo. The direct media URL keeps product documents staff-only, while the existing authenticated product-document view retains its access checks. No AWS or other object-storage credentials are required.

Render Free has an ephemeral filesystem. Uploaded media may disappear after a restart, redeploy, or spin-down, so this setup is suitable only for a temporary viva demonstration. Existing local uploads are not copied to Render. Keep the PostgreSQL database for records, and re-upload any demonstration media after files are lost.

## Features

- Account registration, login, logout and password reset.
- Farmer, buyer and staff profiles with communication language and optional phone-sharing preferences.
- Marketplace product listing, detail, creation, editing and deletion, with comma-separated product tags, buyer reviews, search, category filters and remembered display preferences.
- Product image and PDF document uploads, with protected document access.
- Community posts with persistent replies and likes, ownership controls, and safe `@username` links to public profiles.
- Localized interface support for English, Malayalam, Kannada, Tamil, Hindi and Telugu.
- Database support for product tags and product reviews.

## Database and practical SQL

The AgriConnect schema contains Profile, Product, CommunityPost, ProductTag, the Product tags join table, and ProductReview. Django's auth tables provide users and groups. Run `python manage.py migrate` after installing dependencies or when migrations change.

`database_practical.sql` contains SQLite examples for selection, filtering, sorting, distinct values, aggregates, grouping, joins, subqueries and safe DML demonstrations. Its INSERT, UPDATE and DELETE examples operate only on a SQLite temporary table and are rolled back. The script does not target application records. Before adapting any example to modify persistent records, make and verify a fresh copy of the database.

## Checks and tests

```powershell
python manage.py check
python manage.py test
python manage.py showmigrations
```

## Project structure

```text
AgriConnect/              Django project settings and root URLs
agriapp/                  Models, views, forms, admin, tests and migrations
templates/                Django HTML templates
static/                   CSS, JavaScript and static images
media/                    Local uploaded product files (not tracked)
locale/                   Translation catalogs
manage.py                 Django management entry point
requirements.txt           Python dependencies
database_practical.sql    SQLite practical examples
AgriConnect_Database_Report.pdf  Database report with final schema addendum
```

## GitHub publishing

The repository is initialized locally. `db.sqlite3`, uploads, local secrets, private fixtures and backups are ignored. Confirm the report contains no personal details before publishing it.

After GitHub CLI is installed and authenticated, the following commands review and commit locally, create the required public `AgriConnect` repository, and push:

```powershell
gh auth login
git status --short
git add .gitignore README.md AgriConnect_Database_Report.pdf database_practical.sql manage.py requirements.txt AgriConnect agriapp templates static locale
git diff --cached --name-only
git diff --cached
git commit -m "Prepare AgriConnect final submission"
git branch -M main
gh repo create AgriConnect --public --source=. --remote=origin
git push -u origin main
```

Before staging, review `git status` and `git diff --cached`. Do not stage the database, media, private fixture, backups or local secrets.
