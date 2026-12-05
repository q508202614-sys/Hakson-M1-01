"""Export a frozen, approved CustomerQuoteView without deriving any prices."""

import os
from io import BytesIO
from pathlib import Path
from xml.sax.saxutils import escape

PUBLIC_FIELDS = {
    "quote_id": "报价单号", "property_code": "房源编号",
    "building_location": "楼宇位置", "area_sqm": "面积（㎡）",
    "workstations": "工位", "space_type": "空间类型",
    "lease_months": "租期（月）", "approved_monthly_rent": "核定月租",
    "annual_rent": "年租金", "total_contract_rent": "租期总租金",
    "issued_at": "出具时间",
}


def customer_quote_rows(view):
    from src.contracts import CustomerQuoteView

    if type(view) is not CustomerQuoteView:
        raise TypeError("Expected CustomerQuoteView")
    data = view.model_dump(mode="json")
    rows = [(label, str(data[key])) for key, label in PUBLIC_FIELDS.items() if data[key] is not None]
    for benefit in view.selected_benefits:
        value = benefit.benefit_id
        if benefit.quantity is not None:
            value += f" × {benefit.quantity}"
        rows.append(("赠送权益", value))
    return rows



def export_quote_pdf(view):
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import ParagraphStyle
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont
    from reportlab.platypus import LongTable, Paragraph, SimpleDocTemplate, Spacer, TableStyle

    rows = customer_quote_rows(view)
    default_font = Path(os.getenv("WINDIR", "C:/Windows")) / "Fonts" / "simsun.ttc"
    font_path = Path(os.getenv("M1_UI_PDF_FONT", str(default_font)))
    if not font_path.is_file():
        raise OSError("Set M1_UI_PDF_FONT to a CJK TrueType font")
    font = "LeasingQuoteCJK"
    pdfmetrics.registerFont(TTFont(font, str(font_path)))
    body = ParagraphStyle("QuoteBody", fontName=font, fontSize=11, leading=17, wordWrap="CJK")
    title = ParagraphStyle("QuoteTitle", parent=body, fontSize=22, leading=28)
    buffer = BytesIO()
    doc = SimpleDocTemplate(buffer, pagesize=A4, title="园区招商报价单")
    table = LongTable([
        [Paragraph(label, body), Paragraph(escape(value).replace("\n", "<br/>"), body)]
        for label, value in rows
    ], colWidths=[112, doc.width - 112])
    table.setStyle(TableStyle([
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("TOPPADDING", (0, 0), (-1, -1), 8),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 8),
        ("ROWBACKGROUNDS", (0, 0), (-1, -1), [colors.HexColor("#F0F4F8"), colors.white]),
    ]))
    doc.build([Paragraph("园区招商报价单", title), Spacer(1, 18), table])
    return buffer.getvalue()


