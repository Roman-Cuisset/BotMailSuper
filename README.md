# BotMailSuper

BotMailSuper quickly turns Telegram text, photos, documents, or albums into emails. The project includes the Telegram bot, an administration panel, and a Telegram Mini App.

## Main features

- SMTP sending (SMTPS 465 and STARTTLS 587) with strict TLS verification, timeouts, and SSRF protection for custom servers
- Editable subject, preview, and retry button
- Searchable, paginated contacts, groups, templates, and drafts
- Scheduled sending, atomic daily quotas, VIP features, blacklist, and statistics
- Mini App: composer, contacts, drafts, history, and SMTP account overview
- French, English, and Russian

The former Gmail API integration has been removed. The service uses SMTP only.

## Installation

1. Install Python 3.10 or later (3.12 recommended) and PM2.
2. Create the virtual environment: `python3 -m venv .venv`.
3. Install the dependencies: `.venv/bin/pip install -r requirements.txt`.
4. Copy `secrets.env.example` to `secrets.env`, then fill in the required values.
5. Configure DuckDNS and the Caddy reverse proxy provided in `deploy/`.
6. Start the services: `./start.sh`.

PM2 (`ecosystem.config.js`) starts three processes:

- `bot-telegram`: Telegram bot, scheduled delivery worker, and retention cleanup worker;
- `bot-web`: administration panel on port 5000;
- `bot-miniapp`: local Mini App server on `127.0.0.1:5010`.

The Mini App uses the public HTTPS address defined in `WEBAPP_URL`. In the recommended deployment, Caddy (`deploy/Caddyfile` + `deploy/botmailsuper-proxy.service`) publishes `/botmailsuper/` over HTTPS and automatically renews the TLS certificate. An optional ngrok helper is available in `scripts/public_tunnel.py`.

## Configuration (`secrets.env`)

Key environment variables (see `secrets.env.example`):

- `TELEGRAM_TOKEN`: BotFather token
- `EMAIL_SENDER`, `EMAIL_PASSWORD`, `SMTP_HOST`, `SMTP_PORT` (default `465`), `SMTP_TIMEOUT` (default `30`)
- `SECRET_KEY`, `WEB_SECRET_KEY`: long random secrets for Fernet encryption and Flask sessions
- `ADMIN_PASSWORD` or `ADMIN_PASSWORD_HASH`, `ADMIN_IDS` (comma-separated Telegram IDs)
- `COOKIE_SECURE` (`true` behind HTTPS)
- `APP_TIMEZONE` (default `Europe/Paris`)
- `STORE_HISTORY_CONTENT` (`true` or `false`)
- `WEBAPP_URL`: public HTTPS URL for the Telegram Mini App button

## Administration

Open `/login` on port 5000. On the first startup, `ADMIN_PASSWORD` is automatically converted into a persistent password hash in SQLite (`settings`). Connections are protected by CSRF, security headers, hardened cookies, session expiration, and bounded login-attempt rate limiting. CSV exports neutralize formula injection.

## Tests

```bash
.venv/bin/python -m unittest discover -s . -p "test_*.py" -v
```

All unit and security tests use isolated temporary SQLite databases and mocked SMTP transports; no real emails are sent and the production database is never touched.

## Data, reliability, and security

- Never publish `secrets.env`, the SQLite database (`bot.db`), logs, sessions, or tokens.
- Attachments remain in memory while being sent (20 MB max per file, 25 MB max total) and are not written to disk.
- Logs rotate automatically (10 MB × 5) and mask recipient email addresses.
- History older than 30 days is deleted daily when `AUTO_CLEANUP_ENABLED` is enabled.
- Set `STORE_HISTORY_CONTENT=false` to retain delivery metadata without storing message bodies or attachment names.
- Users can permanently remove all their personal data (contacts, groups, drafts, templates, shortcuts, SMTP accounts, scheduled messages, and history) via `/deletedata` or `DELETE /api/miniapp/account` (confirmation required).
- Delivery requests use atomic SQLite quota reservations (`BEGIN IMMEDIATE`) and idempotency keys. SMTP acceptance is distinguished from final recipient delivery. Permanent SMTP errors (5xx/auth/config) fail immediately without useless retries, while temporary errors on scheduled emails are retried up to three times.
- If a process is interrupted mid-SMTP-handoff, stale in-flight records are marked `uncertain` rather than automatically re-sent, preventing silent duplicate emails.
- Dates entered with `/schedule` use `APP_TIMEZONE`, are stored internally in UTC, and are displayed back in `APP_TIMEZONE`.
