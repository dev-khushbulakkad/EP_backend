"""Quiz results and subject analytics routes (/api/results/*)."""

import datetime
import logging
from flask import Blueprint, jsonify, session

from db.connection import get_db
from utils.auth_helpers import login_required
from utils.http_helpers import server_error

logger = logging.getLogger(__name__)
results_bp = Blueprint("results", __name__, url_prefix="/api/results")


def _format_taken_on(value) -> str:
    if isinstance(value, (datetime.datetime, datetime.date)):
        return value.strftime("%Y-%m-%d")
    return str(value)[:10]


@results_bp.get("")
@results_bp.get("/")
@login_required
def get_results():
    """Return past quiz results table and per-subject chart statistics."""
    user_id = session.get("id")
    conn = None
    try:
        conn = get_db()
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT qr.result_id, qr.user_id, qr.subject_id,
                       s.subject_name AS subject_name,
                       qr.quiz_no, qr.score, qr.total, qr.taken_on
                FROM quiz_results qr
                JOIN subjects s ON s.subject_id = qr.subject_id
                WHERE qr.user_id = %s
                ORDER BY qr.taken_on DESC, qr.result_id DESC
                LIMIT 500
                """,
                (user_id,),
            )
            recent_rows = cur.fetchall()

            cur.execute(
                """
                SELECT s.subject_id, s.subject_name AS subject_name,
                       qr.taken_on, qr.score, qr.total
                FROM quiz_results qr
                JOIN subjects s ON s.subject_id = qr.subject_id
                WHERE qr.user_id = %s
                ORDER BY s.subject_id, qr.taken_on ASC, qr.result_id ASC
                """,
                (user_id,),
            )
            series_rows = cur.fetchall()

        results = []
        for r in recent_rows:
            total = r["total"] or 0
            score = r["score"] or 0
            percent = (score / total * 100.0) if total else 0.0
            results.append(
                {
                    "result_id": r["result_id"],
                    "date": _format_taken_on(r["taken_on"]),
                    "subject": r["subject_name"],
                    "quiz_no": r["quiz_no"],
                    "score": score,
                    "total": total,
                    "percent": round(percent, 1),
                }
            )

        subject_map: dict[int, dict] = {}
        for r in series_rows:
            sid = r["subject_id"]
            sname = r["subject_name"]
            score = r["score"] or 0
            total = r["total"] or 0
            percent = (score / total * 100.0) if total else 0.0
            if sid not in subject_map:
                subject_map[sid] = {
                    "subject_id": sid,
                    "subject_name": sname,
                    "series": [],
                    "avg_percent": 0.0,
                }
            subject_map[sid]["series"].append(
                {
                    "date": _format_taken_on(r["taken_on"]),
                    "score": score,
                    "total": total,
                    "percent": round(percent, 1),
                }
            )

        for info in subject_map.values():
            series = info["series"]
            avg = sum(item["percent"] for item in series) / len(series) if series else 0.0
            info["avg_percent"] = round(avg, 1)

        subject_stats = {
            "subjects": sorted(
                subject_map.values(),
                key=lambda x: x["avg_percent"],
                reverse=True,
            )
        }

        return jsonify({"status": "success", "results": results, "subject_stats": subject_stats}), 200
    except Exception as exc:
        return server_error(logger, "get_results", exc)
    finally:
        if conn is not None:
            conn.close()
