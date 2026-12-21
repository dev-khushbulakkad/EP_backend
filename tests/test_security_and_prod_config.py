"""Tests for production config, session cookies, input sanitization, and DB lifecycle."""

import importlib
import sys
from pathlib import Path

import pytest

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

import app as app_module
import config as config_module
from utils.http_helpers import sanitize_pdf_filename


def test_production_config_requires_secret_key_and_sets_secure_cookies(monkeypatch):
    import dotenv

    monkeypatch.setattr(dotenv, "load_dotenv", lambda *args, **kwargs: False)
    monkeypatch.setenv("APP_ENV", "production")
    monkeypatch.setenv("SECRET_KEY", "examplify-dev-secret-change-me")
    monkeypatch.delenv("FLASK_DEBUG", raising=False)
    monkeypatch.delenv("SESSION_COOKIE_SAMESITE", raising=False)
    monkeypatch.delenv("SESSION_COOKIE_SECURE", raising=False)

    reloaded_cfg = importlib.reload(config_module)
    assert reloaded_cfg.Config.IS_PRODUCTION is True
    assert reloaded_cfg.Config.SECRET_KEY == ""
    assert reloaded_cfg.Config.FLASK_DEBUG is False
    assert reloaded_cfg.Config.SESSION_COOKIE_HTTPONLY is True
    assert reloaded_cfg.Config.SESSION_COOKIE_SAMESITE == "None"
    assert reloaded_cfg.Config.SESSION_COOKIE_SECURE is True

    app_module.Config = reloaded_cfg.Config
    with pytest.raises(RuntimeError, match="SECRET_KEY"):
        app_module.create_app({"TESTING": False})

    # Restore non-production config for subsequent tests
    monkeypatch.delenv("APP_ENV", raising=False)
    monkeypatch.delenv("SECRET_KEY", raising=False)
    reloaded_cfg = importlib.reload(config_module)
    app_module.Config = reloaded_cfg.Config


def test_sanitize_pdf_filename_strips_crlf_and_traversal():
    sanitized = sanitize_pdf_filename("../../secret\r\nX-Test: 1.pdf")
    assert "\r" not in sanitized
    assert "\n" not in sanitized
    assert "/" not in sanitized
    assert ".." not in sanitized
    assert sanitized.endswith(".pdf")
    assert sanitize_pdf_filename("my notes / summary") == "summary.pdf"
    assert sanitize_pdf_filename("") == "Examplify_Output.pdf"


def test_register_and_profile_reject_unapproved_avatar(monkeypatch):
    app = app_module.create_app({"TESTING": True, "SECRET_KEY": "test-secret"})
    with app.test_client() as client:
        res = client.post(
            "/api/auth/register",
            json={
                "fullname": "Test User",
                "password": "password123",
                "profile_pic": "https://evil.example/avatar.png",
            },
        )
        assert res.status_code == 400
        assert "avatar" in res.get_json()["message"].lower()

        with client.session_transaction() as sess:
            sess["id"] = 1
            sess["userid"] = "Test_001"

        upd = client.put(
            "/api/auth/profile",
            json={
                "fullname": "Test User",
                "profile_pic": "/etc/passwd",
            },
        )
        assert upd.status_code == 400
        assert "avatar" in upd.get_json()["message"].lower()


def test_500_error_does_not_leak_internal_exception(monkeypatch):
    def broken_db():
        raise RuntimeError("FATAL: password authentication failed for internal_host")

    import routes.results_routes as results_routes

    monkeypatch.setattr(results_routes, "get_db", broken_db)
    app = app_module.create_app({"TESTING": True, "SECRET_KEY": "test-secret"})
    with app.test_client() as client:
        with client.session_transaction() as sess:
            sess["id"] = 1
        res = client.get("/api/results")
        assert res.status_code == 500
        msg = res.get_json()["message"]
        assert "internal_host" not in msg
        assert "password authentication" not in msg


def test_scheduler_does_not_open_db_during_gemini_call(monkeypatch):
    import routes.scheduler_routes as scheduler_routes

    events = []

    class DummyCursor:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def execute(self, sql, params=None):
            events.append("db_execute")

        def fetchone(self):
            return {"subject_id": 1}

    class DummyConn:
        def cursor(self):
            return DummyCursor()

        def commit(self):
            events.append("db_commit")

        def rollback(self):
            events.append("db_rollback")

        def close(self):
            events.append("db_close")

    def fake_get_db():
        events.append("db_open")
        return DummyConn()

    def fake_split(syllabus, quiz_count):
        events.append("gemini_call")
        return ["Part 1"] * quiz_count

    monkeypatch.setattr(scheduler_routes, "get_db", fake_get_db)
    monkeypatch.setattr(scheduler_routes, "split_syllabus", fake_split)

    app = app_module.create_app({"TESTING": True, "SECRET_KEY": "test-secret"})
    with app.test_client() as client:
        with client.session_transaction() as sess:
            sess["id"] = 1
        res = client.post(
            "/api/scheduler",
            json={
                "startDate": "2026-12-21",
                "subjects": [{"subject": "Math", "quizCount": 1, "syllabus": "Algebra"}],
            },
        )
        assert res.status_code == 201

    assert events[0] == "gemini_call"
    assert events.index("gemini_call") < events.index("db_open")
