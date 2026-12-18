"""Shared runtime state persisted in SQLite settings."""

from database.db import get_db


def get_maintenance_mode():
    try:
        with get_db() as conn:
            row = conn.execute(
                "SELECT value FROM settings WHERE key = 'maintenance_mode'"
            ).fetchone()
            return bool(row and row["value"] == "1")
    except Exception:
        return False


def set_maintenance_mode(value):
    val_str = "1" if value else "0"
    with get_db() as conn:
        conn.execute(
            "INSERT OR REPLACE INTO settings (key, value) VALUES ('maintenance_mode', ?)",
            (val_str,),
        )
        conn.commit()
