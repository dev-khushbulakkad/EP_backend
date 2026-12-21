"""Quiz retrieval, AI generation, and accurate grading routes (/api/quiz/*)."""

import datetime
import json
import logging
import os
import uuid
from flask import Blueprint, jsonify, request, session

from config import Config
from db.connection import get_db
from utils.auth_helpers import login_required
from utils.gemini_client import GeminiTransientError, generate_content, parse_json_array
from utils.http_helpers import server_error

logger = logging.getLogger(__name__)
quiz_bp = Blueprint("quiz", __name__, url_prefix="/api/quiz")


def _format_syllabus_text(raw_part) -> str:
    """Decode stored JSON syllabus_part into a clean human-readable string."""
    if isinstance(raw_part, list):
        return ", ".join(str(item).strip() for item in raw_part if str(item).strip())
    if raw_part is None:
        return ""
    if isinstance(raw_part, str):
        try:
            parsed = json.loads(raw_part)
            if isinstance(parsed, list):
                return ", ".join(str(item).strip() for item in parsed if str(item).strip())
            return str(parsed).strip()
        except (TypeError, json.JSONDecodeError):
            return raw_part.strip()
    return str(raw_part).strip()


def _normalize_questions(raw_items: list) -> list[dict]:
    """Validate and normalize Gemini-generated MCQ items."""
    normalized = []
    for item in raw_items:
        if not isinstance(item, dict):
            continue
        question = str(item.get("question") or "").strip()
        options = item.get("options")
        answer = item.get("answer")
        if not question or not isinstance(options, list) or len(options) < 2:
            continue
        try:
            answer_idx = int(answer)
        except (TypeError, ValueError):
            answer_idx = 0
        if answer_idx < 0 or answer_idx >= len(options):
            answer_idx = 0
        normalized.append(
            {
                "question": question,
                "options": [str(opt).strip() for opt in options],
                "answer": answer_idx,
                "explanation": str(item.get("explanation") or "").strip(),
            }
        )
    return normalized


@quiz_bp.get("/today")
@login_required
def list_today_quizzes():
    """List all quizzes scheduled for today's date for the current user."""
    user_id = session.get("id")
    today = datetime.date.today()

    conn = get_db()
    try:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT s.schedule_id, s.subject_id, s.quiz_no, s.scheduled_date,
                       s.syllabus_part, sub.subject_name
                FROM schedule s
                JOIN subjects sub ON s.subject_id = sub.subject_id
                WHERE s.user_id = %s AND s.scheduled_date = %s
                ORDER BY s.quiz_no, sub.subject_name
                """,
                (user_id, today),
            )
            rows = cur.fetchall()

        quizzes = [
            {
                "schedule_id": r["schedule_id"],
                "subject_id": r["subject_id"],
                "subject": r["subject_name"],
                "quiz_no": r["quiz_no"],
                "date": str(r["scheduled_date"]),
                "syllabus": _format_syllabus_text(r["syllabus_part"]),
            }
            for r in rows
        ]
        return jsonify({"status": "success", "quizzes": quizzes}), 200
    except Exception as exc:
        return server_error(logger, "quiz_read_route", exc)
    finally:
        conn.close()


@quiz_bp.post("/today")
@login_required
def get_quiz_target():
    """Fetch a scheduled quiz by subject/quizNo (from Schedule) or today's date."""
    user_id = session.get("id")
    data = request.get_json(silent=True) or {}
    subject_name = (data.get("subject") or "").strip()
    quiz_no = data.get("quizNo")

    conn = get_db()
    try:
        with conn.cursor() as cur:
            if subject_name and quiz_no is not None:
                cur.execute(
                    """
                    SELECT s.schedule_id, s.subject_id, s.quiz_no, s.scheduled_date,
                           s.syllabus_part, sub.subject_name
                    FROM schedule s
                    JOIN subjects sub ON s.subject_id = sub.subject_id
                    WHERE s.user_id = %s AND sub.subject_name = %s AND s.quiz_no = %s
                    ORDER BY s.scheduled_date DESC
                    LIMIT 1
                    """,
                    (user_id, subject_name, int(quiz_no)),
                )
            else:
                today = datetime.date.today()
                cur.execute(
                    """
                    SELECT s.schedule_id, s.subject_id, s.quiz_no, s.scheduled_date,
                           s.syllabus_part, sub.subject_name
                    FROM schedule s
                    JOIN subjects sub ON s.subject_id = sub.subject_id
                    WHERE s.user_id = %s AND s.scheduled_date = %s
                    ORDER BY s.quiz_no, sub.subject_name
                    LIMIT 1
                    """,
                    (user_id, today),
                )
            row = cur.fetchone()

        if not row:
            return jsonify({"status": "error", "message": "No quiz scheduled today."}), 404

        return (
            jsonify(
                {
                    "status": "success",
                    "schedule_id": row["schedule_id"],
                    "subject_id": row["subject_id"],
                    "subject": row["subject_name"],
                    "quiz_no": row["quiz_no"],
                    "date": str(row["scheduled_date"]),
                    "syllabus": _format_syllabus_text(row["syllabus_part"]),
                }
            ),
            200,
        )
    except Exception as exc:
        return server_error(logger, "quiz_read_route", exc)
    finally:
        conn.close()


@quiz_bp.post("/generate")
@login_required
def generate_quiz():
    """Generate MCQs with answer keys and explanations, store session server-side, and return questions."""
    user_id = session.get("id")
    data = request.get_json(silent=True) or {}
    syllabus = data.get("syllabus")
    subject_name = (data.get("subject") or "").strip()
    quiz_no = data.get("quizNo", 1)
    try:
        question_count = int(data.get("questionCount", 100))
    except (TypeError, ValueError):
        question_count = 100
    question_count = max(5, min(100, question_count))

    if not syllabus:
        return jsonify({"status": "error", "message": "No syllabus provided."}), 400

    syllabus_str = (
        ", ".join(str(x) for x in syllabus)
        if isinstance(syllabus, list)
        else str(syllabus)
    )

    subject_id = data.get("subjectId")
    if not subject_id and subject_name:
        conn = get_db()
        try:
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT subject_id FROM subjects WHERE user_id = %s AND subject_name = %s",
                    (user_id, subject_name),
                )
                subject_row = cur.fetchone()
                if subject_row:
                    subject_id = subject_row["subject_id"]
        except Exception as exc:
            return server_error(logger, "generate_quiz_lookup", exc)
        finally:
            conn.close()

    if not subject_id:
        return jsonify({"status": "error", "message": "Subject not found."}), 404

    try:
        prompt = (
            f"Generate {question_count} multiple choice questions with 4 options each, "
            "the correct answer index (0-3), and a short 1-line explanation for why the correct "
            f"answer is right from the following syllabus: {syllabus_str}. "
            "Return strictly a JSON array of objects with keys "
            "'question', 'options', 'answer', and 'explanation'."
        )
        quiz_model = os.getenv("GEMINI_QUIZ_MODEL", Config.GEMINI_MODEL)
        raw_text = generate_content(
            prompt=prompt,
            model=quiz_model,
            key_env_var="GEMINI_QUIZ_KEY",
        )
        questions = _normalize_questions(parse_json_array(raw_text))[:question_count]
        if not questions:
            return (
                jsonify(
                    {
                        "status": "error",
                        "message": "Could not generate valid quiz questions from Gemini.",
                    }
                ),
                502,
            )
    except GeminiTransientError as exc:
        return jsonify({"status": "error", "message": str(exc)}), 503
    except Exception as exc:
        return server_error(logger, "generate_quiz_ai", exc)

    session_id = uuid.uuid4().hex
    conn = get_db()
    try:
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO quiz_sessions (session_id, user_id, subject_id, quiz_no, questions_json)
                VALUES (%s, %s, %s, %s, %s::jsonb)
                """,
                (session_id, user_id, int(subject_id), int(quiz_no), json.dumps(questions)),
            )
        conn.commit()
    except Exception as exc:
        conn.rollback()
        return server_error(logger, "generate_quiz_save", exc)
    finally:
        conn.close()

    public_questions = [
        {"question": q["question"], "options": q["options"]}
        for q in questions
    ]
    return (
        jsonify(
            {
                "status": "success",
                "sessionId": session_id,
                "subjectId": int(subject_id),
                "quizNo": int(quiz_no),
                "questionCount": len(public_questions),
                "quiz": public_questions,
            }
        ),
        200,
    )


@quiz_bp.post("/submit")
@login_required
def submit_quiz():
    """Grade user answers against the exact stored quiz session and save results."""
    user_id = session.get("id")
    data = request.get_json(silent=True) or {}
    session_id = (data.get("sessionId") or "").strip()
    user_answers = data.get("answers") or []

    if not session_id:
        return jsonify({"status": "error", "message": "Quiz sessionId is required."}), 400

    conn = get_db()
    try:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT session_id, subject_id, quiz_no, questions_json
                FROM quiz_sessions
                WHERE session_id = %s AND user_id = %s
                """,
                (session_id, user_id),
            )
            quiz_session = cur.fetchone()
            if not quiz_session:
                return jsonify({"status": "error", "message": "Quiz session not found."}), 404

            questions = quiz_session["questions_json"]
            if isinstance(questions, str):
                questions = json.loads(questions)

            score = 0
            review = []
            for idx, q in enumerate(questions):
                correct_idx = int(q.get("answer", -1))
                chosen = user_answers[idx] if idx < len(user_answers) else None
                selected_idx = None
                is_correct = False
                if chosen is not None:
                    try:
                        selected_idx = int(chosen)
                        if selected_idx == correct_idx:
                            score += 1
                            is_correct = True
                    except (TypeError, ValueError):
                        selected_idx = None

                review.append(
                    {
                        "question": q.get("question", ""),
                        "options": q.get("options", []),
                        "selected": selected_idx,
                        "correct": correct_idx,
                        "isCorrect": is_correct,
                        "explanation": str(q.get("explanation") or "").strip(),
                    }
                )

            total = len(questions)
            subject_id = quiz_session["subject_id"]
            quiz_no = quiz_session["quiz_no"]

            cur.execute(
                """
                INSERT INTO quiz_results (user_id, subject_id, quiz_no, score, total)
                VALUES (%s, %s, %s, %s, %s)
                RETURNING result_id
                """,
                (user_id, subject_id, quiz_no, score, total),
            )
            result_row = cur.fetchone()

            cur.execute("DELETE FROM quiz_sessions WHERE session_id = %s", (session_id,))

        conn.commit()
        percent = round((score / total * 100.0), 1) if total else 0.0
        return (
            jsonify(
                {
                    "status": "success",
                    "result_id": result_row["result_id"],
                    "score": score,
                    "total": total,
                    "percent": percent,
                    "review": review,
                }
            ),
            200,
        )
    except Exception as exc:
        conn.rollback()
        return jsonify({"status": "error", "message": str(exc)}), 500
    finally:
        conn.close()
