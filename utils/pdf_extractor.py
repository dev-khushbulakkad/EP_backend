"""PDF text extraction using PyMuPDF."""

import pymupdf


def extract_pdf_text(file_source, max_chars: int = 12000) -> str:
    """Extract readable text from an uploaded PDF file, stream, or raw bytes."""
    if hasattr(file_source, "read"):
        if hasattr(file_source, "seek"):
            file_source.seek(0)
        raw_bytes = file_source.read()
    elif isinstance(file_source, (bytes, bytearray)):
        raw_bytes = bytes(file_source)
    else:
        raise ValueError("Unsupported PDF source type")

    if not raw_bytes:
        return ""

    text_parts: list[str] = []
    with pymupdf.open(stream=raw_bytes, filetype="pdf") as doc:
        for page in doc:
            page_text = page.get_text("text")
            if page_text:
                text_parts.append(page_text)

    combined = "\n".join(text_parts).strip()
    if max_chars and len(combined) > max_chars:
        return combined[:max_chars]
    return combined
