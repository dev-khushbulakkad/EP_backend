"""Smart study scheduler routes (/api/scheduler/*)."""

import datetime
from html import escape
import json
import logging
from flask import Blueprint, jsonify, make_response, request, session

from db.connection import get_db
from utils.auth_helpers import login_required
from utils.gemini_client import GeminiTransientError, generate_content, parse_json_array
from utils.http_helpers import server_error
from utils.pdf_generator import html_to_pdf_bytes

logger = logging.getLogger(__name__)
scheduler_bp = Blueprint("scheduler", __name__, url_prefix="/api/scheduler")


def split_syllabus(syllabus_text: str, quiz_count: int) -> list[str] | None:
    """Use Gemini AI to split a syllabus into exactly quiz_count balanced parts."""
    prompt = f"""
You are an intelligent study assistant.
Task:
- Split the following syllabus into exactly {quiz_count} balanced parts for quizzes.
- Ensure **all topics are included**; do not skip or omit anything.
- Each topic should appear **only once**; no repetition across parts.
- Distribute topics **as evenly as possible** so that each quiz has a roughly equal amount of content.
- Return the output strictly as a **JSON array of strings**, where each string is the syllabus text for one quiz.
Syllabus:
\"\"\"{syllabus_text}\"\"\"
"""
    raw = generate_content(
        prompt=prompt,
        key_env_var="GEMINI_SYLLABUS_KEY",
    )
    chunks = parse_json_array(raw)
    if not chunks or len(chunks) != quiz_count:
        return None
    return [str(part).strip() for part in chunks]


def _parse_syllabus_part(raw_part) -> list[str]:
    """Decode stored JSON syllabus_part into a list of strings."""
    if isinstance(raw_part, list):
        return [str(item) for item in raw_part]
    try:
        parsed = json.loads(raw_part)
        if isinstance(parsed, list):
            return [str(item) for item in parsed]
        return [str(parsed)]
    except (TypeError, json.JSONDecodeError):
        return [str(raw_part)] if raw_part else []


def _fetch_user_schedule(user_id: int) -> list[dict]:
    """Fetch formatted schedule rows ordered by scheduled_date and quiz_no."""
    conn = get_db()
    try:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT s.schedule_id, s.subject_id, s.quiz_no, s.scheduled_date,
                       s.syllabus_part, sub.subject_name
                FROM schedule s
                JOIN subjects sub ON s.subject_id = sub.subject_id
                WHERE s.user_id = %s
                ORDER BY s.scheduled_date, s.quiz_no, sub.subject_name
                """,
                (user_id,),
            )
            rows = cur.fetchall()

            cur.execute(
                """
                SELECT subject_id, quiz_no, score, total
                FROM quiz_results
                WHERE user_id = %s
                ORDER BY taken_on ASC, result_id ASC
                """,
                (user_id,),
            )
            result_rows = cur.fetchall()
    finally:
        conn.close()

    completed_map: dict[tuple[int, int], float] = {}
    for r in result_rows:
        total = r.get("total") or 0
        score = r.get("score") or 0
        pct = round((score / total * 100.0), 1) if total else 0.0
        completed_map[(r["subject_id"], r["quiz_no"])] = pct

    schedule_data = []
    for idx, row in enumerate(rows, start=1):
        sched_date = row["scheduled_date"]
        date_str = (
            sched_date.strftime("%Y-%m-%d")
            if isinstance(sched_date, (datetime.date, datetime.datetime))
            else str(sched_date)
        )
        key = (row["subject_id"], row["quiz_no"])
        is_completed = key in completed_map
        schedule_data.append(
            {
                "schedule_id": row["schedule_id"],
                "subject_id": row["subject_id"],
                "day": idx,
                "date": date_str,
                "subject": row["subject_name"],
                "quiz_no": row["quiz_no"],
                "syllabus": _parse_syllabus_part(row["syllabus_part"]),
                "completed": is_completed,
                "latest_percent": completed_map.get(key),
            }
        )
    return schedule_data


@scheduler_bp.post("")
@scheduler_bp.post("/")
@login_required
def create_schedule():
    """Save subjects and AI-split daily quiz schedule entries."""
    user_id = session.get("id")
    data = request.get_json(silent=True) or {}
    start_date_str = (data.get("startDate") or "").strip()
    subjects = data.get("subjects") or []
    replace_existing = bool(data.get("replaceExisting"))

    if not start_date_str or not subjects:
        return (
            jsonify(
                {
                    "status": "error",
                    "message": "Start date and at least one subject are required.",
                }
            ),
            400,
        )

    try:
        base_date = datetime.datetime.strptime(start_date_str, "%Y-%m-%d").date()
    except ValueError:
        return (
            jsonify({"status": "error", "message": "Invalid startDate format (YYYY-MM-DD)."}),
            400,
        )

    parsed_subjects = []
    for subj in subjects:
        name = (subj.get("subject") or "").strip()
        syllabus = (subj.get("syllabus") or "").strip()
        try:
            quiz_count = int(subj.get("quizCount", 0))
        except (TypeError, ValueError):
            quiz_count = 0
        if not name or not syllabus or quiz_count < 1:
            return (
                jsonify(
                    {
                        "status": "error",
                        "message": "Each subject requires a name, syllabus, and quizCount >= 1.",
                    }
                ),
                400,
            )
        parsed_subjects.append((name, quiz_count, syllabus))

    try:
        prepared_subjects = []
        for name, quiz_count, syllabus in parsed_subjects:
            syllabus_parts = split_syllabus(syllabus, quiz_count)
            if not syllabus_parts:
                return (
                    jsonify(
                        {
                            "status": "error",
                            "message": f"Could not split syllabus into {quiz_count} parts for '{name}'.",
                        }
                    ),
                    502,
                )
            prepared_subjects.append((name, quiz_count, syllabus, syllabus_parts))
    except GeminiTransientError as exc:
        return jsonify({"status": "error", "message": str(exc)}), 503
    except Exception as exc:
        return server_error(logger, "create_schedule_ai", exc)

    conn = get_db()
    try:
        with conn.cursor() as cur:
            if replace_existing:
                cur.execute("DELETE FROM schedule WHERE user_id = %s", (user_id,))

            for name, quiz_count, syllabus, syllabus_parts in prepared_subjects:
                cur.execute(
                    """
                    INSERT INTO subjects (user_id, subject_name, total_quizzes, syllabus)
                    VALUES (%s, %s, %s, %s)
                    RETURNING subject_id
                    """,
                    (user_id, name, quiz_count, syllabus),
                )
                subject_id = cur.fetchone()["subject_id"]

                for i, part in enumerate(syllabus_parts, start=1):
                    quiz_date = base_date + datetime.timedelta(days=(i - 1))
                    cur.execute(
                        """
                        INSERT INTO schedule (user_id, subject_id, quiz_no, scheduled_date, syllabus_part)
                        VALUES (%s, %s, %s, %s, %s)
                        """,
                        (user_id, subject_id, i, quiz_date, json.dumps(part)),
                    )
        conn.commit()
        return (
            jsonify({"status": "success", "message": "Study schedule generated successfully."}),
            201,
        )
    except Exception as exc:
        conn.rollback()
        return server_error(logger, "create_schedule_db", exc)
    finally:
        conn.close()


@scheduler_bp.get("/preview")
@login_required
def schedule_preview():
    """Return the authenticated user's full study schedule."""
    user_id = session.get("id")
    try:
        schedule_data = _fetch_user_schedule(user_id)
        return jsonify({"status": "success", "schedule": schedule_data}), 200
    except Exception as exc:
        return server_error(logger, "schedule_preview", exc)


@scheduler_bp.post("/download-pdf")
@login_required
def download_schedule_pdf():
    """Export the user's study schedule as a downloadable PDF."""
    user_id = session.get("id")
    try:
        schedule_data = _fetch_user_schedule(user_id)
        if not schedule_data:
            return jsonify({"status": "error", "message": "No schedule found."}), 404

        rows_html = "\n".join(
            f"""
            <tr>
              <td>{item['day']}</td>
              <td>{escape(item['date'])}</td>
              <td>{escape(item['subject'])}</td>
              <td>Quiz {item['quiz_no']}</td>
              <td>{escape(', '.join(item['syllabus']))}</td>
            </tr>
            """
            for item in schedule_data
        )
        table_html = f"""
        <h1>Your Study Schedule</h1>
        <p class="meta">One quiz per day based on your syllabus</p>
        <table>
          <thead>
            <tr>
              <th>#</th>
              <th>Date</th>
              <th>Subject</th>
              <th>Quiz</th>
              <th>Syllabus Part</th>
            </tr>
          </thead>
          <tbody>
            {rows_html}
          </tbody>
        </table>
        """
        pdf_bytes = html_to_pdf_bytes(table_html, heading="ExamPlify Study Schedule")
        response = make_response(pdf_bytes)
        response.headers["Content-Type"] = "application/pdf"
        response.headers["Content-Disposition"] = "attachment; filename=Examplify_Schedule.pdf"
        return response
    except Exception as exc:
        return server_error(logger, "download_schedule_pdf", exc, "Error generating schedule PDF.")


@scheduler_bp.delete("")
@scheduler_bp.delete("/")
@login_required
def clear_schedule():
    """Delete all scheduled quiz rows for the authenticated user without affecting past results."""
    user_id = session.get("id")
    conn = get_db()
    try:
        with conn.cursor() as cur:
            cur.execute("DELETE FROM schedule WHERE user_id = %s", (user_id,))
        conn.commit()
        return jsonify({"status": "success", "message": "Study schedule cleared."}), 200
    except Exception as exc:
        conn.rollback()
        return jsonify({"status": "error", "message": str(exc)}), 500
    finally:
        conn.close()


@scheduler_bp.delete("/<int:schedule_id>")
@login_required
def delete_schedule_item(schedule_id: int):
    """Delete a single scheduled quiz row for the authenticated user."""
    user_id = session.get("id")
    conn = get_db()
    try:
        with conn.cursor() as cur:
            cur.execute(
                "DELETE FROM schedule WHERE schedule_id = %s AND user_id = %s RETURNING schedule_id",
                (schedule_id, user_id),
            )
            deleted = cur.fetchone()
        if not deleted:
            return jsonify({"status": "error", "message": "Schedule entry not found."}), 404
        conn.commit()
        return jsonify({"status": "success", "message": "Schedule entry removed."}), 200
    except Exception as exc:
        conn.rollback()
        return jsonify({"status": "error", "message": str(exc)}), 500
    finally:
        conn.close()
