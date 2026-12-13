JAMES BUSINESS — v1 starter

LOCAL:
1) Python 3.11+
2) pip install -r requirements.txt
3) Set environment variables SECRET_KEY and ADMIN_PASSWORD
4) python app.py

RENDER:
- Build: pip install -r requirements.txt
- Start: gunicorn app:app
- Set SECRET_KEY to a long random secret.
- Set ADMIN_PASSWORD to a strong unique password.
- Configure persistent disk mounted at /var/data and DATABASE_PATH=/var/data/james_business.db.
- For uploaded product photos to persist, set UPLOAD_FOLDER to a persistent directory such as /var/data/uploads and ensure it exists.
- COOKIE_SECURE=1 after HTTPS is active.
- Never commit real passwords or API keys to GitHub.

IMPORTANT SECURITY / FEATURE NOTES:
- This starter includes admin login, CSRF protection, rate limits, secure password comparison, security headers, product management, visibility toggle, order intake/status, and editable business payment/contact settings.
- Payment references are manually checked by the business; no payment gateway API is connected.
- Email/phone password recovery, two-factor authentication, cloud image storage, automated backup scheduling, customer accounts, shopping cart, reviews, coupons, and full audit log still require additional configuration/development.
- Before public launch, configure persistent storage for BOTH SQLite database and uploaded images, use a verified email sender for recovery, set COOKIE_SECURE=1, change the admin password, and test all flows.
- Seed product "Moulin Modèl 180" is 65,000 GDS. Verify the displayed price before accepting orders.
