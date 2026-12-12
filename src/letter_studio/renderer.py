from __future__ import annotations

import asyncio
import os
import shutil
import tempfile
import unicodedata
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from docx import Document
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Cm, Pt, RGBColor

from letter_studio.config import CandidateIdentity
from letter_studio.llm.base import CoverLetterDraft

_FR_MONTHS = (
    "janvier",
    "février",
    "mars",
    "avril",
    "mai",
    "juin",
    "juillet",
    "août",
    "septembre",
    "octobre",
    "novembre",
    "décembre",
)

_EN_MONTHS = (
    "January",
    "February",
    "March",
    "April",
    "May",
    "June",
    "July",
    "August",
    "September",
    "October",
    "November",
    "December",
)

_ACCENT = RGBColor(0x1F, 0x2F, 0x3A)
_MUTED = RGBColor(0x52, 0x60, 0x6D)
_TEXT = RGBColor(0x1A, 0x20, 0x2C)


class RenderError(RuntimeError):
    """Raised when DOCX or PDF rendering fails."""


def _fold_name(text: str) -> str:
    norm = unicodedata.normalize("NFKD", text)
    ascii_s = "".join(ch for ch in norm if not unicodedata.combining(ch))
    return " ".join(ascii_s.lower().split())


def _strip_trailing_signature(closing: str, full_name: str) -> str:
    target = _fold_name(full_name)
    lines = closing.rstrip().splitlines()
    while lines and (not lines[-1].strip() or _fold_name(lines[-1]) == target):
        lines.pop()
    return "\n".join(lines).strip()


def format_swiss_date(language: str, *, now: datetime | None = None) -> str:
    dt = now or datetime.now(ZoneInfo("Europe/Zurich"))
    if language == "fr":
        day = "1er" if dt.day == 1 else str(dt.day)
        month = _FR_MONTHS[dt.month - 1]
        return f"Renens, le {day} {month} {dt.year}"
    month = _EN_MONTHS[dt.month - 1]
    return f"Renens, {dt.day} {month} {dt.year}"


def _add_bottom_border(paragraph, color_hex: str = "CBD5E1") -> None:
    p_pr = paragraph._p.get_or_add_pPr()
    p_bdr = OxmlElement("w:pBdr")
    bottom = OxmlElement("w:bottom")
    bottom.set(qn("w:val"), "single")
    bottom.set(qn("w:sz"), "6")
    bottom.set(qn("w:space"), "6")
    bottom.set(qn("w:color"), color_hex)
    p_bdr.append(bottom)
    p_pr.append(p_bdr)


def render_docx(
    out_path: Path,
    identity: CandidateIdentity,
    draft: CoverLetterDraft,
    *,
    font_name: str = "Liberation Sans",
    now: datetime | None = None,
) -> Path:
    out_path.parent.mkdir(parents=True, exist_ok=True)
    doc = Document()

    section = doc.sections[0]
    section.page_width = Cm(21.0)
    section.page_height = Cm(29.7)
    section.top_margin = Cm(2.0)
    section.bottom_margin = Cm(2.0)
    section.left_margin = Cm(2.1)
    section.right_margin = Cm(2.1)

    normal = doc.styles["Normal"]
    normal.font.name = font_name
    normal.font.size = Pt(10.5)
    normal.font.color.rgb = _TEXT

    # Sender header matching CV visual style
    p_name = doc.add_paragraph()
    p_name.paragraph_format.space_before = Pt(0)
    p_name.paragraph_format.space_after = Pt(2)
    r_name = p_name.add_run(identity.full_name)
    r_name.bold = True
    r_name.font.name = font_name
    r_name.font.size = Pt(16)
    r_name.font.color.rgb = _ACCENT

    contact_parts = [identity.location, identity.email]
    if identity.phone:
        contact_parts.append(identity.phone)
    if identity.github:
        contact_parts.append(identity.github)
    if identity.linkedin:
        contact_parts.append(identity.linkedin)

    p_contact = doc.add_paragraph()
    p_contact.paragraph_format.space_before = Pt(0)
    p_contact.paragraph_format.space_after = Pt(14)
    r_contact = p_contact.add_run("  |  ".join(contact_parts))
    r_contact.font.name = font_name
    r_contact.font.size = Pt(9.0)
    r_contact.font.color.rgb = _MUTED
    _add_bottom_border(p_contact)

    # Right-aligned date
    p_date = doc.add_paragraph()
    p_date.alignment = WD_ALIGN_PARAGRAPH.RIGHT
    p_date.paragraph_format.space_before = Pt(4)
    p_date.paragraph_format.space_after = Pt(12)
    r_date = p_date.add_run(format_swiss_date(draft.language, now=now))
    r_date.font.name = font_name
    r_date.font.size = Pt(10.0)
    r_date.font.color.rgb = _MUTED

    # Recipient block
    recipient = draft.recipient_lines or [draft.company_name]
    for idx, line in enumerate(recipient):
        p_rec = doc.add_paragraph()
        p_rec.paragraph_format.space_before = Pt(0)
        p_rec.paragraph_format.space_after = Pt(14 if idx == len(recipient) - 1 else 1)
        r_rec = p_rec.add_run(line)
        r_rec.bold = idx == 0
        r_rec.font.name = font_name
        r_rec.font.size = Pt(10.5)

    # Subject line
    p_subj = doc.add_paragraph()
    p_subj.paragraph_format.space_before = Pt(2)
    p_subj.paragraph_format.space_after = Pt(12)
    r_subj = p_subj.add_run(draft.subject)
    r_subj.bold = True
    r_subj.font.name = font_name
    r_subj.font.size = Pt(10.5)
    r_subj.font.color.rgb = _ACCENT

    # Salutation
    p_sal = doc.add_paragraph()
    p_sal.paragraph_format.space_before = Pt(0)
    p_sal.paragraph_format.space_after = Pt(8)
    r_sal = p_sal.add_run(draft.salutation)
    r_sal.font.name = font_name
    r_sal.font.size = Pt(10.5)

    # Body paragraphs
    for para in draft.paragraphs:
        p = doc.add_paragraph()
        p.alignment = WD_ALIGN_PARAGRAPH.JUSTIFY
        p.paragraph_format.line_spacing = 1.15
        p.paragraph_format.space_before = Pt(0)
        p.paragraph_format.space_after = Pt(7)
        r = p.add_run(para.strip())
        r.font.name = font_name
        r.font.size = Pt(10.2)

    # Closing + signature
    p_close = doc.add_paragraph()
    p_close.paragraph_format.space_before = Pt(4)
    p_close.paragraph_format.space_after = Pt(14)
    clean_closing = _strip_trailing_signature(draft.closing, identity.full_name) or draft.closing.strip()
    r_close = p_close.add_run(clean_closing)
    r_close.font.name = font_name
    r_close.font.size = Pt(10.5)

    p_sig = doc.add_paragraph()
    p_sig.paragraph_format.space_before = Pt(0)
    p_sig.paragraph_format.space_after = Pt(0)
    r_sig = p_sig.add_run(identity.full_name)
    r_sig.bold = True
    r_sig.font.name = font_name
    r_sig.font.size = Pt(10.5)
    r_sig.font.color.rgb = _ACCENT

    doc.save(str(out_path))
    return out_path


async def convert_docx_to_pdf(
    docx_path: Path,
    out_pdf_path: Path,
    *,
    libreoffice_bin: str = "soffice",
    timeout: float = 45.0,
) -> Path:
    if not docx_path.exists():
        raise RenderError(f"DOCX file missing for PDF conversion: {docx_path}")

    out_pdf_path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="lo_pdf_") as tmpdir:
        tmp_path = Path(tmpdir)
        profile_dir = tmp_path / "lo_profile"
        profile_dir.mkdir(parents=True, exist_ok=True)

        env = os.environ.copy()
        env["HOME"] = str(tmp_path)

        cmd = [
            libreoffice_bin,
            "--headless",
            "--nologo",
            "--nodefault",
            "--nofirststartwizard",
            f"-env:UserInstallation=file://{profile_dir}",
            "--convert-to",
            "pdf",
            "--outdir",
            str(tmp_path),
            str(docx_path),
        ]
        try:
            proc = await asyncio.create_subprocess_exec(
                *cmd,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                env=env,
            )
        except FileNotFoundError as exc:
            raise RenderError(f"LibreOffice binary not found: {libreoffice_bin!r}") from exc

        try:
            stdout_b, stderr_b = await asyncio.wait_for(proc.communicate(), timeout=timeout)
        except TimeoutError as exc:
            proc.kill()
            await proc.wait()
            raise RenderError(f"LibreOffice PDF conversion timed out after {timeout}s.") from exc

        generated_pdf = tmp_path / f"{docx_path.stem}.pdf"
        if proc.returncode != 0 or not generated_pdf.exists():
            err = (stderr_b or stdout_b).decode("utf-8", errors="replace")[:300]
            raise RenderError(f"LibreOffice PDF conversion failed: {err}")

        header = generated_pdf.read_bytes()[:5]
        if header != b"%PDF-":
            raise RenderError("Generated PDF failed %PDF- signature check.")

        shutil.move(str(generated_pdf), str(out_pdf_path))

    return out_pdf_path
