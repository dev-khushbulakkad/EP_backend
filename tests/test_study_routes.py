"""Tests for AI study material generation, persistence, and PDF export routes (/api/study/*)."""

import datetime
from io import BytesIO
import sys
from pathlib import Path
import pytest

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app import create_app
import routes.study_routes as study_routes_module


class FakeStudyCursor:
    """In-memory cursor simulating study_materials persistence."""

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
        materials = self.store["materials"]

        if q.startswith("INSERT INTO study_materials"):
            user_id, mode, source_filename, html_content = params
            mid = len(materials) + 1
            row = {
                "material_id": mid,
                "user_id": user_id,
                "mode": mode,
                "source_filename": source_filename,
                "html_content": html_content,
                "created_at": datetime.datetime(2026, 12, 2, 17, 45, 0),
            }
            materials.append(row)
            self._one = row.copy()
        elif q.startswith("SELECT material_id, mode, source_filename, html_content, created_at FROM study_materials"):
            user_id = params[0]
            rows = [m.copy() for m in materials if m["user_id"] == user_id]
            rows.sort(key=lambda r: (r["created_at"], r["material_id"]), reverse=True)
            self._many = rows[:20]
        elif q.startswith("DELETE FROM study_materials"):
            mid, uid = params
            match = next(
                (m for m in materials if m["material_id"] == mid and m["user_id"] == uid),
                None,
            )
            if match:
                materials.remove(match)
                self._one = {"material_id": mid}
            else:
                self._one = None

    def fetchone(self):
        return self._one

    def fetchall(self):
        return self._many


class FakeStudyConnection:
    def __init__(self, store: dict):
        self.store = store

    def cursor(self):
        return FakeStudyCursor(self.store)

    def commit(self):
        pass

    def rollback(self):
        pass

    def close(self):
        pass


@pytest.fixture
def client(monkeypatch):
    store = {"materials": []}
    monkeypatch.setattr(study_routes_module, "_STUDY_TABLE_ENSURED", False)
    monkeypatch.setattr(study_routes_module, "get_db", lambda: FakeStudyConnection(store))

    app = create_app({"TESTING": True, "SECRET_KEY": "test-secret"})

    def fake_generate_content(prompt: str, model: str | None = None, key_env_var=None):
        return f"```html\n<!DOCTYPE html><html><body><h1>Generated ({key_env_var})</h1><p>Len={len(prompt)}</p></body></html>\n```"

    monkeypatch.setattr(study_routes_module, "generate_content", fake_generate_content)

    with app.test_client() as test_client:
        with test_client.session_transaction() as sess:
            sess["id"] = 1
            sess["userid"] = "Khushbu_001"
        yield test_client


def test_study_requires_login():
    app = create_app({"TESTING": True, "SECRET_KEY": "test-secret"})
    with app.test_client() as unauth_client:
        res = unauth_client.post("/api/study/summary")
        assert res.status_code == 401


@pytest.mark.parametrize(
    "endpoint,expected_key",
    [
        ("/api/study/summary", "GEMINI_SUMMARY_KEY"),
        ("/api/study/question-paper", "GEMINI_QUESTION_PAPER_KEY"),
        ("/api/study/flashcards", "GEMINI_FLASHCARDS_KEY"),
        ("/api/study/longqa", "GEMINI_LONG_QUESTIONS_KEY"),
    ],
)
def test_study_endpoints_with_real_pdf(client, endpoint, expected_key):
    pdf_bytes = _make_pdf_bytes("ExamPlify study companion sample lecture notes on algorithms and data structures.")
    res = client.post(
        endpoint,
        data={"file": (BytesIO(pdf_bytes), "report.pdf")},
        content_type="multipart/form-data",
    )
    assert res.status_code == 200
    payload = res.get_json()
    assert payload["status"] == "success"
    assert expected_key in payload["html"]
    assert "```" not in payload["html"]
    assert payload["material"]["source_filename"] == "report.pdf"

    history_res = client.get("/api/study/history")
    assert history_res.status_code == 200
    items = history_res.get_json()["materials"]
    assert len(items) == 1
    assert items[0]["source_filename"] == "report.pdf"


def test_study_history_delete(client):
    pdf_bytes = _make_pdf_bytes("ExamPlify notes for history deletion test.")
    gen = client.post(
        "/api/study/summary",
        data={"file": (BytesIO(pdf_bytes), "notes.pdf")},
        content_type="multipart/form-data",
    )
    mid = gen.get_json()["material"]["material_id"]

    del_res = client.delete(f"/api/study/history/{mid}")
    assert del_res.status_code == 200
    assert client.get("/api/study/history").get_json()["materials"] == []


def test_study_missing_file(client):
    res = client.post("/api/study/summary")
    assert res.status_code == 400


def _make_pdf_bytes(text: str) -> bytes:
    import pymupdf

    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_text((72, 72), text)
    return doc.tobytes()


def test_study_multi_file_upload_combines_up_to_5_pdfs(client, monkeypatch):
    captured = {}

    def fake_capture(prompt: str, model: str | None = None, key_env_var=None):
        captured["prompt"] = prompt
        return "<html><body><h1>Combined Unit Summary</h1></body></html>"

    monkeypatch.setattr(study_routes_module, "generate_content", fake_capture)

    res = client.post(
        "/api/study/summary",
        data={
            "files": [
                (BytesIO(_make_pdf_bytes("Python variables and types.")), "Unit1_Part1.pdf"),
                (BytesIO(_make_pdf_bytes("Python for and while loops.")), "Unit1_Part2.pdf"),
                (BytesIO(_make_pdf_bytes("Python functions and modules.")), "Unit1_Part3.pdf"),
            ]
        },
        content_type="multipart/form-data",
    )
    assert res.status_code == 200
    payload = res.get_json()
    assert payload["fileCount"] == 3
    assert payload["sourceFilenames"] == ["Unit1_Part1.pdf", "Unit1_Part2.pdf", "Unit1_Part3.pdf"]
    assert payload["material"]["source_filename"] == "Unit1_Part1.pdf, Unit1_Part2.pdf, Unit1_Part3.pdf"
    assert "Source File 1: Unit1_Part1.pdf" in captured["prompt"]
    assert "Source File 2: Unit1_Part2.pdf" in captured["prompt"]
    assert "Source File 3: Unit1_Part3.pdf" in captured["prompt"]
    assert "Python variables and types." in captured["prompt"]
    assert "Python for and while loops." in captured["prompt"]
    assert "Python functions and modules." in captured["prompt"]


def test_study_rejects_more_than_5_files(client):
    six_files = [
        (BytesIO(_make_pdf_bytes(f"Topic {i}")), f"part_{i}.pdf")
        for i in range(1, 7)
    ]
    res = client.post(
        "/api/study/summary",
        data={"files": six_files},
        content_type="multipart/form-data",
    )
    assert res.status_code == 400
    assert "maximum of 5" in res.get_json()["message"].lower()


def test_generate_pdf_endpoint(client):
    res = client.post(
        "/api/study/generate-pdf",
        json={
            "htmlContent": "<h1>Summary</h1><section><h2>Unit 1</h2><p>Python basics.</p></section>"
        },
    )
    assert res.status_code == 200
    assert res.headers["Content-Type"] == "application/pdf"
    assert res.data.startswith(b"%PDF")


def test_question_paper_numbering_normalized_in_web_and_pdf(client):
    import pymupdf
    from utils.pdf_generator import normalize_question_paper_html

    legacy_html = """<!DOCTYPE html><html><head><style>
    ul.questions>li::before { counter-increment: q; content: counter(q) ". "; }
    </style></head><body>
    <section><h2>SECTION A</h2><ul class="questions">
      <li><span class="question">A1. Short Q1</span><span class="marks">(2 marks)</span></li>
      <li><span class="question">A2. Short Q2</span><span class="marks">(2 marks)</span></li>
    </ul></section>
    <section><h2>SECTION B</h2><ul class="questions">
      <li><span class="question">B1. Med Q1</span><span class="marks">(8 marks)</span></li>
      <li><span class="question">1. B2. Med Q2</span><span class="marks">(8 marks)</span></li>
    </ul></section></body></html>"""

    normalized = normalize_question_paper_html(legacy_html)
    assert normalized == normalize_question_paper_html(normalized)
    assert "::before" not in normalized
    assert "A1." not in normalized
    assert "B1." not in normalized
    assert "B2." not in normalized
    assert '<span class="q-num">1.</span> <span class="question">Short Q1</span>' in normalized
    assert '<span class="q-num">2.</span> <span class="question">Short Q2</span>' in normalized
    assert '<span class="q-num">1.</span> <span class="question">Med Q1</span>' in normalized
    assert '<span class="q-num">2.</span> <span class="question">Med Q2</span>' in normalized

    pdf_res = client.post("/api/study/generate-pdf", json={"htmlContent": legacy_html})
    assert pdf_res.status_code == 200
    doc = pymupdf.open(stream=pdf_res.data, filetype="pdf")
    pdf_text = "\n".join(page.get_text() for page in doc)
    assert "1. Short Q1" in pdf_text
    assert "2. Short Q2" in pdf_text
    assert "1. Med Q1" in pdf_text
    assert "2. Med Q2" in pdf_text
    assert "A1." not in pdf_text
    assert "B1." not in pdf_text
    assert "\u2022" not in pdf_text


def test_gemini_retry_on_transient_503(monkeypatch):
    import utils.gemini_client as gc

    attempts = {"count": 0}

    class FakeModels:
        def generate_content(self, model, contents):
            attempts["count"] += 1
            if attempts["count"] < 2:
                raise RuntimeError("503 UNAVAILABLE: high demand")

            class Resp:
                text = "OK after retry"

            return Resp()

    class FakeClient:
        models = FakeModels()

    monkeypatch.setattr(gc, "get_gemini_client", lambda key_env_var=None: FakeClient())
    monkeypatch.setattr(gc.time, "sleep", lambda s: None)

    result = gc.generate_content("hello")
    assert result == "OK after retry"
    assert attempts["count"] == 2


def test_gemini_fallback_to_healthy_model_on_503(monkeypatch):
    import utils.gemini_client as gc

    called_models = []

    class FakeModels:
        def generate_content(self, model, contents):
            called_models.append(model)
            if model == "gemini-3.8-flash":
                raise RuntimeError("503 UNAVAILABLE: high demand")

            class Resp:
                text = f"OK from {model}"

            return Resp()

    class FakeClient:
        models = FakeModels()

    monkeypatch.setattr(gc, "get_gemini_client", lambda key_env_var=None: FakeClient())
    monkeypatch.setattr(gc.time, "sleep", lambda s: None)

    result = gc.generate_content("hello", model="gemini-3.8-flash")
    assert result == "OK from gemini-3.6-flash"
    assert called_models == ["gemini-3.8-flash", "gemini-3.8-flash", "gemini-3.6-flash"]
