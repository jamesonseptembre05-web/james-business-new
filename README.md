# JAMES BUSINESS

Official JAMES BUSINESS website built with Flask.

## Application checks

The GitHub Actions workflow runs Python compilation and application smoke tests on pushes to `main` and `prepare/supabase-postgres-migration`, and on pull requests to `main`. On the migration branch it also tests that repeated database initialization preserves existing product prices, custom products, business settings, and seeded product media. The workflow checks startup, database health, upload validation and size limits, and automatic-backup/restore protections.

## Runtime configuration

The application reads these environment variables:

| Variable | Purpose |
| --- | --- |
| `SECRET_KEY` | Flask session and CSRF signing secret. Set a long, random secret in production. |
| `ADMIN_PASSWORD` | Required password for the owner login. Set it privately in the hosting dashboard; never commit it. |
| `DATABASE_PATH` | SQLite database file path. Defaults to `james_business.db` in the application directory. |
| `UPLOAD_FOLDER` | Local upload directory. Defaults to `static/uploads`. |
| `COOKIE_SECURE` | Set to `1` when serving the site over HTTPS. |
| `SUPABASE_URL` | Supabase project URL used by the storage integration. |
| `SUPABASE_SERVICE_ROLE_KEY` | Private server-side Supabase key. Keep it only in protected environment settings; never expose it in browser code or commit it. |
| `SUPABASE_BUCKET` | Supabase Storage bucket name. The code's product-photo fallback name is `james-business-photos`; the upload integration requires all three Supabase variables to be configured. |
| `BACKUP_API_TOKEN` | Optional private token for the automatic-backup endpoint. Use a random token of at least 32 characters. |

Do not put real credentials in this repository, screenshots, or public messages.

## Important deployment and data-persistence warning

The current `render.yaml` declares a **Free** Render web service while also declaring a persistent disk mounted at `/var/data`. Render persistent disks are not available to Free web services. The configured SQLite database path and local upload path therefore must not be treated as durable on a Free instance.

Before accepting real customer orders, choose and verify a supported persistent-storage arrangement:

1. Keep SQLite and local uploads on a Render service plan that supports the declared persistent disk, then confirm the disk is attached at `/var/data`; or
2. Complete and test a proper migration to a managed persistent database and durable object storage.

The application currently uses SQLite directly. Adding a PostgreSQL URL or driver alone is **not** a completed database migration. Preserve and back up existing business data before any migration. Supabase Storage for product images does not, by itself, make the SQLite database persistent.

Do not remove the disk declaration or change hosting plans without first planning data preservation and checking the resulting deployment. The site is not launch-ready for live orders until persistence, backups, and the deployed health endpoint have all been verified.

## Health endpoint

The `/health` endpoint checks that the database connection is available and all required core tables can be queried using SQL shared by SQLite and PostgreSQL. It returns HTTP 200 only when those checks pass; a 503 response means the database is unavailable or not ready. The application itself remains SQLite-only until the full PostgreSQL adapter, backup/restore path, and migration are completed. Do not treat a successful GitHub Actions run as proof that the live Render service is healthy.

## Local development

Install dependencies and start the Flask application with:

```bash
pip install -r requirements.txt
python app.py
```

For production, use the configured Gunicorn start command:

```bash
gunicorn app:app
```

Never use production customer data or production credentials in local tests.
