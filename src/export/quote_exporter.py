"""Export a frozen, approved CustomerQuoteView without deriving any prices."""

import os
from io import BytesIO
from pathlib import Path
from xml.sax.saxutils import escape

PUBLIC_FIELDS = {
    "quote_id": "报价单号", "company_name": "公司名称", "property_code": "房源编号",
    "building_location": "楼宇位置", "area_sqm": "面积（㎡）",
    "workstations": "工位", "space_type": "空间类型",
    "lease_months": "租期（月）", "approved_monthly_rent": "核定月租",
    "annual_rent": "年度租金（仅租金）", "total_contract_rent": "租期总租金（仅租金）",
    "issued_at": "出具时间", "valid_until": "报价有效期",
}


def customer_quote_rows(view):
    from src.contracts import CustomerQuoteView

    if type(view) is not CustomerQuoteView:
        raise TypeError("Expected CustomerQuoteView")
    data = view.model_dump(mode="json")
    data["quote_id"] = view.quote_number or view.quote_id
    if view.issued_at:
        from datetime import timezone,timedelta
        data["issued_at"]=view.issued_at.astimezone(timezone(timedelta(hours=8))).strftime("%Y-%m-%d %H:%M（北京时间）")
    rows = [(label, str(data[key])) for key, label in PUBLIC_FIELDS.items() if data[key] is not None]
    for benefit in view.selected_benefits:
        value = benefit.benefit_id
        if benefit.quantity is not None:
            value += f" × {benefit.quantity}"
        rows.append(("赠送权益", value))
    rows.extend(view.calculation_details)
    return rows



def export_quote_pdf(view):
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import ParagraphStyle
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont
    from reportlab.pdfbase.cidfonts import UnicodeCIDFont
    from reportlab.platypus import LongTable, Paragraph, SimpleDocTemplate, Spacer, TableStyle

    rows = customer_quote_rows(view)
    default_font = Path(os.getenv("WINDIR", "C:/Windows")) / "Fonts" / "simsun.ttc"
    linux_font = Path("/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc")
    override = os.getenv("M1_UI_PDF_FONT")
    font_path = Path(override) if override else (default_font if default_font.is_file() else linux_font)
    if font_path.is_file():
        font = "LeasingQuoteCJK"
        pdfmetrics.registerFont(TTFont(font, str(font_path)))
    elif override:
        raise OSError("Configured M1_UI_PDF_FONT does not exist")
    else:
        font = "STSong-Light"
        pdfmetrics.registerFont(UnicodeCIDFont(font))
    body = ParagraphStyle("QuoteBody", fontName=font, fontSize=11, leading=17, wordWrap="CJK")
    title = ParagraphStyle("QuoteTitle", parent=body, fontSize=22, leading=28)
    demo_notice = ParagraphStyle("DemoNotice",parent=body,textColor=colors.HexColor("#1769AA"))
    buffer = BytesIO()
    doc = SimpleDocTemplate(buffer, pagesize=A4, title="园区招商报价单")
    table = LongTable([[Paragraph("项目",body),Paragraph("报价明细",body)]] + [
        [Paragraph(escape(label), demo_notice if label=="演示说明" else body),
         Paragraph(escape(value).replace("\n", "<br/>"), demo_notice if label=="演示说明" else body)]
        for label, value in rows
    ], colWidths=[128, doc.width - 128],repeatRows=1)
    table.setStyle(TableStyle([
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("TOPPADDING", (0, 0), (-1, -1), 8),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 8),
        ("ROWBACKGROUNDS", (0, 0), (-1, -1), [colors.HexColor("#F0F4F8"), colors.white]),
    ]))
    def footer(canvas, document):
        canvas.saveState()
        canvas.setFont(font,8)
        canvas.drawString(document.leftMargin,24,"D01脱敏模拟数据 · 已批准报价快照")
        canvas.drawRightString(A4[0]-document.rightMargin,24,f"第 {document.page} 页")
        canvas.restoreState()
    doc.build([Paragraph("园区招商报价单", title), Spacer(1, 18), table],onFirstPage=footer,onLaterPages=footer)
    return buffer.getvalue()


