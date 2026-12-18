"""
Weekly Report Generator
Generates usage statistics and sends email reports
"""
from datetime import datetime, timedelta, timezone
from email.message import EmailMessage
import html as html_lib
import logging
import os
import smtplib
import ssl
import sys

# Add parent directory to path for imports
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from dotenv import load_dotenv
from database.db import get_db

load_dotenv("secrets.env")
EMAIL_SENDER = os.getenv("EMAIL_SENDER")
EMAIL_PASSWORD = os.getenv("EMAIL_PASSWORD")
ADMIN_EMAIL = os.getenv("ADMIN_EMAIL", EMAIL_SENDER)
SMTP_HOST = os.getenv("SMTP_HOST", "smtp.gmail.com")
SMTP_PORT = int(os.getenv("SMTP_PORT", "465"))
SMTP_TIMEOUT = int(os.getenv("SMTP_TIMEOUT", "30"))

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)


def get_weekly_stats():
    """Get statistics for the past week"""
    now_utc = datetime.now(timezone.utc)
    week_ago = (now_utc - timedelta(days=7)).strftime("%Y-%m-%d")

    with get_db() as conn:
        total_emails = conn.execute(
            "SELECT COUNT(*) FROM history WHERE sent_at >= ?", (week_ago,)
        ).fetchone()[0]
        active_users = conn.execute(
            "SELECT COUNT(DISTINCT user_id) FROM history WHERE sent_at >= ?", (week_ago,)
        ).fetchone()[0]
        vip_emails = conn.execute(
            """
            SELECT COUNT(*) FROM history h
            JOIN users u ON h.user_id = u.user_id
            WHERE h.sent_at >= ? AND u.is_vip = 1
            """,
            (week_ago,),
        ).fetchone()[0]
        top_recipients = conn.execute(
            """
            SELECT to_email, COUNT(*) as count
            FROM history
            WHERE sent_at >= ?
            GROUP BY to_email
            ORDER BY count DESC
            LIMIT 5
            """,
            (week_ago,),
        ).fetchall()
        total_users = conn.execute("SELECT COUNT(*) FROM users").fetchone()[0]
        vip_users = conn.execute("SELECT COUNT(*) FROM users WHERE is_vip = 1").fetchone()[0]

    return {
        "total_emails": total_emails,
        "active_users": active_users,
        "vip_emails": vip_emails,
        "top_recipients": top_recipients,
        "total_users": total_users,
        "vip_users": vip_users,
        "week_start": week_ago,
        "week_end": now_utc.strftime("%Y-%m-%d"),
    }


def generate_report_html(stats):
    """Generate HTML email report"""
    recipients_html = ""
    for recipient, count in stats["top_recipients"]:
        recipients_html += f"<li>{html_lib.escape(str(recipient))}: <b>{int(count)}</b> emails</li>\n"

    if not recipients_html:
        recipients_html = "<li>Aucun destinataire cette semaine</li>"

    return f"""
    <!DOCTYPE html>
    <html>
    <head>
        <style>
            body {{ font-family: Arial, sans-serif; background: #f4f4f4; padding: 20px; }}
            .container {{ max-width: 600px; margin: 0 auto; background: white; padding: 30px; border-radius: 10px; box-shadow: 0 2px 10px rgba(0,0,0,0.1); }}
            h1 {{ color: #0d6efd; border-bottom: 3px solid #0d6efd; padding-bottom: 10px; }}
            .stat-card {{ background: #f8f9fa; padding: 15px; margin: 10px 0; border-radius: 5px; border-left: 4px solid #0d6efd; }}
            .stat-card h3 {{ margin: 0 0 10px 0; color: #333; }}
            .stat-card .number {{ font-size: 32px; font-weight: bold; color: #0d6efd; }}
            ul {{ background: #f8f9fa; padding: 15px 30px; border-radius: 5px; }}
            .footer {{ margin-top: 20px; padding-top: 20px; border-top: 1px solid #ddd; color: #666; font-size: 12px; text-align: center; }}
        </style>
    </head>
    <body>
        <div class="container">
            <h1>📊 Rapport Hebdomadaire - Bot Mail Super</h1>
            <p>Période: <b>{stats['week_start']}</b> au <b>{stats['week_end']}</b></p>

            <div class="stat-card">
                <h3>📧 Emails Envoyés</h3>
                <div class="number">{stats['total_emails']}</div>
            </div>

            <div class="stat-card">
                <h3>👥 Utilisateurs Actifs</h3>
                <div class="number">{stats['active_users']}</div>
                <p style="margin: 5px 0 0 0; color: #666;">Sur {stats['total_users']} utilisateurs totaux</p>
            </div>

            <div class="stat-card">
                <h3>⭐ Activité VIP</h3>
                <div class="number">{stats['vip_emails']}</div>
                <p style="margin: 5px 0 0 0; color: #666;">{stats['vip_users']} utilisateurs VIP</p>
            </div>

            <h3 style="margin-top: 30px;">🎯 Top 5 Destinataires</h3>
            <ul>
                {recipients_html}
            </ul>

            <div class="footer">
                Bot Mail Super - Rapport généré automatiquement<br>
                {datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M:%S UTC')}
            </div>
        </div>
    </body>
    </html>
    """


def send_weekly_report():
    """Generate and send weekly report"""
    try:
        stats = get_weekly_stats()
        html = generate_report_html(stats)
        subject = f"📊 Rapport Hebdomadaire - {stats['week_start']} au {stats['week_end']}"
        text_body = "Rapport hebdomadaire du Bot Mail Super"

        logger.info("📧 Sending weekly report via SMTP...")
        msg = EmailMessage()
        msg["Subject"] = subject
        msg["From"] = EMAIL_SENDER
        msg["To"] = ADMIN_EMAIL

        msg.set_content(text_body, charset="utf-8")
        msg.add_alternative(html, subtype="html", charset="utf-8")

        ssl_context = ssl.create_default_context()
        if SMTP_PORT == 465:
            with smtplib.SMTP_SSL(
                SMTP_HOST, SMTP_PORT, timeout=SMTP_TIMEOUT, context=ssl_context
            ) as smtp:
                smtp.login(EMAIL_SENDER, EMAIL_PASSWORD)
                smtp.send_message(msg)
        else:
            with smtplib.SMTP(SMTP_HOST, SMTP_PORT, timeout=SMTP_TIMEOUT) as smtp:
                smtp.ehlo()
                smtp.starttls(context=ssl_context)
                smtp.ehlo()
                smtp.login(EMAIL_SENDER, EMAIL_PASSWORD)
                smtp.send_message(msg)

        print("✅ Weekly report sent via SMTP")
        return True

    except Exception as e:
        print(f"❌ Error sending weekly report: {e}")
        return False


if __name__ == "__main__":
    print("Generating test report...")
    send_weekly_report()
