"""
PDF documents attached to KTM-WDC emails: contracts, the facility approval certificate and the
insurance cover note. Built with reportlab (already a project dependency).
"""
from __future__ import annotations

import io
from datetime import datetime
from typing import Iterable, Optional
from xml.sax.saxutils import escape

from reportlab.lib import colors
from reportlab.lib.pagesizes import A4, landscape
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.pdfgen import canvas
from reportlab.platypus import Image, Paragraph, Preformatted, SimpleDocTemplate, Spacer, Table, TableStyle

NAVY = colors.HexColor("#0f172a")
ORANGE = colors.HexColor("#ea580c")
SLATE = colors.HexColor("#475569")


def _latin(text: str) -> str:
    # Built-in PDF fonts only cover Latin-1; replace anything else instead of failing.
    return str(text or "").encode("latin-1", "replace").decode("latin-1")


def _footer(c: canvas.Canvas, doc) -> None:
    c.saveState()
    c.setFont("Helvetica", 8)
    c.setFillColor(SLATE)
    c.drawString(18 * mm, 10 * mm, "KTM-WDC | Kathmandu Warehousing & Distribution Center")
    c.drawRightString(A4[0] - 18 * mm, 10 * mm, f"Page {doc.page}")
    c.restoreState()


def text_document_pdf(title: str, reference: str, body_text: str, details: Optional[Iterable[tuple]] = None) -> bytes:
    """Multi-page A4 PDF: heading, optional key/value table, then the full (monospace) text."""
    buf = io.BytesIO()
    doc = SimpleDocTemplate(buf, pagesize=A4, leftMargin=18 * mm, rightMargin=18 * mm,
                            topMargin=18 * mm, bottomMargin=18 * mm, title=_latin(title))
    styles = getSampleStyleSheet()
    h = ParagraphStyle("h", parent=styles["Title"], textColor=NAVY, fontSize=16, leading=20, spaceAfter=4)
    sub = ParagraphStyle("s", parent=styles["Normal"], textColor=SLATE, fontSize=9)
    mono = ParagraphStyle("m", fontName="Courier", fontSize=7.6, leading=9.6)
    story = [Paragraph(escape(_latin(title)), h), Paragraph(escape(_latin(reference)), sub), Spacer(1, 6 * mm)]
    if details:
        rows = [[_latin(k), _latin(v)] for k, v in details]
        t = Table(rows, colWidths=[55 * mm, 110 * mm])
        t.setStyle(TableStyle([
            ("FONT", (0, 0), (0, -1), "Helvetica-Bold", 9),
            ("FONT", (1, 0), (1, -1), "Helvetica", 9),
            ("BACKGROUND", (0, 0), (0, -1), colors.HexColor("#f1f5f9")),
            ("GRID", (0, 0), (-1, -1), 0.4, colors.HexColor("#cbd5e1")),
            ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ]))
        story += [t, Spacer(1, 6 * mm)]
    if body_text:
        story.append(Preformatted(_latin(body_text), mono, maxLineLength=110))
    doc.build(story, onFirstPage=_footer, onLaterPages=_footer)
    return buf.getvalue()


def facility_certificate_pdf(certificate_no: str, owner_name: str, warehouse_title: str, location: str,
                             total_sqft: float, space_type: str, issued_on: Optional[datetime] = None) -> bytes:
    """Single landscape page 'Certificate of Approved Storage Facility'."""
    issued_on = issued_on or datetime.now()
    buf = io.BytesIO()
    w, h = landscape(A4)
    c = canvas.Canvas(buf, pagesize=(w, h))
    c.setTitle("KTM-WDC Facility Approval Certificate")
    c.setStrokeColor(NAVY)
    c.setLineWidth(4)
    c.rect(12 * mm, 12 * mm, w - 24 * mm, h - 24 * mm)
    c.setStrokeColor(ORANGE)
    c.setLineWidth(1.2)
    c.rect(16 * mm, 16 * mm, w - 32 * mm, h - 32 * mm)

    c.setFillColor(NAVY)
    c.setFont("Helvetica-Bold", 30)
    c.drawCentredString(w / 2, h - 45 * mm, "CERTIFICATE OF APPROVAL")
    c.setFont("Helvetica", 13)
    c.setFillColor(SLATE)
    c.drawCentredString(w / 2, h - 55 * mm, "Approved Commercial Storage Facility  |  KTM-WDC Partner Network")

    c.setFillColor(colors.black)
    c.setFont("Helvetica", 13)
    c.drawCentredString(w / 2, h - 75 * mm, "This is to certify that the facility")
    c.setFont("Helvetica-Bold", 22)
    c.setFillColor(ORANGE)
    c.drawCentredString(w / 2, h - 88 * mm, _latin(warehouse_title)[:70])
    c.setFillColor(colors.black)
    c.setFont("Helvetica", 13)
    c.drawCentredString(w / 2, h - 99 * mm, _latin(f"located at {location}, owned by {owner_name},")[:110])
    c.drawCentredString(w / 2, h - 108 * mm,
                        _latin(f"has passed the KTM-WDC physical audit and is approved for commercial storage "
                               f"({total_sqft:,.0f} sq ft, {space_type.replace('_', ' ').title()}).")[:120])

    c.setFont("Helvetica", 11)
    c.drawString(30 * mm, 35 * mm, _latin(f"Certificate No: {certificate_no}"))
    c.drawString(30 * mm, 28 * mm, f"Issued on: {issued_on.strftime('%d %B %Y')}")
    c.line(w - 100 * mm, 38 * mm, w - 30 * mm, 38 * mm)
    c.drawCentredString(w - 65 * mm, 32 * mm, "KTM-WDC SuperAdmin")
    c.setFont("Helvetica", 8)
    c.setFillColor(SLATE)
    c.drawCentredString(w / 2, 20 * mm, "Digitally issued by KTM-WDC. Verify by contacting KTM-WDC with the certificate number.")
    c.showPage()
    c.save()
    return buf.getvalue()


def insurance_cover_note_pdf(policy, client_name: str, warehouse_title: str) -> bytes:
    """Cover note with policy details and the verification QR code."""
    buf = io.BytesIO()
    doc = SimpleDocTemplate(buf, pagesize=A4, leftMargin=18 * mm, rightMargin=18 * mm,
                            topMargin=18 * mm, bottomMargin=18 * mm, title="Stock Insurance Cover Note")
    styles = getSampleStyleSheet()
    h = ParagraphStyle("h", parent=styles["Title"], textColor=NAVY, fontSize=18, leading=22)
    p = ParagraphStyle("p", parent=styles["Normal"], fontSize=9, textColor=SLATE)
    start = policy.coverage_start_date.strftime("%d %b %Y") if policy.coverage_start_date else "-"
    end = policy.coverage_end_date.strftime("%d %b %Y") if policy.coverage_end_date else "-"
    rows = [
        ("Policy Number", policy.policy_number or "-"),
        ("Insured", client_name),
        ("Underwriter", policy.underwriter_name or "-"),
        ("Stored At", warehouse_title),
        ("Commodity", policy.commodity_type or "-"),
        ("Declared Value", f"NPR {float(policy.declared_valuation_npr or 0):,.2f}"),
        ("Covered Perils", policy.coverage_scope or "-"),
        ("Coverage Period", f"{start}  to  {end}"),
        ("Premium", f"NPR {float(policy.premium_amount_npr or 0):,.2f} ({float(policy.premium_rate_percent or 0):.2f}%)"),
        ("VAT 13%", f"NPR {float(policy.vat_13_percent or 0):,.2f}"),
        ("Total Payable", f"NPR {float(policy.total_payable_npr or 0):,.2f}"),
        ("Stock Summary", (policy.stock_manifest_summary or "-")[:300]),
    ]
    t = Table([[_latin(k), Paragraph(escape(_latin(v)), styles["Normal"])] for k, v in rows],
              colWidths=[45 * mm, 125 * mm])
    t.setStyle(TableStyle([
        ("FONT", (0, 0), (0, -1), "Helvetica-Bold", 9),
        ("BACKGROUND", (0, 0), (0, -1), colors.HexColor("#f1f5f9")),
        ("GRID", (0, 0), (-1, -1), 0.4, colors.HexColor("#cbd5e1")),
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
    ]))
    story = [Paragraph("STOCK INSURANCE COVER NOTE", h),
             Paragraph("Issued through KTM-WDC on behalf of the underwriter named below.", p),
             Spacer(1, 6 * mm), t, Spacer(1, 6 * mm)]
    qr_text = getattr(policy, "certificate_qr_payload", None)
    if qr_text:
        try:
            import qrcode
            img = qrcode.make(qr_text)
            qbuf = io.BytesIO()
            img.save(qbuf, format="PNG")
            qbuf.seek(0)
            story += [Image(qbuf, width=35 * mm, height=35 * mm), Paragraph("Scan to verify policy details.", p)]
        except Exception:
            pass
    if policy.admin_notes:
        story += [Spacer(1, 4 * mm), Paragraph(escape(_latin(f"Notes: {policy.admin_notes}")), p)]
    doc.build(story, onFirstPage=_footer, onLaterPages=_footer)
    return buf.getvalue()


def invoice_pdf(title: str, number: str, issued_on: datetime, buyer_name: str, buyer_pan: Optional[str],
                lines: list, taxable: float, vat: float, total: float, status_text: str,
                qr_payload: Optional[str] = None, note: str = "",
                seller_name: str = "Kathmandu Warehousing & Distribution Center Pvt. Ltd.",
                seller_pan: str = "600987654") -> bytes:
    """A4 invoice: seller/buyer block, line items, VAT breakdown, status, optional QR."""
    buf = io.BytesIO()
    doc = SimpleDocTemplate(buf, pagesize=A4, leftMargin=18 * mm, rightMargin=18 * mm,
                            topMargin=18 * mm, bottomMargin=18 * mm, title=_latin(title))
    styles = getSampleStyleSheet()
    h = ParagraphStyle("h", parent=styles["Title"], textColor=NAVY, fontSize=18, leading=22, spaceAfter=2)
    small = ParagraphStyle("sm", parent=styles["Normal"], fontSize=8.5, textColor=SLATE, leading=11)
    norm = ParagraphStyle("n", parent=styles["Normal"], fontSize=9.5, leading=12)

    head = Table([
        [Paragraph(f"<b>{escape(_latin(seller_name))}</b><br/>PAN/VAT: {escape(seller_pan)}<br/>Kathmandu, Nepal", norm),
         Paragraph(f"<b>Invoice No:</b> {escape(_latin(number))}<br/><b>Date:</b> {issued_on.strftime('%d %b %Y')}"
                   f"<br/><b>Status:</b> {escape(_latin(status_text))}", norm)],
        [Paragraph(f"<b>Bill To:</b><br/>{escape(_latin(buyer_name))}<br/>PAN/VAT: {escape(_latin(buyer_pan or 'Not provided'))}", norm), ""],
    ], colWidths=[95 * mm, 75 * mm])
    head.setStyle(TableStyle([("VALIGN", (0, 0), (-1, -1), "TOP"), ("BOTTOMPADDING", (0, 0), (-1, -1), 8)]))

    rows = [["Description", "Amount (NPR)"]] + [[Paragraph(escape(_latin(d)), norm), f"{float(a):,.2f}"] for d, a in lines]
    rows += [["Taxable Amount", f"{taxable:,.2f}"], ["VAT 13%", f"{vat:,.2f}"], ["TOTAL", f"{total:,.2f}"]]
    t = Table(rows, colWidths=[130 * mm, 40 * mm])
    n = len(rows)
    t.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, 0), NAVY), ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
        ("FONT", (0, 0), (-1, 0), "Helvetica-Bold", 9.5),
        ("ALIGN", (1, 0), (1, -1), "RIGHT"),
        ("GRID", (0, 0), (-1, -1), 0.4, colors.HexColor("#cbd5e1")),
        ("FONT", (0, n - 3), (-1, n - 1), "Helvetica-Bold", 9.5),
        ("BACKGROUND", (0, n - 1), (-1, n - 1), colors.HexColor("#fff7ed")),
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
    ]))
    story = [Paragraph(escape(_latin(title)), h), Spacer(1, 4 * mm), head, Spacer(1, 5 * mm), t, Spacer(1, 6 * mm)]
    if note:
        story += [Paragraph(escape(_latin(note)), small), Spacer(1, 4 * mm)]
    if qr_payload:
        try:
            import qrcode
            img = qrcode.make(qr_payload)
            qbuf = io.BytesIO()
            img.save(qbuf, format="PNG")
            qbuf.seek(0)
            story += [Image(qbuf, width=30 * mm, height=30 * mm), Paragraph("IRD verification QR", small)]
        except Exception:
            pass
    doc.build(story, onFirstPage=_footer, onLaterPages=_footer)
    return buf.getvalue()
