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

The current settings use `BASE_DIR / 'db.sqlite3'`. No database password is needed for normal SQLite operation. The legacy `AGRICONNECT_DB_PASSWORD` variable is only for separately authorized MySQL backup tooling and is not used by the current Django database configuration.

Set optional mail configuration in the process environment. Do not put real values in this repository:

- `AGRICONNECT_EMAIL_HOST_USER`
- `AGRICONNECT_GMAIL_APP_PASSWORD`
- `AGRICONNECT_DEFAULT_FROM_EMAIL`

When mail credentials are absent, Django uses the console email backend. Set `AGRICONNECT_SECRET_KEY` in the process environment before running any Django command. The PowerShell command above creates a local development value without saving it in the project. Local development keeps `DEBUG` enabled by default. For an HTTPS deployment, configure `AGRICONNECT_DEBUG=false`, a comma-separated `AGRICONNECT_ALLOWED_HOSTS`, optional `AGRICONNECT_CSRF_TRUSTED_ORIGINS` (full origins including `https://`), and `AGRICONNECT_SECURE_SSL_REDIRECT=true` through the host environment. Secure session and CSRF cookies are enabled when debug is disabled. Run `python manage.py collectstatic`; provide persistent storage for uploaded media on hosts with ephemeral filesystems. Never commit secrets or app passwords.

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
