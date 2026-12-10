"""Turns a rendered HTML string into a PDF file, for documents and
statements the user wants to print or download (receipts, customer /
supplier statements, bank & cash book, etc).

Uses xhtml2pdf (pure Python, no system binary dependencies like
wkhtmltopdf/weasyprint need), so it works the same in the local dev
environment and on Railway without extra OS packages.
"""
from io import BytesIO

from xhtml2pdf import pisa


def html_to_pdf_bytes(html):
    """Render an HTML string to PDF bytes. Returns (pdf_bytes, had_errors)."""
    buf = BytesIO()
    result = pisa.CreatePDF(src=html, dest=buf, encoding="utf-8")
    buf.seek(0)
    return buf.read(), result.err
