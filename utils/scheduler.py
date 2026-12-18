"""Crash-safe scheduled delivery worker with explicit uncertain-state handling."""
import asyncio
from datetime import datetime, timedelta, timezone
import json
from types import SimpleNamespace

from database.db import get_db
from utils.delivery import (
    DeliveryLimitError,
    mark_delivery,
    mark_sending,
    recover_stale_sending,
    reserve_delivery,
)
from utils.email_sender import log_action, send_email_detailed_async
from utils.i18n import tr

MAX_ATTEMPTS = 3
RETRY_MINUTES = (1, 5, 20)
STALE_PROCESSING_MINUTES = 15


def recover_stale_scheduled_jobs(max_age_minutes=STALE_PROCESSING_MINUTES):
    """
    Mark stale 'processing' scheduled jobs as 'uncertain' instead of blindly
    re-sending them, because SMTP may have accepted the message right before
    a crash or restart.
    """
    with get_db() as conn:
        conn.execute("BEGIN IMMEDIATE")
        rows = conn.execute(
            """SELECT id, user_id FROM scheduled_emails
               WHERE status = 'processing'
                 AND processing_started_at < datetime('now', ?)""",
            (f"-{int(max_age_minutes)} minutes",),
        ).fetchall()
        if rows:
            conn.execute(
                """UPDATE scheduled_emails
                   SET status = 'uncertain',
                       processing_started_at = NULL,
                       last_error = 'Interrupted during SMTP handoff; acceptance unknown'
                   WHERE status = 'processing'
                     AND processing_started_at < datetime('now', ?)""",
                (f"-{int(max_age_minutes)} minutes",),
            )
        conn.commit()
        return [dict(r) for r in rows]


def claim_due_email():
    with get_db() as conn:
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute(
            """SELECT id, user_id, recipient_email, subject, body, attachments, attempts
               FROM scheduled_emails
               WHERE status = 'pending'
                 AND send_at <= datetime('now')
                 AND (next_retry_at IS NULL OR next_retry_at <= datetime('now'))
               ORDER BY send_at, id LIMIT 1"""
        ).fetchone()
        if not row:
            conn.commit()
            return None
        changed = conn.execute(
            """UPDATE scheduled_emails
               SET status = 'processing', processing_started_at = datetime('now')
               WHERE id = ? AND status = 'pending'""",
            (row["id"],),
        ).rowcount
        conn.commit()
        return dict(row) if changed else None


def finish_job(job_id, success, attempts, error="", permanent=False):
    attempts += 1
    with get_db() as conn:
        if success:
            conn.execute(
                """UPDATE scheduled_emails
                   SET status = 'accepted', sent_at = datetime('now'), attempts = ?,
                       processing_started_at = NULL, last_error = ''
                   WHERE id = ?""",
                (attempts, job_id),
            )
            state = "accepted"
        elif permanent or attempts >= MAX_ATTEMPTS:
            conn.execute(
                """UPDATE scheduled_emails
                   SET status = 'failed', attempts = ?, processing_started_at = NULL,
                       last_error = ?
                   WHERE id = ?""",
                (attempts, str(error or "")[:500], job_id),
            )
            state = "failed"
        else:
            retry_at = datetime.now(timezone.utc) + timedelta(minutes=RETRY_MINUTES[attempts - 1])
            conn.execute(
                """UPDATE scheduled_emails
                   SET status = 'pending', attempts = ?, processing_started_at = NULL,
                       next_retry_at = ?, last_error = ?
                   WHERE id = ?""",
                (attempts, retry_at.strftime("%Y-%m-%d %H:%M:%S"), str(error or "")[:500], job_id),
            )
            state = "retrying"
        conn.commit()
        return state


def _get_user_row(user_id):
    with get_db() as conn:
        row = conn.execute(
            "SELECT username, is_vip, is_blacklisted FROM users WHERE user_id = ?", (user_id,)
        ).fetchone()
        return dict(row) if row else None


async def scheduled_email_worker(bot=None):
    log_action("📅 Scheduler worker started")
    while True:
        try:
            stale_history = await asyncio.to_thread(recover_stale_sending)
            if stale_history:
                log_action(f"⚠️ Marked {stale_history} interrupted delivery row(s) as uncertain")

            stale_jobs = await asyncio.to_thread(recover_stale_scheduled_jobs)
            for stale in stale_jobs:
                log_action(
                    f"⚠️ Scheduled email #{stale['id']} marked uncertain after interruption",
                    stale["user_id"],
                )
                if bot:
                    try:
                        await bot.send_message(
                            stale["user_id"],
                            tr("scheduled_uncertain", str(stale["user_id"])),
                        )
                    except Exception as exc:
                        log_action(f"Scheduler uncertain notification failed: {exc}", stale["user_id"])

            job = await asyncio.to_thread(claim_due_email)
            if not job:
                await asyncio.sleep(30)
                continue

            user = await asyncio.to_thread(_get_user_row, job["user_id"])
            if not user or user["is_blacklisted"]:
                state = await asyncio.to_thread(
                    finish_job, job["id"], False, job["attempts"], "User unavailable or blacklisted", True
                )
                log_action(f"Scheduled email #{job['id']}: {state} (user blocked)", job["user_id"])
                continue

            subject = job["subject"] or "Message via BotMailSuper"
            attachments = json.loads(job["attachments"] or "[]")
            request_key = f"sched:{job['id']}:{job['attempts']}"

            try:
                history_id, prev_status, duplicate = await asyncio.to_thread(
                    reserve_delivery,
                    job["user_id"],
                    job["recipient_email"],
                    subject,
                    job["body"],
                    attachments,
                    request_key,
                )
            except DeliveryLimitError as exc:
                state = await asyncio.to_thread(
                    finish_job, job["id"], False, job["attempts"], str(exc), True
                )
                log_action(f"Scheduled email #{job['id']}: {state} ({exc})", job["user_id"])
                continue

            if duplicate and prev_status in {"accepted", "sent"}:
                await asyncio.to_thread(finish_job, job["id"], True, job["attempts"])
                continue
            if duplicate and prev_status in {"queued", "sending", "uncertain"}:
                with get_db() as conn:
                    conn.execute(
                        "UPDATE scheduled_emails SET status = 'uncertain', processing_started_at = NULL, "
                        "last_error = 'Duplicate/uncertain history state; not resent' WHERE id = ?",
                        (job["id"],),
                    )
                    conn.commit()
                log_action(f"Scheduled email #{job['id']}: skipped resend (history={prev_status})", job["user_id"])
                continue
            if duplicate:
                # Previous attempt failed definitively; allocate a fresh request key for this retry.
                request_key = f"sched:{job['id']}:{job['attempts']}:retry"
                try:
                    history_id, _, _ = await asyncio.to_thread(
                        reserve_delivery,
                        job["user_id"],
                        job["recipient_email"],
                        subject,
                        job["body"],
                        attachments,
                        request_key,
                    )
                except DeliveryLimitError as exc:
                    await asyncio.to_thread(
                        finish_job, job["id"], False, job["attempts"], str(exc), True
                    )
                    continue

            if not await asyncio.to_thread(mark_sending, history_id):
                await asyncio.sleep(5)
                continue

            sender = SimpleNamespace(id=job["user_id"], username=user["username"])
            result = await send_email_detailed_async(
                job["recipient_email"],
                subject,
                job["body"],
                attachments,
                sender_user=sender,
                is_vip=bool(user["is_vip"]),
            )
            await asyncio.to_thread(
                mark_delivery,
                history_id,
                result.accepted,
                result.error if not result.accepted else "",
                result.permanent,
            )
            state = await asyncio.to_thread(
                finish_job,
                job["id"],
                result.accepted,
                job["attempts"],
                result.error if not result.accepted else "",
                result.permanent,
            )
            log_action(f"Scheduled email #{job['id']}: {state}", job["user_id"])
            if bot and state in {"accepted", "sent", "failed"}:
                msg = (
                    tr("scheduled_accepted", str(job["user_id"]))
                    if state in {"accepted", "sent"}
                    else tr("scheduled_failed", str(job["user_id"]))
                )
                try:
                    await bot.send_message(job["user_id"], msg)
                except Exception as exc:
                    log_action(f"Scheduler notification failed: {exc}", job["user_id"])
        except asyncio.CancelledError:
            log_action("📅 Scheduler worker stopped cleanly")
            raise
        except Exception as exc:
            log_action(f"❌ Scheduler error: {exc}")
            await asyncio.sleep(10)
