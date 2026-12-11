
import os
import secrets
import sqlite3
from datetime import datetime, timedelta

from app.database import (
    get_connection,
    hash_password,
    verify_password,
)


def register_user(email, password, invite_code=""):
    from dotenv import load_dotenv
    load_dotenv()
    expected = os.environ.get("INVITE_CODE", "")
    if not expected or not secrets.compare_digest(
        (invite_code or "").strip().encode(), expected.encode()
    ):
        return False, "Invalid or missing invite code."

    email = email.strip().lower()

    if not email or "@" not in email:
        return False, "Enter a valid email address."

    if len(password) < 8:
        return False, "Password must contain at least 8 characters."

    password_hash = hash_password(password)

    try:
        with get_connection() as conn:
            conn.execute(
                "INSERT INTO users (email, password_hash) VALUES (?, ?)",
                (email, password_hash),
            )
        return True, "Account created successfully."

    except sqlite3.IntegrityError:
        return False, "An account with this email already exists."


def login_user(email, password):
    email = email.strip().lower()

    with get_connection() as conn:
        user = conn.execute(
            "SELECT id, email, password_hash FROM users WHERE email = ?",
            (email,),
        ).fetchone()

    if not user or not verify_password(password, user["password_hash"]):
        return None

    return {
        "id": user["id"],
        "email": user["email"],
    }


def create_session(user_id):
    token = secrets.token_urlsafe(32)
    expires_at = (
        datetime.utcnow() + timedelta(hours=24)
    ).isoformat()

    with get_connection() as conn:
        conn.execute(
            "INSERT INTO sessions (token, user_id, expires_at) VALUES (?, ?, ?)",
            (token, user_id, expires_at),
        )

    return token


def get_session_user(token):
    if not token:
        return None

    with get_connection() as conn:
        session = conn.execute(
            """
            SELECT users.id, users.email, sessions.expires_at
            FROM sessions
            JOIN users ON users.id = sessions.user_id
            WHERE sessions.token = ?
            """,
            (token,),
        ).fetchone()

        if not session:
            return None

        if datetime.fromisoformat(session["expires_at"]) <= datetime.utcnow():
            conn.execute(
                "DELETE FROM sessions WHERE token = ?",
                (token,),
            )
            return None

        return {
            "id": session["id"],
            "email": session["email"],
        }


def logout_user(token):
    with get_connection() as conn:
        conn.execute(
            "DELETE FROM sessions WHERE token = ?",
            (token,),
        )

