"""Registered TAR -> digital diploma (PDF) -> verification.

1. Paper diplomas (in Kosovo) have no QR code: the issue page reads the printed text of a
   scan or photo and fills in the form (app/static/js/issue-scan.js).
2. After registration the page generates the digital diploma: a PDF that looks like the
   diploma, shows the verification QR, and carries inside it
     - diploma.json : the exact JSON registered as version 1 of the TAR, and
     - the TAR ID   : in the PDF keywords ("TAR:<id>") and in an attachment tar.txt.
3. The employer uploads that PDF with the TAR ID; the verifier takes diploma.json out of it
   and checks its SHA-256(JCS) against the checksum in the TAR's smart contract.
"""
import io
import json
from pathlib import Path

from fpdf import FPDF
from pypdf import PdfReader

DIPLOMA_FIELDS = ("diplomaNumber", "holder", "institution", "faculty",
                  "program", "degree", "graduationDate", "grade")
ATTACHMENT = "diploma.json"
TAR_ATTACHMENT = "tar.txt"
KEYWORD_PREFIX = "TAR:"


# ---------- 2. digital diploma (PDF) ----------

FONTS = Path("C:/Windows/Fonts")
NAVY, MUTED, INK = (12, 27, 51), (102, 112, 133), (16, 24, 40)


def _fonts(pdf: FPDF) -> tuple:
    """Unicode fonts when available (ë, ç, ...); otherwise the core fonts."""
    try:
        pdf.add_font("Sans", "", FONTS / "arial.ttf")
        pdf.add_font("Sans", "B", FONTS / "arialbd.ttf")
        pdf.add_font("Serif", "B", FONTS / "georgiab.ttf")
        pdf.add_font("Mono", "", FONTS / "consola.ttf")
        return "Sans", "Serif", "Mono"
    except (OSError, RuntimeError, FileNotFoundError):
        return "Helvetica", "Times", "Courier"


def make_pdf(payload: dict, tar_id: str, checksum: str, verify_url: str, qr_png: Path) -> bytes:
    """The digital diploma: A4 landscape, verification QR, diploma.json and TAR ID inside."""
    pdf = FPDF(orientation="L", format="A4")
    pdf.set_auto_page_break(False)
    sans, serif, mono = _fonts(pdf)
    pdf.set_title(f"Diploma {payload['diplomaNumber']} - {payload['holder']}")
    pdf.set_author(payload["institution"])
    pdf.set_subject("Digital diploma")
    pdf.set_keywords(f"{KEYWORD_PREFIX}{tar_id}")
    pdf.set_creator("DiplomaCheck")
    pdf.add_page()
    W, H = pdf.w, pdf.h

    # frame
    pdf.set_draw_color(*NAVY)
    pdf.set_line_width(1.2)
    pdf.rect(10, 10, W - 20, H - 20)
    pdf.set_line_width(0.3)
    pdf.rect(14, 14, W - 28, H - 28)

    def center(text, font, style, size, y, color=INK):
        pdf.set_font(font, style, size)
        pdf.set_text_color(*color)
        pdf.set_xy(20, y)
        pdf.cell(W - 40, size * 0.5, text, align="C")

    center(payload["institution"].upper(), sans, "B", 15, 30, MUTED)
    center(payload["faculty"], sans, "", 11, 40, MUTED)
    center("This certifies that", sans, "", 12, 62, MUTED)
    center(payload["holder"], serif, "B", 34, 74)
    center("has completed the program", sans, "", 12, 98, MUTED)
    center(payload["program"], serif, "B", 22, 108)
    center(payload["degree"], sans, "", 13, 122, MUTED)

    # facts
    facts = [("Graduation date", payload["graduationDate"]), ("Grade", payload["grade"]),
             ("Diploma no.", payload["diplomaNumber"])]
    col = (W - 120) / 3
    for i, (label, value) in enumerate(facts):
        x = 30 + i * col
        pdf.set_xy(x, 140)
        pdf.set_font(sans, "", 9)
        pdf.set_text_color(*MUTED)
        pdf.cell(col, 5, label, align="C")
        pdf.set_xy(x, 146)
        pdf.set_font(sans, "B", 13)
        pdf.set_text_color(*INK)
        pdf.cell(col, 7, value, align="C")

    # verification block
    pdf.image(str(qr_png), x=W - 62, y=H - 72, w=42, h=42)
    pdf.set_font(sans, "B", 8)
    pdf.set_text_color(*INK)
    pdf.set_xy(W - 66, H - 30)
    pdf.cell(50, 4, "Scan to verify", align="C")
    pdf.set_draw_color(220, 224, 230)
    pdf.line(24, H - 48, W - 72, H - 48)
    rows = [("Verification ID", tar_id), ("Check online", verify_url)]
    if payload.get("accreditation"):
        rows.append(("Accredited by", f"KAA · {payload['accreditation']}"))
    y = H - 45
    for label, value in rows:
        pdf.set_xy(24, y)
        pdf.set_font(sans, "", 8)
        pdf.set_text_color(*MUTED)
        pdf.cell(26, 4.5, label)
        pdf.set_font(mono, "", 7.5)
        pdf.set_text_color(*INK)
        pdf.multi_cell(W - 120, 4.5, value)
        y = pdf.get_y() + 1
    pdf.set_xy(24, H - 24)
    pdf.set_font(sans, "", 7.5)
    pdf.set_text_color(*MUTED)
    pdf.multi_cell(W - 120, 4, "To check that this diploma is authentic, scan the QR code, or upload this PDF "
                   "together with its verification ID on the verification page. Any change makes the check fail.")

    body = json.dumps(payload, indent=2, ensure_ascii=False).encode("utf-8")
    pdf.embed_file(bytes=body, basename=ATTACHMENT, mime_type="application/json",
                   desc="Diploma data registered as version 1 of the TAR")
    pdf.embed_file(bytes=tar_id.encode(), basename=TAR_ATTACHMENT, mime_type="text/plain",
                   desc="TAR ID of this diploma")
    return bytes(pdf.output())


# ---------- 3. verification: read the PDF back ----------

def read_pdf(data: bytes) -> tuple:
    """PDF bytes -> (diploma dict, tar_id or None). Raises ValueError if it is not ours."""
    try:
        reader = PdfReader(io.BytesIO(data))
        attachments = reader.attachments
    except Exception as exc:  # pypdf raises many kinds of errors on broken files
        raise ValueError("The PDF could not be read.") from exc
    if ATTACHMENT not in attachments:
        raise ValueError("This PDF is not a DiplomaCheck digital diploma (it has no diploma.json inside). "
                         "Download the digital diploma from the university's diploma page.")
    try:
        diploma = json.loads(attachments[ATTACHMENT][0].decode("utf-8-sig"))
    except ValueError as exc:
        raise ValueError("The diploma data inside the PDF is damaged.") from exc
    if not isinstance(diploma, dict):
        raise ValueError("The diploma data inside the PDF is damaged.")

    tar_id = None
    if TAR_ATTACHMENT in attachments:
        tar_id = attachments[TAR_ATTACHMENT][0].decode("utf-8").strip()
    else:
        keywords = (reader.metadata or {}).get("/Keywords", "") or ""
        if keywords.startswith(KEYWORD_PREFIX):
            tar_id = keywords[len(KEYWORD_PREFIX):].strip()
    return diploma, tar_id
