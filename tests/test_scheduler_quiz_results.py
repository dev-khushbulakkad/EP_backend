"""Tests for scheduler, quiz, and results API routes."""

import datetime
import json
import sys
from pathlib import Path
import pytest

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app import create_app
import routes.scheduler_routes as scheduler_module
import routes.quiz_routes as quiz_module
import routes.results_routes as results_module


class FakeWorkflowCursor:
    """In-memory cursor simulating subjects, schedule, quiz_sessions, and quiz_results."""

    def __init__(self, store: dict):
        self.store = store
        self._one = None
        self._many = []

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        return False

    def execute(self, query: str, params=()):
        q = " ".join(query.split())
        subjects = self.store["subjects"]
        schedule = self.store["schedule"]
        sessions = self.store["quiz_sessions"]
        results = self.store["quiz_results"]

        if q.startswith("INSERT INTO subjects"):
            user_id, name, total_quizzes, syllabus = params
            sid = len(subjects) + 1
            subjects.append(
                {
                    "subject_id": sid,
                    "user_id": user_id,
                    "subject_name": name,
                    "total_quizzes": total_quizzes,
                    "syllabus": syllabus,
                }
            )
            self._one = {"subject_id": sid}
        elif q.startswith("INSERT INTO schedule"):
            user_id, subject_id, quiz_no, sched_date, syllabus_part = params
            sc_id = len(schedule) + 1
            schedule.append(
                {
                    "schedule_id": sc_id,
                    "user_id": user_id,
                    "subject_id": subject_id,
                    "quiz_no": quiz_no,
                    "scheduled_date": sched_date,
                    "syllabus_part": syllabus_part,
                }
            )
        elif "FROM schedule s JOIN subjects sub" in q:
            user_id = params[0]
            subj_map = {s["subject_id"]: s["subject_name"] for s in subjects}
            joined = []
            for row in schedule:
                if row["user_id"] != user_id:
                    continue
                sname = subj_map.get(row["subject_id"], "")
                if "sub.subject_name = %s AND s.quiz_no = %s" in q:
                    if sname != params[1] or row["quiz_no"] != params[2]:
                        continue
                elif "s.scheduled_date = %s" in q:
                    if row["scheduled_date"] != params[1]:
                        continue
                joined.append({**row, "subject_name": sname})
            joined.sort(key=lambda r: (r["scheduled_date"], r["quiz_no"], r["subject_name"]))
            self._many = joined
            self._one = joined[0] if joined else None
        elif q.startswith("SELECT subject_id FROM subjects"):
            user_id, name = params
            match = next(
                (s for s in subjects if s["user_id"] == user_id and s["subject_name"] == name),
                None,
            )
            self._one = {"subject_id": match["subject_id"]} if match else None
        elif q.startswith("INSERT INTO quiz_sessions"):
            session_id, user_id, subject_id, quiz_no, qjson = params
            sessions[session_id] = {
                "session_id": session_id,
                "user_id": user_id,
                "subject_id": subject_id,
                "quiz_no": quiz_no,
                "questions_json": qjson,
            }
        elif q.startswith("SELECT") and "FROM quiz_sessions WHERE session_id =" in q:
            session_id, user_id = params
            row = sessions.get(session_id)
            self._one = row if (row and row["user_id"] == user_id) else None
        elif q.startswith("INSERT INTO quiz_results"):
            user_id, subject_id, quiz_no, score, total = params
            rid = len(results) + 1
            results.append(
                {
                    "result_id": rid,
                    "user_id": user_id,
                    "subject_id": subject_id,
                    "quiz_no": quiz_no,
                    "score": score,
                    "total": total,
                    "taken_on": datetime.datetime(2025, 10, 12, 10, 0, 0),
                }
            )
            self._one = {"result_id": rid}
        elif q.startswith("DELETE FROM quiz_sessions"):
            sessions.pop(params[0], None)
        elif q.startswith("DELETE FROM schedule WHERE schedule_id ="):
            sc_id, uid = params
            match = next((r for r in schedule if r["schedule_id"] == sc_id and r["user_id"] == uid), None)
            if match:
                schedule.remove(match)
                self._one = {"schedule_id": sc_id}
            else:
                self._one = None
        elif q.startswith("DELETE FROM schedule WHERE user_id ="):
            uid = params[0]
            self.store["schedule"] = [r for r in schedule if r["user_id"] != uid]
        elif q.startswith("SELECT subject_id, quiz_no, score, total FROM quiz_results"):
            user_id = params[0]
            rows = [r.copy() for r in results if r["user_id"] == user_id]
            rows.sort(key=lambda r: (r["taken_on"], r["result_id"]))
            self._many = rows
        elif "FROM quiz_results qr JOIN subjects s" in q:
            user_id = params[0]
            subj_map = {s["subject_id"]: s["subject_name"] for s in subjects}
            joined = [
                {**r, "subject_name": subj_map.get(r["subject_id"], "")}
                for r in results
                if r["user_id"] == user_id
            ]
            if "ORDER BY qr.taken_on DESC" in q:
                joined.sort(key=lambda r: (r["taken_on"], r["result_id"]), reverse=True)
            else:
                joined.sort(key=lambda r: (r["subject_id"], r["taken_on"], r["result_id"]))
            self._many = joined

    def fetchone(self):
        return self._one

    def fetchall(self):
        return self._many


class FakeWorkflowConnection:
    def __init__(self, store: dict):
        self.store = store

    def cursor(self):
        return FakeWorkflowCursor(self.store)

    def commit(self):
        pass

    def rollback(self):
        pass

    def close(self):
        pass


@pytest.fixture
def client(monkeypatch):
    store = {"subjects": [], "schedule": [], "quiz_sessions": {}, "quiz_results": []}
    conn_factory = lambda: FakeWorkflowConnection(store)
    monkeypatch.setattr(scheduler_module, "get_db", conn_factory)
    monkeypatch.setattr(quiz_module, "get_db", conn_factory)
    monkeypatch.setattr(results_module, "get_db", conn_factory)

    def fake_scheduler_gemini(prompt: str, model: str | None = None, key_env_var=None):
        return json.dumps(["Unit 1: Basics", "Unit 2: Models"])

    def fake_quiz_gemini(prompt: str, model: str | None = None, key_env_var=None):
        return json.dumps(
            [
                {
                    "question": "Q1?",
                    "options": ["A", "B", "C", "D"],
                    "answer": 0,
                    "explanation": "A is correct because it defines supervised learning.",
                },
                {
                    "question": "Q2?",
                    "options": ["A", "B", "C", "D"],
                    "answer": 2,
                    "explanation": "C matches the gradient descent update rule.",
                },
                {"question": "Q3?", "options": ["A", "B", "C", "D"], "answer": 1},
            ]
        )

    monkeypatch.setattr(scheduler_module, "generate_content", fake_scheduler_gemini)
    monkeypatch.setattr(quiz_module, "generate_content", fake_quiz_gemini)

    app = create_app({"TESTING": True, "SECRET_KEY": "test-secret"})
    with app.test_client() as test_client:
        with test_client.session_transaction() as sess:
            sess["id"] = 1
            sess["userid"] = "USR00001"
        yield test_client


def test_scheduler_quiz_and_results_flow(client):
    today_str = datetime.date.today().strftime("%Y-%m-%d")

    # 1. Create schedule
    sched_res = client.post(
        "/api/scheduler",
        json={
            "startDate": today_str,
            "subjects": [
                {
                    "subject": "Machine Learning",
                    "quizCount": 2,
                    "syllabus": "Unit 1 Basics, Unit 2 Models",
                }
            ],
        },
    )
    assert sched_res.status_code == 201

    # 2. Preview schedule
    preview_res = client.get("/api/scheduler/preview")
    assert preview_res.status_code == 200
    items = preview_res.get_json()["schedule"]
    assert len(items) == 2
    assert items[0]["subject"] == "Machine Learning"
    assert items[0]["quiz_no"] == 1

    # 3. Export schedule PDF
    pdf_res = client.post("/api/scheduler/download-pdf")
    assert pdf_res.status_code == 200
    assert pdf_res.data.startswith(b"%PDF")

    # 4. Today's quiz check (syllabus must be clean text without JSON quotes)
    today_list = client.get("/api/quiz/today")
    assert today_list.status_code == 200
    quizzes_today = today_list.get_json()["quizzes"]
    assert len(quizzes_today) == 1
    assert quizzes_today[0]["syllabus"] == "Unit 1: Basics"

    target_res = client.post("/api/quiz/today", json={})
    assert target_res.status_code == 200
    target = target_res.get_json()
    assert target["subject"] == "Machine Learning"
    assert target["syllabus"] == "Unit 1: Basics"

    # 5. Generate quiz (verify answers are stripped and questionCount is respected)
    gen_res = client.post(
        "/api/quiz/generate",
        json={
            "subject": target["subject"],
            "subjectId": target["subject_id"],
            "quizNo": target["quiz_no"],
            "syllabus": target["syllabus"],
            "questionCount": 20,
        },
    )
    assert gen_res.status_code == 200
    gen_data = gen_res.get_json()
    session_id = gen_data["sessionId"]
    assert len(gen_data["quiz"]) == 3
    assert gen_data["questionCount"] == 3
    assert "answer" not in gen_data["quiz"][0]
    assert "explanation" not in gen_data["quiz"][0]

    # 6. Submit quiz (2 of 3 correct: [0, 2, 0] vs [0, 2, 1])
    sub_res = client.post(
        "/api/quiz/submit",
        json={"sessionId": session_id, "answers": [0, 2, 0]},
    )
    assert sub_res.status_code == 200
    sub_data = sub_res.get_json()
    assert sub_data["score"] == 2
    assert sub_data["total"] == 3
    assert sub_data["percent"] == 66.7
    assert len(sub_data["review"]) == 3
    assert sub_data["review"][0]["isCorrect"] is True
    assert sub_data["review"][0]["explanation"] == "A is correct because it defines supervised learning."
    assert sub_data["review"][2]["isCorrect"] is False
    assert sub_data["review"][2]["correct"] == 1
    assert sub_data["review"][2]["explanation"] == ""

    # Resubmission of consumed session fails
    assert client.post("/api/quiz/submit", json={"sessionId": session_id, "answers": [0]}).status_code == 404

    # 7. Results & subject stats + completed badge in schedule preview
    res_page = client.get("/api/results")
    assert res_page.status_code == 200
    res_data = res_page.get_json()
    assert len(res_data["results"]) == 1
    assert res_data["results"][0]["percent"] == 66.7
    assert res_data["subject_stats"]["subjects"][0]["avg_percent"] == 66.7

    preview_after = client.get("/api/scheduler/preview").get_json()["schedule"]
    assert preview_after[0]["completed"] is True
    assert preview_after[0]["latest_percent"] == 66.7
    assert preview_after[1]["completed"] is False

    # 8. Replace existing schedule when replaceExisting=True
    replace_res = client.post(
        "/api/scheduler",
        json={
            "startDate": today_str,
            "replaceExisting": True,
            "subjects": [
                {
                    "subject": "Deep Learning",
                    "quizCount": 2,
                    "syllabus": "CNN, RNN",
                }
            ],
        },
    )
    assert replace_res.status_code == 201
    replaced_items = client.get("/api/scheduler/preview").get_json()["schedule"]
    assert len(replaced_items) == 2
    assert all(item["subject"] == "Deep Learning" for item in replaced_items)

    # 9. Clear schedule without deleting past results
    clear_res = client.delete("/api/scheduler")
    assert clear_res.status_code == 200
    assert client.get("/api/scheduler/preview").get_json()["schedule"] == []
    assert len(client.get("/api/results").get_json()["results"]) == 1
