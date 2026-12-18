import asyncio
from email import message_from_bytes, policy as email_policy
import hashlib
import hmac
import json
import os
import smtplib
import socket
import sqlite3
import tempfile
import time
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, MagicMock, patch
from urllib.parse import urlencode

import database.db as database
from handlers.support import reply_command, support_command
from mini_app_server import app as mini_app
from utils.crypto import decrypt_password, encrypt_password
from utils.delivery import mark_delivery, mark_sending, recover_stale_sending, reserve_delivery
from utils.email_sender import (
    DeliveryResult,
    sanitize_log_text,
    send_email_detailed,
    validate_smtp_target,
)
from utils.html_sanitizer import sanitize_email_html
from utils.html_templates import apply_template, is_html
from utils.scheduler import claim_due_email, finish_job, recover_stale_scheduled_jobs
from utils.state import get_maintenance_mode, set_maintenance_mode
from web_admin import _csv_safe_cell, app as admin_app, login_attempts


def _signed_init_data(token, user):
    values = {
        "auth_date": str(int(time.time())),
        "query_id": "test-query",
        "user": json.dumps(user, separators=(",", ":")),
    }
    check = "\n".join(f"{k}={values[k]}" for k in sorted(values))
    secret = hmac.new(b"WebAppData", token.encode(), hashlib.sha256).digest()
    values["hash"] = hmac.new(secret, check.encode(), hashlib.sha256).hexdigest()
    return urlencode(values)


class HardeningAndReliabilityTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.old_db = database.DB_FILE
        database.DB_FILE = os.path.join(self.temp.name, "test.db")
        database.init_db()
        self.token = os.environ.get("TELEGRAM_TOKEN", "test-token")

    def tearDown(self):
        database.DB_FILE = self.old_db
        self.temp.cleanup()

    # --- SSRF & SMTP Reliability ---

    def test_ssrf_blocks_private_and_loopback_smtp_targets(self):
        with self.assertRaises(ValueError):
            validate_smtp_target("localhost", 465)
        with self.assertRaises(ValueError):
            validate_smtp_target("127.0.0.1", 465)
        with self.assertRaises(ValueError):
            validate_smtp_target("::1", 465)
        with self.assertRaises(ValueError):
            validate_smtp_target("169.254.169.254", 465)
        with self.assertRaises(ValueError):
            validate_smtp_target("10.0.0.1", 587)
        with self.assertRaises(ValueError):
            validate_smtp_target("smtp.example.com", 22)
        # IPv4-mapped IPv6 loopback must also be rejected
        with patch(
            "utils.email_sender.socket.getaddrinfo",
            return_value=[(socket.AF_INET6, socket.SOCK_STREAM, 6, "", ("::ffff:127.0.0.1", 587, 0, 0))],
        ):
            with self.assertRaises(ValueError):
                validate_smtp_target("rebind.example.com", 587)
        # Valid public IPv4 returns pinned IP to prevent DNS rebinding TOCTOU
        with patch(
            "utils.email_sender.socket.getaddrinfo",
            return_value=[(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 587))],
        ):
            self.assertEqual(
                validate_smtp_target("smtp.example.com", 587),
                ("smtp.example.com", 587, "93.184.216.34"),
            )
        # Valid public IPv6 returns pinned IPv6
        with patch(
            "utils.email_sender.socket.getaddrinfo",
            return_value=[(socket.AF_INET6, socket.SOCK_STREAM, 6, "", ("2606:2800:220:1:248:1893:25c8:1946", 465, 0, 0))],
        ):
            self.assertEqual(
                validate_smtp_target("smtp6.example.com", 465),
                ("smtp6.example.com", 465, "2606:2800:220:1:248:1893:25c8:1946"),
            )

    def test_locales_en_fr_ru_key_parity_and_new_keys(self):
        loaded = {}
        for lang in ("en", "fr", "ru"):
            with open(f"locales/{lang}.json", encoding="utf-8") as f:
                loaded[lang] = json.load(f)
        self.assertEqual(set(loaded["en"].keys()), set(loaded["fr"].keys()))
        self.assertEqual(set(loaded["en"].keys()), set(loaded["ru"].keys()))
        for key in ("scheduled_accepted", "scheduled_failed", "scheduled_uncertain", "delivery_already_handled"):
            for lang in ("en", "fr", "ru"):
                self.assertTrue(loaded[lang][key].strip())

    def test_smtp_starttls_and_smtps_use_timeout_and_tls_context(self):
        sent_messages = []

        class FakeSMTP:
            def __init__(self, host, port, timeout=None, context=None):
                self.host = host
                self.port = port
                self.timeout = timeout
                self.context = context
                self.starttls_called = False

            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

            def ehlo(self):
                pass

            def starttls(self, context=None):
                self.starttls_called = True
                self.context = context

            def login(self, user, pwd):
                pass

            def send_message(self, msg):
                sent_messages.append((self.port, self.timeout, self.context, self.starttls_called, msg))

        with patch("utils.email_sender.EMAIL_SENDER", "bot@example.com"), \
             patch("utils.email_sender.EMAIL_PASSWORD", "secret"), \
             patch("utils.email_sender.SMTP_HOST", "smtp.example.com"), \
             patch("utils.email_sender.SMTP_PORT", 587), \
             patch("utils.email_sender.smtplib.SMTP", FakeSMTP):
            res = send_email_detailed(
                "alice@example.com",
                "Sujet éàü\r\nInjected: bad",
                "Bonjour le monde 🌍",
                [("note.txt", b"hello")],
            )
        self.assertTrue(res.accepted)
        self.assertEqual(len(sent_messages), 1)
        port, timeout, ctx, starttls_called, msg = sent_messages[0]
        self.assertEqual(port, 587)
        self.assertGreater(timeout, 0)
        self.assertIsNotNone(ctx)
        self.assertTrue(starttls_called)
        self.assertNotIn("\n", msg["Subject"])
        self.assertNotIn("\r", msg["Subject"])
        parsed = message_from_bytes(msg.as_bytes(), policy=email_policy.default)
        plain_part = parsed.get_body(preferencelist=("plain",))
        self.assertIn("Bonjour le monde", plain_part.get_content())

    def test_smtp_error_classification_permanent_vs_temporary(self):
        with patch("utils.email_sender.EMAIL_SENDER", "bot@example.com"), \
             patch("utils.email_sender.EMAIL_PASSWORD", "secret"), \
             patch("utils.email_sender._send_via_smtp", side_effect=smtplib.SMTPAuthenticationError(535, b"Bad credentials")):
            res = send_email_detailed("alice@example.com", "Test", "Body", [])
        self.assertFalse(res.accepted)
        self.assertTrue(res.permanent)

        with patch("utils.email_sender.EMAIL_SENDER", "bot@example.com"), \
             patch("utils.email_sender.EMAIL_PASSWORD", "secret"), \
             patch("utils.email_sender._send_via_smtp", side_effect=TimeoutError("timed out")):
            res = send_email_detailed("alice@example.com", "Test", "Body", [])
        self.assertFalse(res.accepted)
        self.assertFalse(res.permanent)

    def test_log_sanitization_masks_emails(self):
        cleaned = sanitize_log_text("Recipient <secret.user@company.org> refused")
        self.assertNotIn("secret.user", cleaned)
        self.assertIn("recipient@company.org", cleaned)

    # --- Uncertain State & Scheduler ---

    def test_stale_sending_marked_uncertain_not_resent(self):
        with database.get_db() as conn:
            conn.execute("INSERT INTO users(user_id, quota) VALUES(1, 10)")
            conn.commit()
        hid, _, _ = reserve_delivery(1, "a@example.com", "Sub", "Body", request_key="k1")
        self.assertTrue(mark_sending(hid))
        with database.get_db() as conn:
            conn.execute("UPDATE history SET updated_at = datetime('now', '-20 minutes') WHERE id = ?", (hid,))
            conn.commit()
        count = recover_stale_sending(max_age_minutes=15)
        self.assertEqual(count, 1)
        with database.get_db() as conn:
            row = conn.execute("SELECT status FROM history WHERE id = ?", (hid,)).fetchone()
        self.assertEqual(row["status"], "uncertain")

    def test_stale_scheduled_job_marked_uncertain_and_permanent_fails_immediately(self):
        with database.get_db() as conn:
            conn.execute("INSERT INTO users(user_id, is_vip) VALUES(1, 1)")
            conn.execute(
                "INSERT INTO scheduled_emails(user_id, recipient_email, body, send_at, status, processing_started_at) "
                "VALUES(1, 'a@example.com', 'hi', datetime('now','-30 minutes'), 'processing', datetime('now','-20 minutes'))"
            )
            conn.execute(
                "INSERT INTO scheduled_emails(user_id, recipient_email, body, send_at) "
                "VALUES(1, 'b@example.com', 'hi', datetime('now','-1 minute'))"
            )
            conn.commit()
        recovered = recover_stale_scheduled_jobs(max_age_minutes=15)
        self.assertEqual(len(recovered), 1)
        job = claim_due_email()
        self.assertIsNotNone(job)
        self.assertEqual(job["recipient_email"], "b@example.com")
        state = finish_job(job["id"], False, 0, "550 User unknown", permanent=True)
        self.assertEqual(state, "failed")

    # --- Full Account Deletion & User Isolation ---

    def test_full_account_deletion_with_all_foreign_key_tables(self):
        with database.get_db() as conn:
            conn.execute("INSERT INTO users(user_id, username, is_vip) VALUES(100, 'alice', 1)")
            conn.execute("INSERT INTO users(user_id, username) VALUES(200, 'bob')")
            conn.execute("INSERT INTO contacts(user_id, name, email) VALUES(100, 'c1', 'c1@example.com')")
            cid = conn.execute("SELECT id FROM contacts WHERE user_id=100").fetchone()["id"]
            conn.execute("INSERT INTO contact_groups(user_id, group_name) VALUES(100, 'g1')")
            gid = conn.execute("SELECT id FROM contact_groups WHERE user_id=100").fetchone()["id"]
            conn.execute("INSERT INTO group_members(group_id, contact_id) VALUES(?, ?)", (gid, cid))
            conn.execute("INSERT INTO templates(user_id, name, subject, body) VALUES(100, 't1', 's', 'b')")
            conn.execute("INSERT INTO drafts(user_id, name, body) VALUES(100, 'd1', 'b')")
            conn.execute("INSERT INTO quick_shortcuts(user_id, slot_id, draft_name) VALUES(100, 1, 'd1')")
            conn.execute("INSERT INTO user_emails(user_id, email_address, label) VALUES(100, 'a@ex.com', 'smtp.ex.com:465')")
            conn.execute("INSERT INTO history(user_id, to_email, status) VALUES(100, 'x@ex.com', 'accepted')")
            conn.execute(
                "INSERT INTO scheduled_emails(user_id, recipient_email, body, send_at) "
                "VALUES(100, 'x@ex.com', 'hi', datetime('now','+1 hour'))"
            )
            conn.execute("INSERT INTO contacts(user_id, name, email) VALUES(200, 'bobc', 'b@example.com')")
            conn.commit()

        client = mini_app.test_client()
        alice_headers = {"Authorization": f"tma {_signed_init_data(self.token, {'id': 100, 'username': 'alice'})}"}
        resp = client.delete("/api/miniapp/account", json={"confirmation": "DELETE"}, headers=alice_headers)
        self.assertEqual(resp.status_code, 200)

        with database.get_db() as conn:
            self.assertIsNone(conn.execute("SELECT 1 FROM users WHERE user_id=100").fetchone())
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM contacts WHERE user_id=100").fetchone()[0], 0)
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM contacts WHERE user_id=200").fetchone()[0], 1)

    def test_miniapp_user_isolation_and_failed_idempotency_not_200(self):
        client = mini_app.test_client()
        h1 = {"Authorization": f"tma {_signed_init_data(self.token, {'id': 101, 'username': 'u1'})}"}
        h2 = {"Authorization": f"tma {_signed_init_data(self.token, {'id': 102, 'username': 'u2'})}"}

        r = client.post("/api/miniapp/contacts", json={"name": "Secret", "email": "s@example.com"}, headers=h1)
        self.assertEqual(r.status_code, 201)
        cid = r.get_json()["contact"]["id"]

        # User 2 cannot update or delete User 1's contact
        self.assertEqual(
            client.put(f"/api/miniapp/contacts/{cid}", json={"name": "Hack", "email": "h@example.com"}, headers=h2).status_code,
            404,
        )
        self.assertEqual(client.delete(f"/api/miniapp/contacts/{cid}", headers=h2).status_code, 404)

        # Failed send with Idempotency-Key must return 502 even on duplicate replay
        with patch("mini_app._domain_resolves", return_value=True), \
             patch("mini_app.send_email", return_value=False):
            r1 = client.post(
                "/api/miniapp/send",
                data={"recipients": "a@example.com, a@example.com", "subject": "Hi", "body": "Test"},
                headers={**h1, "Idempotency-Key": "fail-key-1"},
            )
            self.assertEqual(r1.status_code, 502)
            # Deduplicated to 1 recipient
            self.assertEqual(len(r1.get_json()["results"]), 1)
            r2 = client.post(
                "/api/miniapp/send",
                data={"recipients": "a@example.com", "subject": "Hi", "body": "Test"},
                headers={**h1, "Idempotency-Key": "fail-key-1"},
            )
            self.assertEqual(r2.status_code, 502)

    def test_maintenance_mode_persists_and_blocks_miniapp_send(self):
        set_maintenance_mode(True)
        self.assertTrue(get_maintenance_mode())
        client = mini_app.test_client()
        h = {"Authorization": f"tma {_signed_init_data(self.token, {'id': 555555, 'username': 'regular'})}"}
        r = client.post("/api/miniapp/send", data={"recipients": "a@example.com", "body": "hi"}, headers=h)
        self.assertEqual(r.status_code, 503)
        set_maintenance_mode(False)
        self.assertFalse(get_maintenance_mode())

    # --- Security & Sanitization ---

    def test_html_sanitizer_blocks_obfuscated_javascript_and_protocol_relative(self):
        clean = sanitize_email_html(
            '<a href="  javascript:alert(1)">a</a>'
            '<a href="\tjavascript:alert(2)">b</a>'
            '<a href="//evil.example/x">c</a>'
            '<a href="https://example.com">ok</a>'
        )
        self.assertEqual(clean, '<a>a</a><a>b</a><a>c</a><a href="https://example.com">ok</a>')

    def test_is_html_does_not_misclassify_plain_text_angle_brackets(self):
        self.assertFalse(is_html("Price: 5 < 10 and 20 > 15"))
        self.assertFalse(is_html("Contact John <john@example.com>"))
        self.assertTrue(is_html("<p>Hello <b>world</b></p>"))
        rendered = apply_template("Hello", "minimal", title="<script>x</script>", footer="<b>f</b>")
        self.assertNotIn("<script>x</script>", rendered)
        self.assertIn("&lt;script&gt;x&lt;/script&gt;", rendered)

    def test_admin_security_headers_and_csv_injection_neutralization(self):
        login_attempts.clear()
        client = admin_app.test_client()
        resp = client.get("/login")
        self.assertEqual(resp.headers.get("X-Frame-Options"), "DENY")
        self.assertEqual(resp.headers.get("X-Content-Type-Options"), "nosniff")
        self.assertIn("frame-ancestors 'none'", resp.headers.get("Content-Security-Policy", ""))

        self.assertEqual(_csv_safe_cell("=CMD|' /C calc'!A0"), "'=CMD|' /C calc'!A0")
        self.assertEqual(_csv_safe_cell("+1+1"), "'+1+1")
        self.assertEqual(_csv_safe_cell("-2+3"), "'-2+3")
        self.assertEqual(_csv_safe_cell("@SUM(1,2)"), "'@SUM(1,2)")
        self.assertEqual(_csv_safe_cell("normal note"), "normal note")

    def test_support_command_escapes_html(self):
        update = MagicMock()
        update.effective_user.id = 42
        update.effective_user.username = "bad<user>"
        update.message.reply_text = AsyncMock()
        context = MagicMock()
        context.args = ["<script>alert(1)</script>", "&", "<b>hi</b>"]
        context.bot.send_message = AsyncMock()

        with patch("handlers.support.ADMIN_IDS", {999}):
            asyncio.run(support_command(update, context))
        sent_text = context.bot.send_message.call_args.kwargs["text"]
        self.assertIn("&lt;script&gt;alert(1)&lt;/script&gt;", sent_text)
        self.assertIn("bad&lt;user&gt;", sent_text)

    def test_crypto_roundtrip_with_cache(self):
        with patch.dict(os.environ, {"SECRET_KEY": "test-secret-key-for-unit-tests"}):
            enc = encrypt_password("my-smtp-pass-éà!")
            self.assertNotEqual(enc, "my-smtp-pass-éà!")
            self.assertEqual(decrypt_password(enc), "my-smtp-pass-éà!")

    def test_legacy_database_migration_preserves_data(self):
        legacy_path = os.path.join(self.temp.name, "legacy.db")
        conn = sqlite3.connect(legacy_path)
        conn.execute("CREATE TABLE users (user_id INTEGER PRIMARY KEY, username TEXT)")
        conn.execute("INSERT INTO users(user_id, username) VALUES (7, 'legacy_user')")
        conn.execute("CREATE TABLE history (id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER, to_email TEXT, sent_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP, details TEXT)")
        conn.execute("INSERT INTO history(user_id, to_email, details) VALUES (7, 'old@example.com', 'ok')")
        conn.commit()
        conn.close()

        database.DB_FILE = legacy_path
        database.init_db()
        with database.get_db() as c:
            u = c.execute("SELECT username, signature FROM users WHERE user_id = 7").fetchone()
            h = c.execute("SELECT to_email, status, request_key FROM history WHERE user_id = 7").fetchone()
            versions = {r[0] for r in c.execute("SELECT version FROM schema_migrations").fetchall()}
        self.assertEqual(u["username"], "legacy_user")
        self.assertEqual(u["signature"], "")
        self.assertEqual(h["to_email"], "old@example.com")
        self.assertEqual(h["status"], "sent")
        self.assertIn(4, versions)


if __name__ == "__main__":
    unittest.main()
