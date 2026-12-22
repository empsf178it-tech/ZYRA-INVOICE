import base64
import io
import os
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.units import mm
from reportlab.platypus import Image, SimpleDocTemplate, Table, TableStyle, Paragraph, Spacer
from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
from reportlab.lib.enums import TA_RIGHT, TA_LEFT
from backend.config import BASE_DIR


NAVY = colors.HexColor("#1C2127")
SKY = colors.HexColor("#F97316")
CRIMSON = colors.HexColor("#FF6B00")
SLATE_DARK = colors.HexColor("#1C2127")
SLATE_MUTED = colors.HexColor("#475569")
LIGHT_BG = colors.HexColor("#F9FAFB")
BORDER = colors.HexColor("#CBD5E1")


def _pdf_currency(symbol, code):
    if symbol == "₹":
        return "Rs. "
    if symbol in ("$", "€", "£"):
        return symbol
    return f"{code or 'INR'} "


def generate_invoice_pdf(invoice, items, user, doc_type="INVOICE"):
    buffer = io.BytesIO()
    doc = SimpleDocTemplate(
        buffer,
        pagesize=A4,
        leftMargin=18 * mm,
        rightMargin=18 * mm,
        topMargin=16 * mm,
        bottomMargin=16 * mm,
    )

    styles = getSampleStyleSheet()
    title_style = ParagraphStyle(
        "InvTitle",
        parent=styles["Heading1"],
        fontSize=22,
        textColor=NAVY,
        spaceAfter=2,
    )
    heading_style = ParagraphStyle(
        "SectionHead",
        parent=styles["Normal"],
        fontSize=9,
        textColor=SLATE_MUTED,
        fontName="Helvetica-Bold",
        spaceAfter=3,
    )
    normal_style = ParagraphStyle(
        "Body",
        parent=styles["Normal"],
        fontSize=10,
        leading=14,
        textColor=SLATE_DARK,
    )
    muted_style = ParagraphStyle(
        "Muted",
        parent=styles["Normal"],
        fontSize=9,
        leading=13,
        textColor=SLATE_MUTED,
    )
    right_style = ParagraphStyle(
        "Right",
        parent=styles["Normal"],
        fontSize=10,
        leading=14,
        alignment=TA_RIGHT,
        textColor=SLATE_DARK,
    )
    right_bold = ParagraphStyle(
        "RightBold",
        parent=right_style,
        fontName="Helvetica-Bold",
    )

    cur = _pdf_currency(user.get("currency_symbol", "₹"), user.get("currency", "INR"))

    story = []

    # Header: Logo + Business info on left, INVOICE & number on right
    biz_lines = [
        f"<b>{user.get('business_name') or 'ZYRA Business'}</b>",
        user.get("business_address") or "",
        f"Email: {user.get('email') or ''}",
    ]
    if user.get("phone"):
        biz_lines.append(f"Phone: {user.get('phone')}")
    if user.get("gst_number"):
        biz_lines.append(f"GSTIN: {user.get('gst_number')}")

    biz_para = Paragraph("<br/>".join([l for l in biz_lines if l]), normal_style)
    logo_flowable = None
    logo_data = (user.get("logo_data") or "").strip()
    if logo_data.startswith("data:image/") and "," in logo_data:
        try:
            raw_bytes = base64.b64decode(logo_data.split(",", 1)[1])
            logo_flowable = Image(io.BytesIO(raw_bytes), width=36 * mm, height=14 * mm, kind="proportional")
        except Exception:
            logo_flowable = None
    if logo_flowable is None:
        logo_path = os.path.join(BASE_DIR, "public", "img", "zyra-logo.jpg")
        if os.path.exists(logo_path):
            logo_flowable = Image(logo_path, width=38 * mm, height=12.6 * mm)
    left_cell = [logo_flowable, Spacer(1, 3 * mm), biz_para] if logo_flowable else biz_para

    number_key = "quote_number" if doc_type == "QUOTE" else "invoice_number"
    date_label = "Quote Date" if doc_type == "QUOTE" else "Date"
    date_val = invoice.get("quote_date") if doc_type == "QUOTE" else invoice.get("invoice_date")
    due_label = "Expiry Date" if doc_type == "QUOTE" else "Due Date"
    due_val = invoice.get("expiry_date") if doc_type == "QUOTE" else invoice.get("due_date")

    inv_meta_lines = [
        f"<font size='20' color='#FF6B00'><b>{doc_type}</b></font>",
        f"<b>#{invoice[number_key]}</b>",
        f"Status: <b>{invoice['status']}</b>",
        f"{date_label}: {date_val}",
        f"{due_label}: {due_val}",
    ]
    if invoice.get("payment_terms"):
        inv_meta_lines.append(f"Terms: {invoice['payment_terms']}")

    inv_meta_para = Paragraph("<br/>".join(inv_meta_lines), right_style)

    header_table = Table([[left_cell, inv_meta_para]], colWidths=[95 * mm, 79 * mm])
    header_table.setStyle(
        TableStyle(
            [
                ("VALIGN", (0, 0), (-1, -1), "TOP"),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 10),
                ("LINEBELOW", (0, 0), (-1, 0), 1.5, NAVY),
            ]
        )
    )
    story.append(header_table)
    story.append(Spacer(1, 10))

    # Bill To
    cust_lines = [
        f"<b>{invoice.get('customer_business') or invoice.get('customer_name')}</b>",
    ]
    if invoice.get("customer_business") and invoice.get("customer_name"):
        cust_lines.append(f"Attn: {invoice['customer_name']}")
    if invoice.get("customer_address"):
        cust_lines.append(invoice["customer_address"])
    if invoice.get("customer_email"):
        cust_lines.append(f"Email: {invoice['customer_email']}")
    if invoice.get("customer_phone"):
        cust_lines.append(f"Phone: {invoice['customer_phone']}")
    if invoice.get("customer_gst"):
        cust_lines.append(f"GSTIN: {invoice['customer_gst']}")

    bill_to_table = Table(
        [
            [Paragraph("BILL TO", heading_style)],
            [Paragraph("<br/>".join(cust_lines), normal_style)],
        ],
        colWidths=[174 * mm],
    )
    bill_to_table.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (-1, -1), LIGHT_BG),
                ("LEFTPADDING", (0, 0), (-1, -1), 10),
                ("RIGHTPADDING", (0, 0), (-1, -1), 10),
                ("TOPPADDING", (0, 0), (-1, -1), 6),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 8),
                ("BOX", (0, 0), (-1, -1), 0.5, BORDER),
            ]
        )
    )
    story.append(bill_to_table)
    story.append(Spacer(1, 14))

    # Line items table
    table_data = [
        [
            Paragraph("<b>Description</b>", ParagraphStyle("th", parent=normal_style, textColor=colors.white)),
            Paragraph("<b>Qty</b>", ParagraphStyle("thr", parent=right_style, textColor=colors.white)),
            Paragraph("<b>Unit Price</b>", ParagraphStyle("thr", parent=right_style, textColor=colors.white)),
            Paragraph("<b>Tax %</b>", ParagraphStyle("thr", parent=right_style, textColor=colors.white)),
            Paragraph("<b>Line Total</b>", ParagraphStyle("thr", parent=right_style, textColor=colors.white)),
        ]
    ]

    for it in items:
        table_data.append(
            [
                Paragraph(it["description"], normal_style),
                Paragraph(f"{float(it['quantity']):g}", right_style),
                Paragraph(f"{cur}{float(it['unit_price']):,.2f}", right_style),
                Paragraph(f"{float(it['tax_rate']):g}%", right_style),
                Paragraph(f"{cur}{float(it['line_total']):,.2f}", right_bold),
            ]
        )

    items_table = Table(table_data, colWidths=[76 * mm, 18 * mm, 30 * mm, 18 * mm, 32 * mm])
    items_table.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (-1, 0), NAVY),
                ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
                ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
                ("TOPPADDING", (0, 0), (-1, -1), 7),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 7),
                ("LEFTPADDING", (0, 0), (-1, -1), 8),
                ("RIGHTPADDING", (0, 0), (-1, -1), 8),
                ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, LIGHT_BG]),
                ("LINEBELOW", (0, -1), (-1, -1), 1, BORDER),
                ("GRID", (0, 0), (-1, -1), 0.25, BORDER),
            ]
        )
    )
    story.append(items_table)
    story.append(Spacer(1, 12))

    # Totals summary
    subtotal = float(invoice["subtotal"])
    discount = float(invoice["discount_amount"])
    tax = float(invoice["tax_amount"])
    total = float(invoice["total_amount"])
    paid = float(invoice.get("paid_amount") or 0)
    balance = max(0.0, total - paid)

    totals_rows = [
        ["Subtotal", f"{cur}{subtotal:,.2f}"],
        ["Discount", f"-{cur}{discount:,.2f}"],
        ["Tax (GST)", f"{cur}{tax:,.2f}"],
        ["Total Amount", f"{cur}{total:,.2f}"],
    ]
    if doc_type != "QUOTE":
        totals_rows.extend([
            ["Amount Paid", f"{cur}{paid:,.2f}"],
            ["Balance Due", f"{cur}{balance:,.2f}"],
        ])
    totals_formatted = []
    for idx, (label, val) in enumerate(totals_rows):
        is_highlight = idx in (3, 5)
        lbl_p = Paragraph(f"<b>{label}</b>" if is_highlight else label, normal_style)
        val_p = Paragraph(f"<b>{val}</b>" if is_highlight else val, right_style)
        totals_formatted.append(["", lbl_p, val_p])

    totals_table = Table(totals_formatted, colWidths=[98 * mm, 40 * mm, 36 * mm])
    t_style = [
        ("TOPPADDING", (1, 0), (-1, -1), 4),
        ("BOTTOMPADDING", (1, 0), (-1, -1), 4),
        ("LINEABOVE", (1, 3), (-1, 3), 1, NAVY),
    ]
    if doc_type != "QUOTE":
        t_style.extend([
            ("BACKGROUND", (1, 5), (-1, 5), LIGHT_BG),
            ("BOX", (1, 5), (-1, 5), 0.75, NAVY),
        ])
    totals_table.setStyle(TableStyle(t_style))
    story.append(totals_table)

    if invoice.get("notes"):
        story.append(Spacer(1, 16))
        story.append(Paragraph("NOTES & PAYMENT INSTRUCTIONS", heading_style))
        story.append(Paragraph(invoice["notes"], muted_style))

    story.append(Spacer(1, 20))
    story.append(
        Paragraph(
            "Generated by ZYRA Invoice — Smart Invoicing for Modern Businesses.",
            ParagraphStyle("Footer", parent=muted_style, alignment=TA_LEFT, fontSize=8),
        )
    )

    doc.build(story)
    buffer.seek(0)
    return buffer
