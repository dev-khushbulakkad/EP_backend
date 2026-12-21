"""Authentication and profile management routes (/api/auth/*)."""

import logging
from flask import Blueprint, jsonify, request, session

from db.connection import get_db
from utils.auth_helpers import (
    format_userid,
    generate_next_userid,
    get_next_user_number,
    hash_password,
    login_required,
    verify_password,
)
from utils.http_helpers import server_error

logger = logging.getLogger(__name__)
auth_bp = Blueprint("auth", __name__, url_prefix="/api/auth")

DEFAULT_AVATAR = "/avatars/avatar-01.png"
APPROVED_AVATARS = {f"/avatars/avatar-{i:02d}.png" for i in range(1, 21)}


def _normalize_avatar(path: str | None) -> str:
    """Ensure legacy .svg/.img avatar paths map cleanly to .png files."""
    if not path:
        return DEFAULT_AVATAR
    if path.startswith("/avatars/") and (path.endswith(".svg") or path.endswith(".img")):
        return f"{path.rsplit('.', 1)[0]}.png"
    return path


def _serialize_user(row: dict) -> dict:
    """Return safe public user fields without password hash."""
    return {
        "id": row["id"],
        "userid": row["userid"],
        "fullname": row["fullname"],
        "profile_pic": _normalize_avatar(row.get("profile_pic")),
    }


@auth_bp.get("/next-userid")
def next_userid():
    """Return the next auto-generated Firstname_001 user ID and numeric suffix."""
    fullname = (request.args.get("fullname") or "").strip()
    conn = get_db()
    try:
        with conn.cursor() as cur:
            next_num = get_next_user_number(cur)
            userid = generate_next_userid(cur, fullname) if fullname else format_userid(next_num)
        return (
            jsonify(
                {
                    "status": "success",
                    "number": next_num,
                    "suffix": f"{next_num:03d}",
                    "userid": userid,
                }
            ),
            200,
        )
    except Exception as exc:
        return server_error(logger, "auth_route", exc)
    finally:
        conn.close()


@auth_bp.post("/register")
def register():
    """Register a new student/user account."""
    data = request.get_json(silent=True) or {}
    fullname = (data.get("fullname") or "").strip()
    password = data.get("password") or ""
    requested_userid = (data.get("userid") or "").strip()
    auto_generate = bool(data.get("auto_generate"))
    profile_pic = (data.get("profile_pic") or DEFAULT_AVATAR).strip()

    if not fullname or not password:
        return (
            jsonify({"status": "error", "message": "Full Name and Password are required."}),
            400,
        )
    if len(password) < 6:
        return (
            jsonify({"status": "error", "message": "Password must be at least 6 characters long."}),
            400,
        )
    if profile_pic not in APPROVED_AVATARS:
        return jsonify({"status": "error", "message": "Invalid avatar selection."}), 400

    conn = get_db()
    try:
        with conn.cursor() as cur:
            if requested_userid and not auto_generate:
                cur.execute("SELECT id FROM users WHERE userid = %s", (requested_userid,))
                if cur.fetchone():
                    return (
                        jsonify({"status": "error", "message": "User ID already exists."}),
                        409,
                    )
                userid = requested_userid
            else:
                userid = generate_next_userid(cur, fullname)

            password_hash = hash_password(password)
            cur.execute(
                """
                INSERT INTO users (userid, fullname, password, profile_pic)
                VALUES (%s, %s, %s, %s)
                RETURNING id, userid, fullname, profile_pic
                """,
                (userid, fullname, password_hash, profile_pic),
            )
            created_user = cur.fetchone()
        conn.commit()
        return (
            jsonify(
                {
                    "status": "success",
                    "message": "Registration successful! Please log in.",
                    "user": _serialize_user(created_user),
                }
            ),
            201,
        )
    except Exception as exc:
        conn.rollback()
        return server_error(logger, "auth_write_route", exc)
    finally:
        conn.close()


@auth_bp.post("/login")
def login():
    """Authenticate a user by User ID and password."""
    data = request.get_json(silent=True) or {}
    userid = (data.get("userid") or "").strip()
    password = data.get("password") or ""

    if not userid or not password:
        return (
            jsonify({"status": "error", "message": "User ID and Password are required."}),
            400,
        )

    conn = get_db()
    try:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT id, userid, fullname, password, profile_pic FROM users WHERE userid = %s",
                (userid,),
            )
            user = cur.fetchone()

        if not user or not verify_password(user["password"], password):
            return (
                jsonify({"status": "error", "message": "Invalid User ID or password."}),
                401,
            )

        session.clear()
        session["id"] = user["id"]
        session["userid"] = user["userid"]
        session["fullname"] = user["fullname"]
        session["profile_pic"] = user.get("profile_pic") or DEFAULT_AVATAR

        return jsonify({"status": "success", "user": _serialize_user(user)}), 200
    except Exception as exc:
        return server_error(logger, "auth_route", exc)
    finally:
        conn.close()


@auth_bp.post("/logout")
def logout():
    """Clear the current user session."""
    session.clear()
    return jsonify({"status": "success", "message": "Logged out successfully."}), 200


@auth_bp.get("/session")
def get_session():
    """Check session status without throwing 401 on initial unauthenticated page load."""
    user_id = session.get("id")
    if not user_id:
        return jsonify({"status": "success", "authenticated": False, "user": None}), 200

    conn = get_db()
    try:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT id, userid, fullname, profile_pic FROM users WHERE id = %s",
                (user_id,),
            )
            user = cur.fetchone()

        if not user:
            session.clear()
            return jsonify({"status": "success", "authenticated": False, "user": None}), 200

        return (
            jsonify({"status": "success", "authenticated": True, "user": _serialize_user(user)}),
            200,
        )
    except Exception as exc:
        return server_error(logger, "auth_route", exc)
    finally:
        conn.close()


@auth_bp.get("/me")
@login_required
def get_me():
    """Return the currently authenticated user's profile."""
    user_id = session.get("id")
    conn = get_db()
    try:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT id, userid, fullname, profile_pic FROM users WHERE id = %s",
                (user_id,),
            )
            user = cur.fetchone()

        if not user:
            session.clear()
            return jsonify({"status": "error", "message": "User not found."}), 404

        return jsonify({"status": "success", "user": _serialize_user(user)}), 200
    except Exception as exc:
        return server_error(logger, "auth_route", exc)
    finally:
        conn.close()


@auth_bp.put("/profile")
@login_required
def update_profile():
    """Update authenticated user's full name, avatar, and optional new password."""
    user_id = session.get("id")
    data = request.get_json(silent=True) or {}
    fullname = (data.get("fullname") or "").strip()
    new_password = data.get("password") or ""
    profile_pic = (data.get("profile_pic") or "").strip()

    if not fullname:
        return jsonify({"status": "error", "message": "Full Name is required."}), 400
    if new_password and len(new_password) < 6:
        return (
            jsonify({"status": "error", "message": "New password must be at least 6 characters long."}),
            400,
        )
    if profile_pic and profile_pic not in APPROVED_AVATARS:
        return jsonify({"status": "error", "message": "Invalid avatar selection."}), 400

    set_clauses = ["fullname = %s"]
    params: list = [fullname]
    if new_password:
        set_clauses.append("password = %s")
        params.append(hash_password(new_password))
    if profile_pic:
        set_clauses.append("profile_pic = %s")
        params.append(profile_pic)
    params.append(user_id)

    conn = get_db()
    try:
        with conn.cursor() as cur:
            cur.execute(
                f"""
                UPDATE users
                SET {", ".join(set_clauses)}
                WHERE id = %s
                RETURNING id, userid, fullname, profile_pic
                """,
                tuple(params),
            )
            updated = cur.fetchone()

        if not updated:
            return jsonify({"status": "error", "message": "User not found."}), 404

        conn.commit()
        session["fullname"] = updated["fullname"]
        session["profile_pic"] = updated.get("profile_pic") or DEFAULT_AVATAR

        return (
            jsonify(
                {
                    "status": "success",
                    "message": "Profile updated successfully.",
                    "user": _serialize_user(updated),
                }
            ),
            200,
        )
    except Exception as exc:
        conn.rollback()
        return server_error(logger, "auth_write_route", exc)
    finally:
        conn.close()
