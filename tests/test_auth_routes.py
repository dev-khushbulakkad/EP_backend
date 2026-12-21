"""Tests for authentication and profile routes (/api/auth/*)."""

import sys
from pathlib import Path
import pytest

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app import create_app
import routes.auth_routes as auth_routes_module


class FakeCursor:
    """Minimal in-memory cursor simulating users table operations."""

    def __init__(self, store: dict):
        self.store = store
        self._result = None

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        return False

    def execute(self, query: str, params=()):
        q = " ".join(query.split())
        users = self.store["users"]

        if "SELECT COALESCE(" in q and "FROM users" in q:
            nums = []
            for u in users:
                uid = u["userid"]
                if "_" in uid and uid.rsplit("_", 1)[1].isdigit():
                    nums.append(int(uid.rsplit("_", 1)[1]))
                elif uid.startswith("USR") and uid[3:].isdigit():
                    nums.append(int(uid[3:]))
                else:
                    nums.append(u["id"])
            self._result = {"max_num": max(nums, default=0)}
        elif q.startswith("SELECT id FROM users WHERE userid ="):
            userid = params[0]
            match = next((u for u in users if u["userid"] == userid), None)
            self._result = {"id": match["id"]} if match else None
        elif q.startswith("INSERT INTO users"):
            userid, fullname, password_hash, profile_pic = params
            new_id = len(users) + 1
            record = {
                "id": new_id,
                "userid": userid,
                "fullname": fullname,
                "password": password_hash,
                "profile_pic": profile_pic,
            }
            users.append(record)
            self._result = {
                "id": new_id,
                "userid": userid,
                "fullname": fullname,
                "profile_pic": profile_pic,
            }
        elif "FROM users WHERE userid =" in q:
            userid = params[0]
            self._result = next((u.copy() for u in users if u["userid"] == userid), None)
        elif "FROM users WHERE id =" in q:
            uid = params[0]
            match = next((u for u in users if u["id"] == uid), None)
            self._result = (
                {
                    "id": match["id"],
                    "userid": match["userid"],
                    "fullname": match["fullname"],
                    "profile_pic": match["profile_pic"],
                }
                if match
                else None
            )
        elif q.startswith("UPDATE users SET"):
            uid = params[-1]
            match = next((u for u in users if u["id"] == uid), None)
            if not match:
                self._result = None
                return
            set_segment = q.split("SET ")[1].split(" WHERE ")[0]
            columns = [part.split("=")[0].strip() for part in set_segment.split(",")]
            for col, val in zip(columns, params[:-1]):
                match[col] = val
            self._result = {
                "id": match["id"],
                "userid": match["userid"],
                "fullname": match["fullname"],
                "profile_pic": match["profile_pic"],
            }

    def fetchone(self):
        return self._result


class FakeConnection:
    """Minimal in-memory connection wrapper."""

    def __init__(self, store: dict):
        self.store = store

    def cursor(self):
        return FakeCursor(self.store)

    def commit(self):
        pass

    def rollback(self):
        pass

    def close(self):
        pass


@pytest.fixture
def client(monkeypatch):
    store = {"users": []}
    monkeypatch.setattr(auth_routes_module, "get_db", lambda: FakeConnection(store))
    app = create_app({"TESTING": True, "SECRET_KEY": "test-secret"})
    with app.test_client() as test_client:
        yield test_client


def test_auth_lifecycle(client):
    # 1. Auto-generate next userid (with and without fullname)
    res = client.get("/api/auth/next-userid")
    assert res.status_code == 200
    assert res.get_json()["suffix"] == "001"
    assert res.get_json()["userid"] == "User_001"

    res_named = client.get("/api/auth/next-userid?fullname=Anand+Patel")
    assert res_named.status_code == 200
    assert res_named.get_json()["userid"] == "Anand_001"

    # 2. Register with auto-generated Firstname_001 userid
    res = client.post(
        "/api/auth/register",
        json={
            "fullname": "Anand Patel",
            "password": "pass1234",
            "profile_pic": "/avatars/avatar-04.png",
            "auto_generate": True,
        },
    )
    assert res.status_code == 201
    assert res.get_json()["user"]["userid"] == "Anand_001"
    assert res.get_json()["message"] == "Registration successful! Please log in."

    # 3. Explicit duplicate registration fails with 409
    dup = client.post(
        "/api/auth/register",
        json={"userid": "Anand_001", "fullname": "Other", "password": "pass1234"},
    )
    assert dup.status_code == 409

    # 4. Next userid increments and formats Firstname_002
    res_next = client.get("/api/auth/next-userid?fullname=Khushbu+Sharma")
    assert res_next.get_json()["suffix"] == "002"
    assert res_next.get_json()["userid"] == "Khushbu_002"

    # 5. Unauthenticated /session returns 200 (authenticated=False) and /me returns 401
    sess_unauth = client.get("/api/auth/session")
    assert sess_unauth.status_code == 200
    assert sess_unauth.get_json()["authenticated"] is False
    assert client.get("/api/auth/me").status_code == 401

    # 6. Wrong password rejected
    bad_login = client.post(
        "/api/auth/login", json={"userid": "Anand_001", "password": "wrong"}
    )
    assert bad_login.status_code == 401

    # 7. Valid login + /me
    login_res = client.post(
        "/api/auth/login", json={"userid": "Anand_001", "password": "pass1234"}
    )
    assert login_res.status_code == 200
    assert login_res.get_json()["user"]["fullname"] == "Anand Patel"

    me_res = client.get("/api/auth/me")
    assert me_res.status_code == 200
    assert me_res.get_json()["user"]["profile_pic"] == "/avatars/avatar-04.png"

    # 8. Update profile (fullname + avatar, keep password)
    upd = client.put(
        "/api/auth/profile",
        json={"fullname": "Anand K. Patel", "profile_pic": "/avatars/avatar-07.png"},
    )
    assert upd.status_code == 200
    assert upd.get_json()["user"]["fullname"] == "Anand K. Patel"
    assert upd.get_json()["user"]["profile_pic"] == "/avatars/avatar-07.png"

    # 9. Update password and verify login with new password
    upd_pw = client.put(
        "/api/auth/profile",
        json={"fullname": "Anand K. Patel", "password": "newpass99"},
    )
    assert upd_pw.status_code == 200

    assert client.post("/api/auth/logout").status_code == 200
    assert client.get("/api/auth/me").status_code == 401

    new_login = client.post(
        "/api/auth/login", json={"userid": "Anand_001", "password": "newpass99"}
    )
    assert new_login.status_code == 200


def test_userid_padding_and_collision_example(client):
    # Simulate 8 existing users so the next user gets _009 (e.g., Khushbu_009)
    res_seed = client.post(
        "/api/auth/register",
        json={"userid": "Student_008", "fullname": "Seed Eight", "password": "pass1234"},
    )
    assert res_seed.status_code == 201

    preview = client.get("/api/auth/next-userid?fullname=khushbu")
    assert preview.status_code == 200
    assert preview.get_json()["userid"] == "Khushbu_009"

    reg = client.post(
        "/api/auth/register",
        json={"fullname": "khushbu", "password": "pass1234", "auto_generate": True},
    )
    assert reg.status_code == 201
    assert reg.get_json()["user"]["userid"] == "Khushbu_009"
