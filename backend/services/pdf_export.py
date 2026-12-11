"""Printable Daily Kitchen Cake & Birthday Plate Sheet (PDF via fpdf2)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from fpdf import FPDF

_CJK_FONT_CANDIDATES = [
    # Linux (fonts-noto-cjk)
    Path("/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc"),
    Path("/usr/share/fonts/truetype/noto/NotoSansCJK-Regular.ttc"),
    Path("/usr/share/fonts/opentype/noto/NotoSansTC-Regular.otf"),
    # Windows
    Path(r"C:\Windows\Fonts\msjh.ttc"),
    Path(r"C:\Windows\Fonts\kaiu.ttf"),
    Path(r"C:\Windows\Fonts\mingliu.ttc"),
]


def _find_cjk_font() -> Path | None:
    for candidate in _CJK_FONT_CANDIDATES:
        if candidate.is_file():
            return candidate
    return None


def build_daily_kitchen_pdf(
    *,
    company_name: str,
    target_date: str,
    orders: list[dict[str, Any]],
    sku_totals: list[dict[str, Any]],
) -> bytes:
    """Render a clean, printable A4 kitchen production & birthday-plate sheet."""
    pdf = FPDF(orientation="P", unit="mm", format="A4")
    pdf.set_auto_page_break(auto=True, margin=12)
    pdf.add_page()

    font_path = _find_cjk_font()
    if font_path:
        pdf.add_font("CJK", "", str(font_path))
        font_family = "CJK"
    else:
        font_family = "Helvetica"

    pdf.set_font(font_family, "", 16)
    pdf.cell(0, 9, f"{company_name} — Kitchen Order Sheet ({target_date})", new_x="LMARGIN", new_y="NEXT")

    pdf.set_font(font_family, "", 10)
    pdf.set_text_color(90, 90, 90)
    pdf.cell(0, 6, f"Total Orders: {len(orders)}", new_x="LMARGIN", new_y="NEXT")
    pdf.set_text_color(20, 20, 20)
    pdf.ln(2)

    # Section 1: SKU Production Totals
    if sku_totals:
        pdf.set_font(font_family, "", 12)
        pdf.cell(0, 7, "Daily SKU Production Summary", new_x="LMARGIN", new_y="NEXT")
        pdf.set_font(font_family, "", 9)
        for row in sku_totals[:40]:
            label = f"{row['sku']}  {row['title_zh'] or row['title_en']}"
            pdf.cell(150, 6, label[:70], border=1)
            pdf.cell(35, 6, f"Qty: {row['total_qty']}", border=1, align="R", new_x="LMARGIN", new_y="NEXT")
        pdf.ln(4)

    # Section 2: Order Cards grouped by shop
    pdf.set_font(font_family, "", 12)
    pdf.cell(0, 7, "Orders & Birthday Plates", new_x="LMARGIN", new_y="NEXT")
    pdf.ln(1)

    current_shop = None
    for o in orders:
        shop = o.get("shop_label") or o.get("shop_code") or ""
        if shop != current_shop:
            current_shop = shop
            pdf.set_fill_color(245, 240, 232)
            pdf.set_font(font_family, "", 11)
            pdf.cell(0, 7, f"  {shop}", fill=True, new_x="LMARGIN", new_y="NEXT")
            pdf.ln(1)

        badges = []
        if o.get("is_large_order"):
            badges.append("[LARGE ORDER]")
        if o.get("has_mooncake_and_cake"):
            badges.append("[MOONCAKE + CAKE]")
        elif o.get("has_mooncake"):
            badges.append("[MOONCAKE]")
        if str(o.get("payment_status", "")).upper() != "PAID":
            badges.append(f"[{o.get('payment_status')}]")

        header_line = f"{o['order_name']}  |  {o.get('pickup_date', '')} {o.get('time_slot', '')}  {' '.join(badges)}".strip()
        pdf.set_x(pdf.l_margin)
        pdf.set_font(font_family, "", 10)
        pdf.multi_cell(pdf.epw, 5.5, header_line, new_x="LMARGIN", new_y="NEXT")

        if o.get("birthday_plate"):
            pdf.set_x(pdf.l_margin)
            pdf.set_text_color(180, 40, 40)
            pdf.multi_cell(pdf.epw, 5.5, f"  Birthday Plate: {o['birthday_plate']}", new_x="LMARGIN", new_y="NEXT")
            pdf.set_text_color(20, 20, 20)

        items_text = (o.get("display_items") or "").replace("\n", "  /  ")
        pdf.set_x(pdf.l_margin)
        pdf.set_font(font_family, "", 9)
        pdf.multi_cell(pdf.epw, 5, f"  Items: {items_text}", new_x="LMARGIN", new_y="NEXT")

        note_combined = " | ".join(x for x in [o.get("customer_note"), o.get("internal_note")] if x)
        if note_combined:
            pdf.set_x(pdf.l_margin)
            pdf.set_text_color(90, 90, 90)
            pdf.multi_cell(pdf.epw, 5, f"  Note: {note_combined}", new_x="LMARGIN", new_y="NEXT")
            pdf.set_text_color(20, 20, 20)

        pdf.set_draw_color(220, 215, 205)
        pdf.line(10, pdf.get_y() + 1, 200, pdf.get_y() + 1)
        pdf.ln(3)

    return bytes(pdf.output())
