"""Pure-Python HTML-to-PDF conversion using xhtml2pdf."""

from io import BytesIO
import re
from xhtml2pdf import pisa


PDF_STYLESHEET = """
<style>
  @page {
    size: A4;
    margin: 18mm;
  }
  body {
    margin: 0;
    padding: 0;
    font-family: Helvetica, Arial, sans-serif;
    font-size: 11pt;
    line-height: 1.5;
    color: #111827;
    background-color: #ffffff;
  }
  .pdf-container {
    width: 100%;
    color: #111827;
    background-color: #ffffff;
  }
  .doc-title {
    text-align: center;
    font-size: 20pt;
    font-weight: bold;
    color: #111827;
    margin: 0 0 12px 0;
  }
  h1 {
    text-align: center;
    font-size: 16pt;
    color: #111827;
    margin: 12px 0;
  }
  h2 {
    font-size: 13pt;
    color: #1f2937;
    margin: 14px 0 6px 0;
    border-bottom: 1px solid #d1d5db;
    padding-bottom: 4px;
  }
  h5, .card-title {
    font-size: 11pt;
    font-weight: bold;
    color: #111827;
    margin: 0 0 4px 0;
  }
  p, .card-text {
    font-size: 10.5pt;
    line-height: 1.45;
    margin: 0 0 8px 0;
    color: #1f2937;
  }
  ul, ol {
    margin: 4px 0 10px 18px;
    padding: 0;
  }
  li {
    margin-bottom: 5px;
  }
  ul.questions, ol.questions {
    list-style-type: none;
    margin: 0;
    padding: 0;
  }
  ul.questions li, ol.questions li {
    margin-bottom: 8px;
    padding: 0;
    border: none;
  }
  .q-num {
    font-weight: bold;
    color: #111827;
    border: none;
    padding: 0;
  }
  section {
    margin-bottom: 14px;
    padding: 10px 12px;
    border: 1px solid #d1d5db;
    background-color: #ffffff;
  }
  .card {
    margin-bottom: 10px;
    padding: 10px 12px;
    border: 1px solid #d1d5db;
    background-color: #ffffff;
  }
  .meta {
    text-align: center;
    font-size: 10pt;
    color: #4b5563;
    margin-bottom: 12px;
  }
  .marks {
    font-weight: bold;
    color: #4b5563;
    margin-left: 6px;
    border: none;
    padding: 0;
  }
  table {
    width: 100%;
    margin-top: 10px;
    font-size: 9.5pt;
  }
  th, td {
    border: 1px solid #d1d5db;
    padding: 6px 8px;
    text-align: left;
    vertical-align: top;
  }
  th {
    background-color: #1e293b;
    color: #ffffff;
    font-weight: bold;
  }
</style>
"""


_QUESTIONS_LIST_RE = re.compile(
    r"""(<(?:ul|ol)\b[^>]*class=["'][^"']*\bquestions\b[^"']*["'][^>]*>)(.*?)(</(?:ul|ol)>)""",
    flags=re.IGNORECASE | re.DOTALL,
)
_QUESTION_ITEM_RE = re.compile(r"""(<li\b[^>]*>)(.*?)(</li>)""", flags=re.IGNORECASE | re.DOTALL)
_QUESTION_SPAN_RE = re.compile(
    r"""(<span\b[^>]*class=["'][^"']*\bquestion\b[^"']*["'][^>]*>)(.*?)(</span>)""",
    flags=re.IGNORECASE | re.DOTALL,
)
_LEADING_Q_NUM_RE = re.compile(
    r"""^\s*(?:<span\b[^>]*class=["'][^"']*\bq-num\b[^"']*["'][^>]*>.*?</span>\s*|"""
    r"""(?:<(?:strong|b|span)[^>]*>\s*)?(?:[A-Za-z]{1,2}\s*)?\d+\s*[.):\-]\s*(?:</(?:strong|b|span)>\s*)?)""",
    flags=re.IGNORECASE | re.DOTALL,
)


_Q_NUM_SPAN_RE = re.compile(
    r"""^\s*<span\b[^>]*class=["'][^"']*\bq-num\b[^"']*["'][^>]*>.*?</span>\s*""",
    flags=re.IGNORECASE | re.DOTALL,
)


def _strip_leading_question_prefix(text: str) -> str:
    """Remove any A1/B1/C1/1. prefixes (including stacked prefixes) from a question."""
    result = text
    for _ in range(3):
        updated = _LEADING_Q_NUM_RE.sub("", result, count=1)
        if updated == result:
            break
        result = updated
    return result.lstrip()


def normalize_question_paper_html(html_content: str) -> str:
    """Normalize question paper lists so both web and PDF show only 1., 2., 3., ... without bullets."""
    if not html_content or "questions" not in html_content.lower():
        return html_content

    cleaned = re.sub(
        r"[uo]?l?\.questions\s*(?:>\s*)?li\s*::?\s*before\s*\{[^}]*\}",
        "",
        html_content,
        flags=re.IGNORECASE | re.DOTALL,
    )

    def _rewrite_list(list_match: re.Match) -> str:
        open_tag, list_body, close_tag = list_match.groups()
        counter = 0

        def _rewrite_li(li_match: re.Match) -> str:
            nonlocal counter
            li_open, li_inner, li_close = li_match.groups()
            counter += 1
            num_html = f'<span class="q-num">{counter}.</span> '
            body_without_num = _Q_NUM_SPAN_RE.sub("", li_inner, count=1)

            if _QUESTION_SPAN_RE.search(body_without_num):
                updated_inner = _QUESTION_SPAN_RE.sub(
                    lambda sm: f"{num_html}{sm.group(1)}{_strip_leading_question_prefix(sm.group(2))}{sm.group(3)}",
                    body_without_num,
                    count=1,
                )
            else:
                updated_inner = f"{num_html}{_strip_leading_question_prefix(body_without_num)}"
            return f"{li_open}{updated_inner}{li_close}"

        return f"{open_tag}{_QUESTION_ITEM_RE.sub(_rewrite_li, list_body)}{close_tag}"

    return _QUESTIONS_LIST_RE.sub(_rewrite_list, cleaned)


def _extract_body_html(html_content: str) -> str:
    """Extract inner <body> markup if a full HTML5 document was supplied."""
    match = re.search(r"<body[^>]*>(.*)</body>", html_content, flags=re.IGNORECASE | re.DOTALL)
    if match:
        inner = match.group(1)
    else:
        inner = html_content
    # Remove any embedded <style> or <script> tags so xhtml2pdf uses clean print CSS.
    inner = re.sub(r"<style[^>]*>.*?</style>", "", inner, flags=re.IGNORECASE | re.DOTALL)
    inner = re.sub(r"<script[^>]*>.*?</script>", "", inner, flags=re.IGNORECASE | re.DOTALL)
    return inner.strip()


def html_to_pdf_bytes(html_content: str, heading: str = "ExamPlify Document") -> bytes:
    """Convert HTML content into a clean print-ready PDF byte stream."""
    if not html_content or not html_content.strip():
        raise ValueError("HTML content is empty")

    body_html = _extract_body_html(normalize_question_paper_html(html_content))
    full_html = f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8" />
{PDF_STYLESHEET}
</head>
<body>
  <div class="pdf-container">
    <div class="doc-title">{heading}</div>
    {body_html}
  </div>
</body>
</html>"""

    output = BytesIO()
    pisa_status = pisa.CreatePDF(src=full_html, dest=output, encoding="utf-8")
    if pisa_status.err:
        raise RuntimeError(f"PDF generation failed with {pisa_status.err} error(s)")
    return output.getvalue()
