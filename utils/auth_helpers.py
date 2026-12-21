"""Authentication, password hashing, and User ID generation helpers."""

from functools import wraps
import re
from flask import jsonify, session
from werkzeug.security import check_password_hash, generate_password_hash

MAX_FIRSTNAME_LEN = 14


def hash_password(password: str) -> str:
    """Hash a plaintext password using Werkzeug PBKDF2."""
    return generate_password_hash(password)


def verify_password(password_hash: str, password: str) -> bool:
    """Verify a plaintext password against a stored Werkzeug hash."""
    if not password_hash or not password:
        return False
    return check_password_hash(password_hash, password)


def extract_firstname(fullname: str | None) -> str:
    """Extract a clean, capitalized first name token safe for Firstname_001 IDs."""
    if fullname:
        for token in fullname.strip().split():
            cleaned = re.sub(r"[^A-Za-z0-9]", "", token)[:MAX_FIRSTNAME_LEN]
            if cleaned:
                return cleaned[0].upper() + cleaned[1:]
    return "User"


def format_userid(numeric_id: int, fullname: str | None = None) -> str:
    """Format a sequential numeric user ID as Firstname_001 (e.g., Khushbu_009)."""
    firstname = extract_firstname(fullname)
    return f"{firstname}_{numeric_id:03d}"


def get_next_user_number(cur) -> int:
    """Compute the next sequential numeric suffix from existing users."""
    cur.execute(
        """
        SELECT COALESCE(
            MAX(
                CASE
                    WHEN userid ~ '^[A-Za-z0-9]+_([0-9]+)$'
                    THEN SUBSTRING(userid FROM '_([0-9]+)$')::INT
                    WHEN userid ~ '^USR[0-9]+$'
                    THEN SUBSTRING(userid FROM 4)::INT
                    ELSE id
                END
            ),
            0
        ) AS max_num
        FROM users
        """
    )
    row = cur.fetchone()
    max_num = row["max_num"] if row and row["max_num"] is not None else 0
    return max_num + 1


def generate_next_userid(cur, fullname: str | None = None) -> str:
    """Generate the next unique Firstname_001-style user ID from the users table."""
    next_num = get_next_user_number(cur)
    while True:
        candidate = format_userid(next_num, fullname)
        cur.execute("SELECT id FROM users WHERE userid = %s", (candidate,))
        if not cur.fetchone():
            return candidate
        next_num += 1


def login_required(fn):
    """Ensure the request has an authenticated Flask session."""

    @wraps(fn)
    def wrapper(*args, **kwargs):
        user_id = session.get("id")
        if not user_id:
            return jsonify({"status": "error", "message": "Unauthorized"}), 401
        return fn(*args, **kwargs)

    return wrapper
