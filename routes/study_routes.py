"""AI study material generation and PDF export routes (/api/study/*)."""

import datetime
import logging
from pathlib import Path
from flask import Blueprint, jsonify, make_response, request, session

from db.connection import get_db
from utils.auth_helpers import login_required
from utils.gemini_client import GeminiTransientError, generate_content, strip_code_fences
from utils.http_helpers import sanitize_pdf_filename, server_error
from utils.pdf_extractor import extract_pdf_text
from utils.pdf_generator import html_to_pdf_bytes, normalize_question_paper_html

logger = logging.getLogger(__name__)
study_bp = Blueprint("study", __name__, url_prefix="/api/study")

_STUDY_TABLE_ENSURED = False


def _ensure_study_materials_table(cur) -> None:
    """Idempotently create study_materials table if schema.sql wasn't re-run yet."""
    global _STUDY_TABLE_ENSURED
    if _STUDY_TABLE_ENSURED:
        return
    cur.execute(
        """
        CREATE TABLE IF NOT EXISTS study_materials (
            material_id SERIAL PRIMARY KEY,
            user_id INT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            mode VARCHAR(32) NOT NULL,
            source_filename VARCHAR(255) NOT NULL,
            html_content TEXT NOT NULL,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
        """
    )
    cur.execute(
        "CREATE INDEX IF NOT EXISTS idx_study_materials_user ON study_materials(user_id, created_at DESC)"
    )
    _STUDY_TABLE_ENSURED = True


def _serialize_material(row: dict) -> dict:
    created = row.get("created_at")
    created_str = (
        created.strftime("%Y-%m-%d %H:%M")
        if isinstance(created, (datetime.datetime, datetime.date))
        else str(created or "")
    )
    html_content = row.get("html_content", "")
    if row.get("mode") == "question_paper":
        html_content = normalize_question_paper_html(html_content)
    return {
        "material_id": row["material_id"],
        "mode": row["mode"],
        "source_filename": row["source_filename"],
        "html_content": html_content,
        "created_at": created_str,
    }


def _build_question_paper_prompt(text: str) -> str:
    return f"""
ROLE: You are an expert university examiner and typesetter.
TASK: From ONLY the source text below, produce a COMPLETE question paper totaling EXACTLY 100 marks, as a SINGLE valid HTML5 document. No commentary, no markdown, no code fences — HTML only.
SOURCE TEXT (the only material you may use):
\"\"\"{text}\"\"\"
HARD RULES:
- Do NOT invent content beyond what is explicitly stated or reasonably implied in the source.
- Number questions in each section strictly as 1., 2., 3., 4., ... inside <ol class="questions"> (NO A1/B1/C1 prefixes, NO bullet points, and NO CSS ::before counters).
- Section A: 10 questions (2 marks each = 20 marks); Section B: 5 questions (8 marks each = 40 marks); Section C: 4 questions (10 marks each = 40 marks).
- Include the mark allocation for every question line.
- Total must be EXACTLY 100 marks.
- Keep wording clear and unambiguous; no answers or hints.
- Output MUST be compact (minimized whitespace between tags).
STRUCTURE & STYLE:
- HTML must follow this template:
OUTPUT (HTML only, nothing else):
<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width,initial-scale=1" />
  <title>QUESTION PAPER</title>
  <style>
    :root {{
      --bg: #f9fafc;
      --card: #ffffff;
      --text: #111827;
      --muted: #6b7280;
      --border: #d1d5db;
      --accent: #3b82f6;
      --shadow: rgba(0, 0, 0, 0.05);
    }}
    @media(prefers-color-scheme:dark) {{
      :root {{
        --bg: #121212;
        --card: #1f1f1f;
        --text: #e5e7eb;
        --muted: #9ca3af;
        --border: #3a3a3a;
        --accent: #60a5fa;
        --shadow: rgba(0, 0, 0, 0.4);
      }}
    }}
    * {{ box-sizing: border-box; }}
    body {{ margin: 0; padding: 20px; background: var(--bg); color: var(--text); font: 16px/1.6 "Inter", -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, Arial; }}
    header {{ text-align: center; margin-bottom: 24px; }}
    h1 {{ font-size: 1.8rem; margin: 0; color: var(--accent); }}
    .meta {{ font-size: .95rem; color: var(--muted); }}
    section {{ margin: 28px 0; page-break-inside: avoid; }}
    section>h2 {{ font-size: 1.2rem; margin: 0 0 12px; padding: 12px 16px; background: var(--card); border: 1px solid var(--border); border-radius: 10px; color: var(--accent); }}
    ol.questions, ul.questions {{ margin: 0; padding-left: 0; list-style: none; }}
    ol.questions>li, ul.questions>li {{ display: flex; justify-content: space-between; align-items: flex-start; gap: 12px; margin: 12px 0; padding: 14px 16px; border: 1px solid var(--border); border-radius: 10px; background: var(--card); box-shadow: 0 2px 6px var(--shadow); page-break-inside: avoid; }}
    .q-num {{ flex-shrink: 0; font-weight: 600; color: var(--accent); }}
    .question {{ flex: 1; word-wrap: break-word; white-space: normal; display: block; font-weight: 500; font-size: 1rem; color: var(--text); }}
    .marks {{ flex-shrink: 0; color: var(--muted); font-weight: 600; margin-left: auto; }}
    @media print {{
      @page {{ size: A4; margin: 18mm; }}
      body {{ background: #fff; color: #000; }}
      section>h2 {{ background: #f7f7f7; color: #000; }}
      ul.questions>li {{ background: #fff; border-color: #bbb; color: #000; box-shadow: none; }}
      h1 {{ color: #000; }}
    }}
  </style>
</head>
<body>
  <div class="container">
    <header>
      <h1>QUESTION PAPER — [Subject/Topic]</h1>
      <div class="meta">Total Marks: 100</div>
    </header>
    <section id="section-a">
      <h2>SECTION A — Short Answer (10 × 2 = 20 marks)</h2>
      <ol class="questions">
        <li><span class="q-num">1.</span> <span class="question">[Strictly from source]</span><span class="marks">(2 marks)</span></li>
      </ol>
    </section>
    <section id="section-b">
      <h2>SECTION B — Medium Answer (5 × 8 = 40 marks)</h2>
      <ol class="questions">
        <li><span class="q-num">1.</span> <span class="question">[Strictly from source]</span><span class="marks">(8 marks)</span></li>
      </ol>
    </section>
    <section id="section-c">
      <h2>SECTION C — Long Answer / Problem Solving (4 × 10 = 40 marks)</h2>
      <ol class="questions">
        <li><span class="q-num">1.</span> <span class="question">[Strictly from source]</span><span class="marks">(10 marks)</span></li>
      </ol>
    </section>
  </div>
</body>
</html>
"""


def _build_summary_prompt(text: str) -> str:
    return f"""
ROLE: You are an expert summarizer and typesetter.
TASK: From ONLY the source text below, produce a clean and structured PDF-ready HTML5 summary.
No commentary, no markdown, no code fences — HTML only.
SOURCE TEXT:
\"\"\"{text}\"\"\"
RULES:
- Output must be valid, standalone HTML5 with inline <style>.
- Structure the summary into <section> blocks instead of cards.
- Each section must contain <h2> for the title and <ul><li> or <p> for the text.
- Sections should be stacked vertically inside <body>.
- Ensure all text wraps correctly inside sections, even long words.
- Apply auto light/dark theme via prefers-color-scheme.
- Print mode must always use light theme.
- Keep HTML compact (minimize whitespace).
- Return ONLY the HTML (no backticks or explanations).
OUTPUT STRUCTURE:
<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8"/>
<meta name="viewport" content="width=device-width,initial-scale=1"/>
<title>Summary</title>
<style>
:root {{
  --bg:#f9fafb;
  --text:#1f2937;
  --accent:#3b82f6;
  --section-bg:#ffffff;
  --shadow:rgba(0,0,0,0.05);
}}
@media(prefers-color-scheme:dark){{
  :root {{
    --bg:#121212;
    --text:#e5e7eb;
    --accent:#60a5fa;
    --section-bg:#1f1f1f;
    --shadow:rgba(0,0,0,0.4);
  }}
}}
body {{ margin:0; padding:24px; background:var(--bg); color:var(--text); font:16px/1.6 "Inter", -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, Arial; }}
h1 {{ text-align:center; color:var(--accent); margin-bottom:32px; font-size:2rem; font-weight:600; }}
section {{ background:var(--section-bg); padding:20px; margin-bottom:20px; border-left:6px solid var(--accent); border-radius:8px; box-shadow:0 4px 12px var(--shadow); overflow-wrap:break-word; word-break:break-word; white-space:normal; }}
section h2 {{ margin:0 0 12px; font-size:1.3rem; font-weight:500; color:var(--accent); }}
section ul {{ padding-left:20px; margin:0; }}
section li {{ margin-bottom:6px; }}
@media print {{
  @page {{size:A4;margin:18mm;}}
  body {{background:#fff;color:#000;}}
  section {{background:#fff;border-left:6px solid #000;box-shadow:none;}}
}}
</style>
</head>
<body>
<h1>Summary</h1>
<section>
  <h2>Introduction</h2>
  <ul>
    <li>[Concise intro sentence]</li>
  </ul>
</section>
<section>
  <h2>Main Idea</h2>
  <ul>
    <li>[Summarized explanation]</li>
  </ul>
</section>
<section>
  <h2>Conclusion</h2>
  <ul>
    <li>[Key takeaway / final insight]</li>
  </ul>
</section>
</body>
</html>
"""


def _build_longqa_prompt(text: str) -> str:
    return f"""
ROLE: You are an expert teacher and typesetter.
TASK: From ONLY the source text below, produce ALL POSSIBLE long questions with their full detailed answers. No commentary, no markdown, no code fences — HTML only.
SOURCE TEXT:
\"\"\"{text}\"\"\"
RULES:
- Output must be valid, standalone HTML5 with inline <style>.
- Each QA must be a <div class="card"> with:
  <h5 class="card-title">Q: [long question]</h5>
  <p class="card-text">A: [detailed answer]</p>
- Group all cards inside <div class="d-flex flex-wrap"> ... </div>.
- Auto light/dark theme via prefers-color-scheme.
- Print mode must always be light.
- Keep HTML compact (minimize whitespace).
OUTPUT STRUCTURE:
<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8"/>
<meta name="viewport" content="width=device-width,initial-scale=1"/>
<title>Long Questions & Answers</title>
<style>
:root {{
  --bg:#fff;
  --card:#f7f7f7;
  --text:#111;
  --muted:#555;
  --border:#ddd;
  --accent:#1d4ed8;
}}
@media(prefers-color-scheme:dark) {{
  :root {{
    --bg:#1e1e1e;
    --card:#2a2a2a;
    --text:#eaeaea;
    --muted:#9a9a9a;
    --border:#3a3a3a;
    --accent:#3b82f6;
  }}
}}
body {{ margin:0; padding:20px; background:var(--bg); color:var(--text); font:15px/1.6 -apple-system,BlinkMacSystemFont,"Segoe UI",Roboto,"Helvetica Neue",Arial; }}
.d-flex {{ display:flex; flex-wrap:wrap; gap:12px; justify-content:flex-start; }}
.card {{ flex:1 1 100%; background:var(--card); border:1px solid var(--border); border-radius:8px; padding:16px; box-shadow:0 1px 3px rgba(0,0,0,.08); overflow-wrap:break-word; word-break:break-word; white-space:normal; line-height:1.6; }}
.card-title {{ margin:0 0 10px; font-size:1.1rem; color:var(--accent); }}
.card-text {{ margin:0; font-size:1rem; color:var(--text); white-space:normal; }}
@media print {{
  @page {{ size:A4;margin:18mm; }}
  body {{ background:#fff;color:#000; }}
  .card {{ background:#fff;border-color:#bbb;box-shadow:none; }}
}}
</style>
</head>
<body>
<h1 style="text-align:center;color:var(--accent);margin-bottom:20px;">Long Questions & Answers</h1>
<div class="d-flex">
  <div class="card">
    <h5 class="card-title">Q: [Sample Long Question]</h5>
    <p class="card-text">A: [Detailed Answer]</p>
  </div>
</div>
</body>
</html>
"""


def _build_flashcards_prompt(text: str) -> str:
    return f"""
ROLE: You are an expert teacher and typesetter.
TASK: From ONLY the source text below, produce ALL POSSIBLE clean and structured PDF-ready HTML5 flashcards. No commentary, no markdown, no code fences — HTML only.
SOURCE TEXT:
\"\"\"{text}\"\"\"
RULES:
- Output must be valid, standalone HTML5 with inline <style>.
- Each flashcard must be a <div class="card"> with:
  <h5 class="card-title">Q: [question]</h5>
  <p class="card-text">A: [answer]</p>
- Group all cards inside <div class="d-flex flex-wrap"> ... </div>.
- Auto light/dark theme via prefers-color-scheme.
- Print mode must always be light.
- Keep HTML compact (minimize whitespace).
OUTPUT STRUCTURE:
<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8"/>
<meta name="viewport" content="width=device-width,initial-scale=1"/>
<title>Flashcards</title>
<style>
:root {{
  --bg:#fff;
  --card:#f7f7f7;
  --text:#111;
  --muted:#555;
  --border:#ddd;
  --accent:#1d4ed8;
}}
@media(prefers-color-scheme:dark) {{
  :root {{
    --bg:#1e1e1e;
    --card:#2a2a2a;
    --text:#eaeaea;
    --muted:#9a9a9a;
    --border:#3a3a3a;
    --accent:#3b82f6;
  }}
}}
body {{ margin:0; padding:20px; background:var(--bg); color:var(--text); font:15px/1.6 -apple-system,BlinkMacSystemFont,"Segoe UI",Roboto,"Helvetica Neue",Arial; }}
.d-flex {{ display:flex; flex-wrap:wrap; gap:12px; justify-content:flex-start; }}
.card {{ flex:1 1 280px; background:var(--card); border:1px solid var(--border); border-radius:8px; padding:16px; box-shadow:0 1px 3px rgba(0,0,0,.08); overflow-wrap:break-word; word-break:break-word; white-space:normal; line-height:1.5; }}
.card-title {{ margin:0 0 6px; font-size:1rem; color:var(--accent); }}
.card-text {{ margin:0; font-size:.95rem; color:var(--text); overflow-wrap:break-word; word-break:break-word; white-space:normal; }}
@media print {{
  @page {{ size:A4;margin:18mm; }}
  body {{ background:#fff;color:#000; }}
  .card {{ background:#fff;border-color:#bbb;box-shadow:none; }}
}}
</style>
</head>
<body>
<h1 style="text-align:center;color:var(--accent);margin-bottom:20px;">Flashcards</h1>
<div class="d-flex">
  <div class="card">
    <h5 class="card-title">Q: [Sample Question]</h5>
    <p class="card-text">A: [Sample Answer]</p>
  </div>
</div>
</body>
</html>
"""


STUDY_MODES = {
    "summary": {
        "key_env_var": "GEMINI_SUMMARY_KEY",
        "max_chars": 10000,
        "prompt_builder": _build_summary_prompt,
    },
    "question_paper": {
        "key_env_var": "GEMINI_QUESTION_PAPER_KEY",
        "max_chars": 12000,
        "prompt_builder": _build_question_paper_prompt,
    },
    "longqa": {
        "key_env_var": "GEMINI_LONG_QUESTIONS_KEY",
        "max_chars": 10000,
        "prompt_builder": _build_longqa_prompt,
    },
    "flashcards": {
        "key_env_var": "GEMINI_FLASHCARDS_KEY",
        "max_chars": 10000,
        "prompt_builder": _build_flashcards_prompt,
    },
}


MAX_STUDY_FILES = 5


def _format_source_filenames(filenames: list[str]) -> str:
    """Format 1-5 uploaded PDF filenames into a clean <=255 char label."""
    if not filenames:
        return "Uploaded.pdf"
    if len(filenames) == 1:
        return filenames[0][:255]
    joined = ", ".join(filenames)
    if len(joined) <= 255:
        return joined
    summary = f"{filenames[0]} (+{len(filenames) - 1} more)"
    return summary[:255]


def _combine_pdf_texts(docs: list[tuple[str, str]], max_chars: int) -> str:
    """Fairly combine extracted text from 1-5 PDFs within the prompt character budget."""
    if len(docs) == 1:
        return docs[0][1][:max_chars]

    available = max(500, max_chars - 120 - 80 * len(docs))
    remaining = available
    pending = list(range(len(docs)))
    slices = [""] * len(docs)

    while pending and remaining > 0:
        share = max(1, remaining // len(pending))
        next_pending = []
        used_short = False
        for i in pending:
            text_i = docs[i][1]
            if len(text_i) <= share:
                slices[i] = text_i
                remaining -= len(text_i)
                used_short = True
            else:
                next_pending.append(i)
        if not used_short:
            per_doc = max(1, remaining // len(next_pending))
            for i in next_pending:
                slices[i] = docs[i][1][:per_doc]
            break
        pending = next_pending

    sections = [
        f"--- Source File {idx}: {name} ---\n{chunk}"
        for idx, ((name, _), chunk) in enumerate(zip(docs, slices), start=1)
        if chunk
    ]
    preamble = (
        f"COMBINED MATERIAL FROM {len(docs)} UPLOADED FILES "
        f"(Synthesize ONE unified output covering ALL {len(docs)} files together):\n\n"
    )
    return (preamble + "\n\n".join(sections))[:max_chars]


def _handle_study_generation(mode: str):
    """Shared handler for multi-PDF (max 5) extraction and Gemini HTML study generation."""
    uploaded_files = [
        f
        for f in (request.files.getlist("files") + request.files.getlist("file"))
        if f and f.filename
    ]
    if not uploaded_files:
        return jsonify({"status": "error", "message": "No file uploaded."}), 400
    if len(uploaded_files) > MAX_STUDY_FILES:
        return (
            jsonify(
                {
                    "status": "error",
                    "message": f"You can upload a maximum of {MAX_STUDY_FILES} PDF files at a time.",
                }
            ),
            400,
        )

    cfg = STUDY_MODES[mode]
    extracted_docs: list[tuple[str, str]] = []
    source_names: list[str] = []

    for pdf_file in uploaded_files:
        safe_name = Path(pdf_file.filename or "Uploaded.pdf").name[:120]
        source_names.append(safe_name)
        try:
            text = extract_pdf_text(pdf_file, max_chars=cfg["max_chars"])
        except Exception as exc:
            return jsonify({"status": "error", "message": f"Invalid PDF file ({safe_name}): {exc}"}), 400
        if text:
            extracted_docs.append((safe_name, text))

    if not extracted_docs:
        return (
            jsonify(
                {
                    "status": "error",
                    "message": "No extractable text found in the uploaded PDF(s) (might be scanned).",
                }
            ),
            422,
        )

    extracted_text = _combine_pdf_texts(extracted_docs, max_chars=cfg["max_chars"])

    try:
        prompt = cfg["prompt_builder"](extracted_text)
        raw_html = generate_content(
            prompt=prompt,
            key_env_var=cfg["key_env_var"],
        )
        html_output = strip_code_fences(raw_html)
        if mode == "question_paper" and html_output:
            html_output = normalize_question_paper_html(html_output)
        if not html_output:
            return (
                jsonify(
                    {
                        "status": "error",
                        "message": "Could not generate study content. Please check API key or quota.",
                    }
                ),
                502,
            )

        user_id = session.get("id")
        source_filename = _format_source_filenames(source_names)
        saved_material = None
        conn = get_db()
        try:
            with conn.cursor() as cur:
                _ensure_study_materials_table(cur)
                cur.execute(
                    """
                    INSERT INTO study_materials (user_id, mode, source_filename, html_content)
                    VALUES (%s, %s, %s, %s)
                    RETURNING material_id, mode, source_filename, html_content, created_at
                    """,
                    (user_id, mode, source_filename, html_output),
                )
                saved_row = cur.fetchone()
            conn.commit()
            if saved_row:
                saved_material = _serialize_material(saved_row)
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

        return (
            jsonify(
                {
                    "status": "success",
                    "mode": mode,
                    "fileCount": len(source_names),
                    "sourceFilenames": source_names,
                    "html": html_output,
                    "material": saved_material,
                }
            ),
            200,
        )
    except GeminiTransientError as exc:
        return jsonify({"status": "error", "message": str(exc)}), 503
    except ValueError as exc:
        return server_error(logger, f"study_{mode}_config", exc)
    except Exception as exc:
        return server_error(logger, f"study_{mode}", exc)


@study_bp.post("/summary")
@login_required
def generate_summary():
    return _handle_study_generation("summary")


@study_bp.post("/question-paper")
@login_required
def generate_question_paper():
    return _handle_study_generation("question_paper")


@study_bp.post("/longqa")
@login_required
def generate_longqa():
    return _handle_study_generation("longqa")


@study_bp.post("/flashcards")
@login_required
def generate_flashcards():
    return _handle_study_generation("flashcards")


@study_bp.post("/generate-pdf")
@login_required
def generate_pdf():
    """Convert generated HTML study content into a downloadable PDF document."""
    data = request.get_json(silent=True) or {}
    html_content = (data.get("htmlContent") or "").strip()
    heading = (data.get("heading") or "ExamPlify Document").strip()
    filename = sanitize_pdf_filename(data.get("filename"), default="Examplify_Output.pdf")

    if not html_content:
        return jsonify({"status": "error", "message": "No HTML content provided."}), 400

    try:
        pdf_bytes = html_to_pdf_bytes(html_content, heading=heading)
        response = make_response(pdf_bytes)
        response.headers["Content-Type"] = "application/pdf"
        response.headers["Content-Disposition"] = f'attachment; filename="{filename}"'
        return response
    except Exception as exc:
        return server_error(logger, "generate_pdf", exc, "Error generating PDF document.")


@study_bp.get("/history")
@login_required
def list_study_history():
    """Return the authenticated user's recent generated study materials."""
    user_id = session.get("id")
    conn = get_db()
    try:
        with conn.cursor() as cur:
            _ensure_study_materials_table(cur)
            cur.execute(
                """
                SELECT material_id, mode, source_filename, html_content, created_at
                FROM study_materials
                WHERE user_id = %s
                ORDER BY created_at DESC, material_id DESC
                LIMIT 20
                """,
                (user_id,),
            )
            rows = cur.fetchall()
        conn.commit()
        materials = [_serialize_material(r) for r in rows]
        return jsonify({"status": "success", "materials": materials}), 200
    except Exception as exc:
        conn.rollback()
        return server_error(logger, "study_db_route", exc)
    finally:
        conn.close()


@study_bp.delete("/history/<int:material_id>")
@login_required
def delete_study_material(material_id: int):
    """Delete a saved study material owned by the authenticated user."""
    user_id = session.get("id")
    conn = get_db()
    try:
        with conn.cursor() as cur:
            _ensure_study_materials_table(cur)
            cur.execute(
                """
                DELETE FROM study_materials
                WHERE material_id = %s AND user_id = %s
                RETURNING material_id
                """,
                (material_id, user_id),
            )
            deleted = cur.fetchone()
        if not deleted:
            return jsonify({"status": "error", "message": "Study material not found."}), 404
        conn.commit()
        return jsonify({"status": "success", "message": "Study material deleted."}), 200
    except Exception as exc:
        conn.rollback()
        return server_error(logger, "study_db_route", exc)
    finally:
        conn.close()
