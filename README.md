# ExamPlify — Backend

Modular Flask REST API (`auth`, `study`, `scheduler`, `quiz`, `results`) with PyMuPDF PDF extraction, `xhtml2pdf` export, PostgreSQL persistence, and Google Gemini AI integration.

## Prerequisites

- Python 3.11+
- PostgreSQL

## Setup & Run (Local Development)

1. **Create database & schema:**
```bash
createdb examplify
psql -d examplify -f db/schema.sql
```

2. **Create virtual environment & install dependencies:**
```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

3. **Configure environment variables:**
```bash
cp .env.example .env
# Edit .env and set GEMINI_API_KEY, SECRET_KEY, DATABASE_URL, and FRONTEND_ORIGIN
```

4. **Start the server:**
```bash
python app.py
```

The API runs on `http://127.0.0.1:5050` by default.

## Environment Notes for Separate Hosting

- `FRONTEND_ORIGIN`: Set to your deployed frontend URL (comma-separated for multiple origins, e.g. `http://localhost:5173,https://your-app.vercel.app`).
- If frontend and backend are hosted on different domains over HTTPS, also set:
  - `SESSION_COOKIE_SAMESITE=None`
  - `SESSION_COOKIE_SECURE=true`

## Run Tests

```bash
.venv/bin/pytest -v tests
```
