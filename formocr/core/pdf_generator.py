# -*- coding: utf-8 -*-
"""
Millimeter-Accurate Printable Form Generator (ReportLab).
Supports both Portrait (210x297mm) and Landscape (297x210mm) orientations,
with protected QR Code quiet zone so titles never overlap the QR code.
"""
import os
from typing import Dict, Any, List
from reportlab.pdfgen import canvas
from reportlab.lib.units import mm
from reportlab.lib import colors
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.graphics.barcode import qr
from reportlab.graphics.shapes import Drawing
from reportlab.graphics import renderPDF

from formocr.utils.persian_text import reshape_persian_for_pdf

FIDUCIAL_SIZE_MM = 6.0
FIDUCIAL_MARGIN_MM = 10.0


def _register_unicode_font() -> str:
    candidates = [
        "C:/Windows/Fonts/tahoma.ttf",
        "C:/Windows/Fonts/arial.ttf",
        "C:/Windows/Fonts/segoeui.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
        "/usr/share/fonts/truetype/freefont/FreeSans.ttf",
    ]
    for path in candidates:
        if os.path.exists(path):
            try:
                pdfmetrics.registerFont(TTFont("FormOCRFont", path))
                return "FormOCRFont"
            except Exception:
                continue
    return "Helvetica"


class PrintableFormGenerator:
    @staticmethod
    def generate_pdf(
        output_pdf_path: str,
        template_id: str,
        template_name: str,
        version: int,
        pages: List[Dict[str, Any]]
    ) -> str:
        os.makedirs(os.path.dirname(os.path.abspath(output_pdf_path)), exist_ok=True)
        font_name = _register_unicode_font()
        c = canvas.Canvas(output_pdf_path)
        total_pages = len(pages)

        for p in pages:
            page_idx = p["page_index"]
            sheet_name = p["sheet_name"]
            page_w_mm = float(p.get("page_width_mm", 210.0))
            page_h_mm = float(p.get("page_height_mm", 297.0))
            c.setPageSize((page_w_mm * mm, page_h_mm * mm))

            meta = p.get("layout_meta", {})
            is_rtl = meta.get("is_rtl", True)
            max_r = meta.get("max_row", 28)
            max_c = meta.get("max_col", 11)
            col_weights = meta.get("col_weights", [10.0] * max_c)
            row_weights = meta.get("row_weights", [20.0] * max_r)
            merged_ranges = meta.get("merged_ranges", [])
            static_cells = meta.get("static_cells", [])
            default_box = [16.0, 36.0, 281.0, 194.0] if page_w_mm > page_h_mm else [16.0, 38.0, 194.0, 277.0]
            t_left, t_top, t_right, t_bottom = meta.get("table_box_mm", default_box)

            # 1. Draw 4 Solid Black Fiducial Squares (6x6mm centered at 10mm from edges)
            c.setFillColor(colors.black)
            c.setStrokeColor(colors.black)
            half_f = FIDUCIAL_SIZE_MM / 2.0
            fiducial_centers_mm = [
                (FIDUCIAL_MARGIN_MM, page_h_mm - FIDUCIAL_MARGIN_MM),
                (page_w_mm - FIDUCIAL_MARGIN_MM, page_h_mm - FIDUCIAL_MARGIN_MM),
                (FIDUCIAL_MARGIN_MM, FIDUCIAL_MARGIN_MM),
                (page_w_mm - FIDUCIAL_MARGIN_MM, FIDUCIAL_MARGIN_MM),
            ]
            for cx_mm, cy_mm in fiducial_centers_mm:
                c.rect(
                    (cx_mm - half_f) * mm,
                    (cy_mm - half_f) * mm,
                    FIDUCIAL_SIZE_MM * mm,
                    FIDUCIAL_SIZE_MM * mm,
                    stroke=0,
                    fill=1
                )

            # 2. Header Metadata Left & Right (placed safely away from center QR quiet zone)
            c.setFont(font_name, 8.5)
            c.setFillColor(colors.HexColor("#1E293B"))
            qr_payload = f"FOCR|{template_id}|{version}|{page_idx}|{total_pages}"
            c.drawString(16 * mm, (page_h_mm - 17.0) * mm, f"FormOCR ID: {qr_payload}")
            c.drawString(16 * mm, (page_h_mm - 23.0) * mm, f"Page {page_idx} of {total_pages} ({p.get('orientation', 'portrait').title()})")

            c.setFont(font_name, 9.0)
            r_tpl = reshape_persian_for_pdf(f"قالب: {template_name}")
            r_sht = reshape_persian_for_pdf(f"شیت: {sheet_name}")
            c.drawRightString((page_w_mm - 16.0) * mm, (page_h_mm - 17.0) * mm, r_tpl)
            c.drawRightString((page_w_mm - 16.0) * mm, (page_h_mm - 23.0) * mm, r_sht)

            # 3. Draw Top-Center QR Code with a solid white quiet-zone backing rectangle
            qr_widget = qr.QrCodeWidget(qr_payload, barLevel="M")
            bounds = qr_widget.getBounds()
            qw = bounds[2] - bounds[0]
            qh = bounds[3] - bounds[1]
            qr_size_pt = 21.0 * mm
            qr_x_pt = ((page_w_mm / 2.0) - 10.5) * mm
            qr_y_pt = (page_h_mm - 31.5) * mm
            c.setFillColor(colors.white)
            c.rect(qr_x_pt - 1.5 * mm, qr_y_pt - 1.5 * mm, qr_size_pt + 3.0 * mm, qr_size_pt + 3.0 * mm, stroke=0, fill=1)
            d = Drawing(qr_size_pt, qr_size_pt, transform=[qr_size_pt / qw, 0, 0, qr_size_pt / qh, 0, 0])
            d.add(qr_widget)
            renderPDF.draw(d, c, qr_x_pt, qr_y_pt)

            # 4. Calculate Column & Row Millimeter Grid
            table_w_mm = t_right - t_left
            table_h_mm = t_bottom - t_top
            total_col_w = sum(col_weights) if sum(col_weights) > 0 else 1.0
            total_row_h = sum(row_weights) if sum(row_weights) > 0 else 1.0

            col_mm_bounds = {}
            curr_x = 0.0
            for c_idx in range(1, max_c + 1):
                w_mm = (col_weights[c_idx - 1] / total_col_w) * table_w_mm
                if is_rtl:
                    x_left_mm = t_right - curr_x - w_mm
                else:
                    x_left_mm = t_left + curr_x
                col_mm_bounds[c_idx] = (x_left_mm, w_mm)
                curr_x += w_mm

            row_mm_bounds = {}
            curr_y = 0.0
            for r_idx in range(1, max_r + 1):
                h_mm = (row_weights[r_idx - 1] / total_row_h) * table_h_mm
                y_top_mm = t_top + curr_y
                row_mm_bounds[r_idx] = (y_top_mm, h_mm)
                curr_y += h_mm

            merged_lookup = {}
            for rng in merged_ranges:
                for mr in range(rng["min_row"], rng["max_row"] + 1):
                    for mc in range(rng["min_col"], rng["max_col"] + 1):
                        merged_lookup[(mr, mc)] = (rng["min_row"], rng["min_col"], rng["max_row"], rng["max_col"])

            static_lookup = {(sc["row"], sc["col"]): sc["text"] for sc in static_cells}

            # 5. Draw Table Cells & Static Header Texts + Strong Outer Table Frame
            c.setLineWidth(0.6)
            for r in range(1, max_r + 1):
                for col in range(1, max_c + 1):
                    m_info = merged_lookup.get((r, col))
                    if m_info and (r != m_info[0] or col != m_info[1]):
                        continue
                    end_r = m_info[2] if m_info else r
                    end_c = m_info[3] if m_info else col

                    xs = [col_mm_bounds[sc][0] for sc in range(col, end_c + 1)]
                    ws_mm = sum(col_mm_bounds[sc][1] for sc in range(col, end_c + 1))
                    x_mm = min(xs)

                    ys = [row_mm_bounds[sr][0] for sr in range(r, end_r + 1)]
                    hs_mm = sum(row_mm_bounds[sr][1] for sr in range(r, end_r + 1))
                    y_top_mm = min(ys)

                    rect_x = x_mm * mm
                    rect_y = (page_h_mm - y_top_mm - hs_mm) * mm
                    rect_w = ws_mm * mm
                    rect_h = hs_mm * mm

                    is_header = (r, col) in static_lookup
                    if is_header:
                        c.setFillColor(colors.HexColor("#F1F5F9"))
                        c.setStrokeColor(colors.HexColor("#334155"))
                        c.rect(rect_x, rect_y, rect_w, rect_h, stroke=1, fill=1)
                        txt = reshape_persian_for_pdf(static_lookup[(r, col)])
                        c.setFillColor(colors.HexColor("#0F172A"))
                        font_sz = 9 if r == 1 else 7.5
                        c.setFont(font_name, font_sz)
                        c.drawCentredString(rect_x + rect_w / 2.0, rect_y + (rect_h - font_sz) / 2.0 + 1.5, txt)
                    else:
                        c.setFillColor(colors.white)
                        c.setStrokeColor(colors.HexColor("#475569"))
                        c.rect(rect_x, rect_y, rect_w, rect_h, stroke=1, fill=1)

            # Draw bold outer table border for rock-solid Stage-2 Grid-Snap detection
            c.setLineWidth(1.3)
            c.setStrokeColor(colors.black)
            c.rect(
                t_left * mm,
                (page_h_mm - t_bottom) * mm,
                (t_right - t_left) * mm,
                (t_bottom - t_top) * mm,
                stroke=1,
                fill=0
            )

            c.setFont(font_name, 7.5)
            c.setFillColor(colors.HexColor("#475569"))
            footer_txt = "FormOCR Industrial Standard — Write numbers clearly inside cell boundaries. Do not obstruct the 4 corner fiducial squares or top QR code."
            c.drawCentredString((page_w_mm / 2.0) * mm, 6.0 * mm, footer_txt)

            c.showPage()

        c.save()
        return output_pdf_path
