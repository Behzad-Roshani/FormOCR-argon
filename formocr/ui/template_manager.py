# -*- coding: utf-8 -*-
"""
FormOCR Industrial Edition v2.8 — Template Manager, Per-Sheet Orientation & Print Studio.
Implements:
1. Full Template CRUD in SQLite: Add/Import, Edit (Rename, Replace Master Excel, Per-Sheet Orientation), and Delete.
2. True Per-Sheet Portrait (A4 210x297mm) & Landscape (A4 297x210mm) Vector PDF Generation & Direct Windows Printing.
3. Single-Sheet or Multi-Sheet selective PDF export & direct printing at any time after template import.
"""
import os
import sys
import json
import shutil
import sqlite3
from typing import Dict, Any, List, Optional, Tuple

import cv2
import numpy as np
from openpyxl.utils import get_column_letter

from PySide6.QtCore import Qt, QRectF, QSizeF, QMarginsF
from PySide6.QtGui import (
    QPainter, QColor, QPen, QBrush, QFont, QImage, QPixmap,
    QPageLayout, QPageSize, QPdfWriter
)
from PySide6.QtPrintSupport import QPrinter, QPrintDialog
from PySide6.QtWidgets import (
    QDialog, QVBoxLayout, QHBoxLayout, QLabel, QPushButton,
    QLineEdit, QTableWidget, QTableWidgetItem, QHeaderView,
    QComboBox, QCheckBox, QFileDialog, QMessageBox, QFrame, QWidget
)


def update_template_in_sqlite(
    db_path: str,
    template_id: str,
    new_name: str,
    printable_pdf_path: str,
    pages_meta_updates: Dict[int, Dict[str, Any]],
    master_file_path: Optional[str] = None,
    original_filename: Optional[str] = None
) -> None:
    """Updates template name, paths, and per-sheet layout_meta (including per-sheet landscape flag) in SQLite."""
    conn = sqlite3.connect(db_path)
    try:
        cur = conn.cursor()
        if master_file_path and original_filename:
            cur.execute(
                """
                UPDATE templates
                   SET name = ?, printable_pdf_path = ?, master_file_path = ?, original_filename = ?
                 WHERE id = ?
                """,
                (new_name, printable_pdf_path, master_file_path, original_filename, template_id)
            )
        else:
            cur.execute(
                """
                UPDATE templates
                   SET name = ?, printable_pdf_path = ?
                 WHERE id = ?
                """,
                (new_name, printable_pdf_path, template_id)
            )

        for p_idx, meta_dict in pages_meta_updates.items():
            meta_json = json.dumps(meta_dict, ensure_ascii=False)
            cur.execute(
                """
                UPDATE template_pages
                   SET layout_meta = ?
                 WHERE template_id = ? AND page_index = ?
                """,
                (meta_json, template_id, int(p_idx))
            )
        conn.commit()
    finally:
        conn.close()


def delete_template_from_sqlite(db_path: str, template_id: str) -> None:
    """Deletes a template and all of its pages and fields from SQLite."""
    conn = sqlite3.connect(db_path)
    try:
        cur = conn.cursor()
        cur.execute("DELETE FROM template_fields WHERE template_id = ?", (template_id,))
        cur.execute("DELETE FROM template_pages WHERE template_id = ?", (template_id,))
        cur.execute("DELETE FROM templates WHERE id = ?", (template_id,))
        conn.commit()
    finally:
        conn.close()


def _make_qr_qimage(payload_text: str, size_px: int = 240) -> QImage:
    """Generates a crisp QR code QImage for the header of each printable form page."""
    try:
        import qrcode
        qr = qrcode.QRCode(
            version=1,
            error_correction=qrcode.constants.ERROR_CORRECT_M,
            box_size=8,
            border=1,
        )
        qr.add_data(payload_text)
        qr.make(fit=True)
        pil_img = qr.make_image(fill_color="black", back_color="white").convert("RGB")
        arr = np.array(pil_img, dtype=np.uint8)
        h, w, ch = arr.shape
        qimg = QImage(arr.data, w, h, ch * w, QImage.Format_RGB888).copy()
        return qimg.scaled(size_px, size_px, Qt.KeepAspectRatio, Qt.FastTransformation)
    except Exception:
        # Fallback synthetic QR-like finder pattern if qrcode module unavailable
        img = np.full((size_px, size_px, 3), 255, dtype=np.uint8)
        cv2.rectangle(img, (4, 4), (size_px - 4, size_px - 4), (0, 0, 0), 4)
        qimg = QImage(img.data, size_px, size_px, 3 * size_px, QImage.Format_RGB888).copy()
        return qimg


class MultiOrientationFormPrinter:
    """
    Renders Printable Form Pages with:
    - Independent Per-Sheet Orientation: Portrait A4 (210x297mm) or Landscape A4 (297x210mm).
    - 4 Corner Black Fiducial Anchors (6x6mm at 10mm margin from corners).
    - Top QR Code (`FOCR|<tid>|<version>|<page_index>|<total_pages>`) for automatic template & sheet detection.
    - Full RTL Persian & English table headers, merged cells, and data input grid.
    - Works identically for both PDF file generation (`QPdfWriter`) and Direct Windows Printing (`QPrinter`).
    """

    @staticmethod
    def compute_sheet_table_geometry(
        page_info: Dict[str, Any],
        is_landscape: bool
    ) -> Tuple[Dict[Tuple[int, int], Tuple[float, float, float, float]], Dict[str, Any]]:
        """
        Computes normalized (0..1) coordinates relative to the 4 fiducial centers
        for every (row, col) cell of a sheet, plus page drawing metrics.
        """
        meta = page_info.get("layout_meta", {})
        is_rtl = bool(meta.get("is_rtl", True))
        max_r = max(1, int(meta.get("max_row", 28)))
        max_c = max(1, int(meta.get("max_col", 11)))

        page_w_mm = 297.0 if is_landscape else 210.0
        page_h_mm = 210.0 if is_landscape else 297.0

        # Fiducial squares: 6x6 mm placed at 10 mm from each outer edge -> centers at 13 mm from edges
        fid_margin_mm = 10.0
        fid_size_mm = 6.0
        fid_center_offset_mm = fid_margin_mm + (fid_size_mm / 2.0)  # 13.0 mm

        span_w_mm = page_w_mm - 2.0 * fid_center_offset_mm
        span_h_mm = page_h_mm - 2.0 * fid_center_offset_mm

        # Table area in mm on the page (leaving room at top for QR code & title banner)
        tbl_left_mm = 16.0
        tbl_right_mm = page_w_mm - 16.0
        tbl_top_mm = 36.0 if is_landscape else 42.0
        tbl_bot_mm = page_h_mm - 16.0

        tbl_w_mm = tbl_right_mm - tbl_left_mm
        tbl_h_mm = tbl_bot_mm - tbl_top_mm

        col_w_mm = tbl_w_mm / float(max_c)
        row_h_mm = tbl_h_mm / float(max_r)

        cell_norm_map: Dict[Tuple[int, int], Tuple[float, float, float, float]] = {}
        for r in range(1, max_r + 1):
            y_mm = tbl_top_mm + (r - 1) * row_h_mm
            norm_y = (y_mm - fid_center_offset_mm) / span_h_mm
            norm_h = row_h_mm / span_h_mm
            for c in range(1, max_c + 1):
                if is_rtl:
                    x_mm = tbl_right_mm - c * col_w_mm
                else:
                    x_mm = tbl_left_mm + (c - 1) * col_w_mm
                norm_x = (x_mm - fid_center_offset_mm) / span_w_mm
                norm_w = col_w_mm / span_w_mm
                cell_norm_map[(r, c)] = (norm_x, norm_y, norm_w, norm_h)

        draw_metrics = {
            "page_w_mm": page_w_mm,
            "page_h_mm": page_h_mm,
            "fid_margin_mm": fid_margin_mm,
            "fid_size_mm": fid_size_mm,
            "tbl_left_mm": tbl_left_mm,
            "tbl_top_mm": tbl_top_mm,
            "tbl_w_mm": tbl_w_mm,
            "tbl_h_mm": tbl_h_mm,
            "col_w_mm": col_w_mm,
            "row_h_mm": row_h_mm,
            "max_r": max_r,
            "max_c": max_c,
            "is_rtl": is_rtl,
        }
        return cell_norm_map, draw_metrics

    @staticmethod
    def render_page_on_painter(
        painter: QPainter,
        template_id: str,
        template_name: str,
        version: int,
        total_pages: int,
        page_info: Dict[str, Any],
        is_landscape: bool,
        dpi: float
    ) -> None:
        """Draws a single sheet (in either Portrait or Landscape A4) onto a QPainter at the given DPI."""
        _, dm = MultiOrientationFormPrinter.compute_sheet_table_geometry(page_info, is_landscape)
        mm_to_px = dpi / 25.4

        W_px = dm["page_w_mm"] * mm_to_px
        H_px = dm["page_h_mm"] * mm_to_px

        painter.save()
        painter.setRenderHint(QPainter.Antialiasing, True)
        painter.setRenderHint(QPainter.TextAntialiasing, True)
        painter.setRenderHint(QPainter.SmoothPixmapTransform, True)

        # White paper background
        painter.fillRect(QRectF(0, 0, W_px, H_px), QColor("#FFFFFF"))

        # 1. Draw 4 Corner Fiducial Black Squares (6x6 mm at 10 mm from each corner)
        fid_m = dm["fid_margin_mm"] * mm_to_px
        fid_s = dm["fid_size_mm"] * mm_to_px
        fid_rects = [
            QRectF(fid_m, fid_m, fid_s, fid_s),
            QRectF(W_px - fid_m - fid_s, fid_m, fid_s, fid_s),
            QRectF(fid_m, H_px - fid_m - fid_s, fid_s, fid_s),
            QRectF(W_px - fid_m - fid_s, H_px - fid_m - fid_s, fid_s, fid_s),
        ]
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor("#000000"))
        for r_fid in fid_rects:
            painter.drawRect(r_fid)

        # 2. Draw QR Code at Top-Left inside the fiducial header zone
        p_idx = int(page_info.get("page_index", 1))
        qr_payload = f"FOCR|{template_id}|{version}|{p_idx}|{total_pages}"
        qr_size_mm = 21.0 if is_landscape else 23.0
        qr_px = int(round(qr_size_mm * mm_to_px))
        qr_x = (dm["fid_margin_mm"] + dm["fid_size_mm"] + 3.5) * mm_to_px
        qr_y = 9.0 * mm_to_px
        qr_qimg = _make_qr_qimage(qr_payload, qr_px)
        painter.drawImage(QRectF(qr_x, qr_y, qr_px, qr_px), qr_qimg)

        # 3. Draw Header Banner Text (Template Name, Sheet Name, ID & Orientation Badge)
        hdr_left = qr_x + qr_px + (4.0 * mm_to_px)
        hdr_right = W_px - (dm["fid_margin_mm"] + dm["fid_size_mm"] + 4.0) * mm_to_px
        hdr_w = max(50.0, hdr_right - hdr_left)

        sheet_name = str(page_info.get("sheet_name", f"Sheet {p_idx}"))
        orient_tag = "Landscape" if is_landscape else "Portrait"

        title_font = QFont("Tahoma", 11, QFont.Bold)
        sub_font = QFont("Segoe UI", 8, QFont.Normal)

        painter.setPen(QColor("#0F172A"))
        painter.setFont(title_font)
        painter.drawText(
            QRectF(hdr_left, 10.5 * mm_to_px, hdr_w, 9.0 * mm_to_px),
            Qt.AlignRight | Qt.AlignVCenter,
            f"{template_name}  —  {sheet_name}"
        )

        painter.setPen(QColor("#475569"))
        painter.setFont(sub_font)
        painter.drawText(
            QRectF(hdr_left, 20.0 * mm_to_px, hdr_w, 7.0 * mm_to_px),
            Qt.AlignRight | Qt.AlignVCenter,
            f"Form ID: {template_id}  |  Sheet: {p_idx}/{total_pages} ({orient_tag})  |  QR: {qr_payload}"
        )

        # 4. Draw Table Grid (Merged Header Cells, Static Labels, and Data Input Cells)
        meta = page_info.get("layout_meta", {})
        is_rtl = dm["is_rtl"]
        max_r = dm["max_r"]
        max_c = dm["max_c"]
        merged_ranges = meta.get("merged_ranges", [])
        static_cells = meta.get("static_cells", [])

        tbl_x = dm["tbl_left_mm"] * mm_to_px
        tbl_y = dm["tbl_top_mm"] * mm_to_px
        tbl_w = dm["tbl_w_mm"] * mm_to_px
        col_w = dm["col_w_mm"] * mm_to_px
        row_h = dm["row_h_mm"] * mm_to_px

        def cell_rect_px(r1: int, c1: int, r2: int, c2: int) -> QRectF:
            y0 = tbl_y + (r1 - 1) * row_h
            h_sp = (r2 - r1 + 1) * row_h
            if is_rtl:
                x0 = tbl_x + tbl_w - c2 * col_w
            else:
                x0 = tbl_x + (c1 - 1) * col_w
            w_sp = (c2 - c1 + 1) * col_w
            return QRectF(x0, y0, w_sp, h_sp)

        # Track which (r, c) are covered by merged ranges
        merged_Slave_set = set()
        merged_master_map: Dict[Tuple[int, int], Tuple[int, int, int, int]] = {}
        for rng in merged_ranges:
            mr1, mr2 = int(rng["min_row"]), int(rng["max_row"])
            mc1, mc2 = int(rng["min_col"]), int(rng["max_col"])
            merged_master_map[(mr1, mc1)] = (mr1, mc1, mr2, mc2)
            for rr in range(mr1, mr2 + 1):
                for cc in range(mc1, mc2 + 1):
                    if (rr, cc) != (mr1, mc1):
                        merged_Slave_set.add((rr, cc))

        static_text_map: Dict[Tuple[int, int], str] = {}
        max_static_row = 0
        for sc in static_cells:
            rr, cc = int(sc["row"]), int(sc["col"])
            txt = str(sc.get("text", "")).strip()
            if txt:
                static_text_map[(rr, cc)] = txt
                if rr <= 8 and rr > max_static_row:
                    max_static_row = rr

        grid_pen = QPen(QColor("#1E293B"), max(1.0, 0.28 * mm_to_px))
        hdr_brush = QBrush(QColor("#E2E8F0"))
        data_brush = QBrush(QColor("#FFFFFF"))

        cell_font_pt = 8 if max_c <= 12 else 7
        hdr_font = QFont("Tahoma", cell_font_pt, QFont.Bold)

        for r in range(1, max_r + 1):
            for c in range(1, max_c + 1):
                if (r, c) in merged_Slave_set:
                    continue
                if (r, c) in merged_master_map:
                    mr1, mc1, mr2, mc2 = merged_master_map[(r, c)]
                else:
                    mr1, mc1, mr2, mc2 = r, c, r, c

                # Skip empty unbordered cells above header if not static
                txt = static_text_map.get((r, c), "")
                is_header_cell = bool(txt != "" or r <= max_static_row)
                rect = cell_rect_px(mr1, mc1, mr2, mc2)

                painter.setPen(grid_pen)
                painter.setBrush(hdr_brush if is_header_cell else data_brush)
                painter.drawRect(rect)

                if txt:
                    painter.setPen(QColor("#0F172A"))
                    painter.setFont(hdr_font)
                    pad = 1.0 * mm_to_px
                    text_rect = QRectF(rect.x() + pad, rect.y() + pad, max(4.0, rect.width() - 2 * pad), max(4.0, rect.height() - 2 * pad))
                    painter.drawText(text_rect, Qt.AlignCenter | Qt.TextWordWrap, txt)

        # Outer bold border around the entire table
        outer_pen = QPen(QColor("#0F172A"), max(1.6, 0.45 * mm_to_px))
        painter.setPen(outer_pen)
        painter.setBrush(Qt.NoBrush)
        painter.drawRect(QRectF(tbl_x, tbl_y, tbl_w, dm["tbl_h_mm"] * mm_to_px))

        painter.restore()

    @staticmethod
    def generate_pdf(
        pdf_out_path: str,
        template_id: str,
        template_name: str,
        version: int,
        pages: List[Dict[str, Any]],
        landscape: Optional[bool] = None,
        selected_page_indices: Optional[List[int]] = None
    ) -> str:
        """
        Generates a high-resolution (300 DPI) vector PDF where EACH sheet independently
        uses its own Portrait or Landscape A4 page orientation.
        """
        os.makedirs(os.path.dirname(os.path.abspath(pdf_out_path)), exist_ok=True)

        total_pages = len(pages)
        target_pages = [
            p for p in pages
            if (selected_page_indices is None or int(p["page_index"]) in selected_page_indices)
        ]
        if not target_pages:
            target_pages = pages

        writer = QPdfWriter(pdf_out_path)
        writer.setResolution(300)
        writer.setPageMargins(QMarginsF(0, 0, 0, 0), QPageLayout.Millimeter)

        # Configure first page orientation BEFORE starting QPainter
        first_meta = target_pages[0].get("layout_meta", {})
        first_is_land = bool(first_meta.get("landscape", landscape if landscape is not None else False))
        first_layout = QPageLayout(
            QPageSize(QPageSize.A4),
            QPageLayout.Landscape if first_is_land else QPageLayout.Portrait,
            QMarginsF(0, 0, 0, 0),
            QPageLayout.Millimeter
        )
        writer.setPageLayout(first_layout)

        painter = QPainter()
        if not painter.begin(writer):
            raise RuntimeError(f"Could not initialize QPdfWriter for path: {pdf_out_path}")

        try:
            dpi = float(writer.resolution())
            for idx, p_info in enumerate(target_pages):
                p_meta = p_info.get("layout_meta", {})
                is_land = bool(p_meta.get("landscape", landscape if landscape is not None else False))

                if idx > 0:
                    page_layout = QPageLayout(
                        QPageSize(QPageSize.A4),
                        QPageLayout.Landscape if is_land else QPageLayout.Portrait,
                        QMarginsF(0, 0, 0, 0),
                        QPageLayout.Millimeter
                    )
                    writer.setPageLayout(page_layout)
                    writer.newPage()

                MultiOrientationFormPrinter.render_page_on_painter(
                    painter=painter,
                    template_id=template_id,
                    template_name=template_name,
                    version=version,
                    total_pages=total_pages,
                    page_info=p_info,
                    is_landscape=is_land,
                    dpi=dpi
                )
        finally:
            painter.end()

        return pdf_out_path

    @staticmethod
    def print_to_windows_printer(
        parent_widget: QWidget,
        template_id: str,
        template_name: str,
        version: int,
        pages: List[Dict[str, Any]],
        selected_page_indices: Optional[List[int]] = None
    ) -> bool:
        """
        Opens the native Windows Print Dialog (`QPrintDialog`) and prints the selected
        sheets directly to the chosen physical or virtual printer, switching Portrait/Landscape per sheet.
        """
        total_pages = len(pages)
        target_pages = [
            p for p in pages
            if (selected_page_indices is None or int(p["page_index"]) in selected_page_indices)
        ]
        if not target_pages:
            return False

        printer = QPrinter(QPrinter.HighResolution)
        printer.setFullPage(True)

        first_meta = target_pages[0].get("layout_meta", {})
        first_is_land = bool(first_meta.get("landscape", False))
        printer.setPageSize(QPageSize(QPageSize.A4))
        printer.setPageOrientation(QPageLayout.Landscape if first_is_land else QPageLayout.Portrait)

        dlg = QPrintDialog(printer, parent_widget)
        dlg.setWindowTitle(f"Print Form — {template_id} ({template_name})")
        if dlg.exec() != QDialog.Accepted:
            return False

        painter = QPainter()
        if not painter.begin(printer):
            QMessageBox.warning(parent_widget, "Printer Error", "Could not start printing on the selected printer.")
            return False

        try:
            dpi = float(printer.resolution())
            for idx, p_info in enumerate(target_pages):
                p_meta = p_info.get("layout_meta", {})
                is_land = bool(p_meta.get("landscape", False))
                if idx > 0:
                    printer.setPageOrientation(QPageLayout.Landscape if is_land else QPageLayout.Portrait)
                    printer.newPage()

                MultiOrientationFormPrinter.render_page_on_painter(
                    painter=painter,
                    template_id=template_id,
                    template_name=template_name,
                    version=version,
                    total_pages=total_pages,
                    page_info=p_info,
                    is_landscape=is_land,
                    dpi=dpi
                )
        finally:
            painter.end()

        return True


class PrintAndOrientationDialog(QDialog):
    """
    Dedicated Per-Sheet Print & Orientation Studio Dialog:
    - Lets user choose Portrait (عمودی) or Landscape (افقی) independently for EACH sheet.
    - Lets user check/uncheck which sheets to print or export to PDF.
    - Provides 1-click buttons per row ('Open Sheet PDF', 'Print Sheet') as well as
      batch buttons ('Save Orientations & Rebuild Full PDF', 'Open Full PDF', 'Print Selected Sheets...').
    """
    def __init__(
        self,
        parent: QWidget,
        db_path: str,
        template: Dict[str, Any],
        import_mode: bool = False
    ):
        super().__init__(parent)
        self.db_path = db_path
        self.template = template
        self.import_mode = import_mode
        self.orientations_changed = False

        title_prefix = "New Template Sheet Setup" if import_mode else "Print & Per-Sheet Orientation Studio"
        self.setWindowTitle(f"{title_prefix} — {template['id']}: {template['name']}")
        self.resize(820, 440)
        self.setLayoutDirection(Qt.LeftToRight)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(14, 14, 14, 14)
        layout.setSpacing(10)

        hdr_lbl = QLabel(
            f"Template: {template['id']} — {template['name']} ({len(template['pages'])} Sheet(s))\n"
            "Configure Portrait (A4 Vertical) or Landscape (A4 Horizontal) independently for each sheet, "
            "or print/export individual sheets."
        )
        hdr_lbl.setStyleSheet("color: #93C5FD; font-size: 12px; font-weight: 600; background: #1E293B; padding: 8px 10px; border-radius: 6px;")
        hdr_lbl.setWordWrap(True)
        layout.addWidget(hdr_lbl)

        # Quick bulk orientation bar
        bulk_row = QHBoxLayout()
        bulk_row.setSpacing(8)
        btn_all_port = QPushButton("Set All Sheets -> Portrait (عمودی)")
        btn_all_port.setObjectName("secondaryBtn")
        btn_all_port.clicked.connect(lambda: self._set_all_orientations(False))
        bulk_row.addWidget(btn_all_port)

        btn_all_land = QPushButton("Set All Sheets -> Landscape (افقی)")
        btn_all_land.setObjectName("secondaryBtn")
        btn_all_land.clicked.connect(lambda: self._set_all_orientations(True))
        bulk_row.addWidget(btn_all_land)

        bulk_row.addStretch()
        layout.addLayout(bulk_row)

        # Per-Sheet Table
        self.table = QTableWidget()
        self.table.setColumnCount(5)
        self.table.setHorizontalHeaderLabels([
            "Include", "Sheet #", "Sheet Name", "Page Orientation (جهت چاپ شیت)", "Single-Sheet Actions"
        ])
        self.table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeToContents)
        self.table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeToContents)
        self.table.horizontalHeader().setSectionResizeMode(2, QHeaderView.Stretch)
        self.table.horizontalHeader().setSectionResizeMode(3, QHeaderView.Stretch)
        self.table.horizontalHeader().setSectionResizeMode(4, QHeaderView.ResizeToContents)
        self.table.verticalHeader().setDefaultSectionSize(38)

        pages = template["pages"]
        self.table.setRowCount(len(pages))

        for r, p in enumerate(pages):
            p_idx = int(p["page_index"])
            meta = p.get("layout_meta", {})
            is_land = bool(meta.get("landscape", False))

            # Col 0: Checkbox
            chk_item = QTableWidgetItem()
            chk_item.setFlags(Qt.ItemIsEnabled | Qt.ItemIsUserCheckable)
            chk_item.setCheckState(Qt.Checked)
            chk_item.setData(Qt.UserRole, p_idx)
            self.table.setItem(r, 0, chk_item)

            # Col 1: Sheet Index
            idx_item = QTableWidgetItem(f"P{p_idx}")
            idx_item.setFlags(Qt.ItemIsEnabled)
            idx_item.setTextAlignment(Qt.AlignCenter)
            self.table.setItem(r, 1, idx_item)

            # Col 2: Sheet Name
            name_item = QTableWidgetItem(str(p["sheet_name"]))
            name_item.setFlags(Qt.ItemIsEnabled)
            self.table.setItem(r, 2, name_item)

            # Col 3: Orientation ComboBox
            cmb = QComboBox()
            cmb.addItem("Portrait — A4 Vertical (عمودی)", False)
            cmb.addItem("Landscape — A4 Horizontal (افقی)", True)
            cmb.setCurrentIndex(1 if is_land else 0)
            self.table.setCellWidget(r, 3, cmb)

            # Col 4: Single-Sheet Print / PDF buttons
            act_w = QWidget()
            act_l = QHBoxLayout(act_w)
            act_l.setContentsMargins(4, 2, 4, 2)
            act_l.setSpacing(4)

            btn_s_pdf = QPushButton("PDF This Sheet")
            btn_s_pdf.setObjectName("secondaryBtn")
            btn_s_pdf.setToolTip(f"Generate & open a standalone PDF containing only Sheet P{p_idx}")
            btn_s_pdf.clicked.connect(lambda _, pid=p_idx: self.action_open_single_sheet_pdf(pid))
            act_l.addWidget(btn_s_pdf)

            btn_s_prt = QPushButton("Print Sheet...")
            btn_s_prt.setToolTip(f"Print only Sheet P{p_idx} directly to a printer")
            btn_s_prt.clicked.connect(lambda _, pid=p_idx: self.action_print_single_sheet(pid))
            act_l.addWidget(btn_s_prt)

            self.table.setCellWidget(r, 4, act_w)

        layout.addWidget(self.table, 1)

        # Bottom Action Bar
        bot_bar = QHBoxLayout()
        bot_bar.setSpacing(8)

        btn_save_pdf = QPushButton("Save Orientations && Open Full PDF")
        btn_save_pdf.setObjectName("secondaryBtn")
        btn_save_pdf.clicked.connect(lambda: self.action_save_and_build_pdf(open_after=True, close_dialog=False))
        bot_bar.addWidget(btn_save_pdf)

        btn_print_checked = QPushButton("Print Checked Sheets to Printer...")
        btn_print_checked.clicked.connect(self.action_print_checked_sheets)
        bot_bar.addWidget(btn_print_checked)

        bot_bar.addStretch()

        btn_done = QPushButton("Save && Done")
        btn_done.setObjectName("successBtn")
        btn_done.clicked.connect(lambda: self.action_save_and_build_pdf(open_after=False, close_dialog=True))
        bot_bar.addWidget(btn_done)

        layout.addLayout(bot_bar)

    def _set_all_orientations(self, is_landscape: bool):
        for r in range(self.table.rowCount()):
            cmb = self.table.cellWidget(r, 3)
            if isinstance(cmb, QComboBox):
                cmb.setCurrentIndex(1 if is_landscape else 0)

    def _apply_ui_orientations_to_template_and_db(self) -> None:
        """Saves per-sheet orientation flags to `template['pages']` and updates SQLite."""
        pages_meta_updates: Dict[int, Dict[str, Any]] = {}
        for r, p in enumerate(self.template["pages"]):
            p_idx = int(p["page_index"])
            cmb = self.table.cellWidget(r, 3)
            is_land = bool(cmb.currentData()) if isinstance(cmb, QComboBox) else False
            meta = p.setdefault("layout_meta", {})
            prev_land = bool(meta.get("landscape", False))
            meta["landscape"] = is_land
            pages_meta_updates[p_idx] = meta

            # Also update normalized cell coordinates if orientation changed or if requested
            if prev_land != is_land or self.import_mode:
                cell_norm_map, _ = MultiOrientationFormPrinter.compute_sheet_table_geometry(p, is_land)
                conn = sqlite3.connect(self.db_path)
                try:
                    cur = conn.cursor()
                    for (rr, cc), (nx, ny, nw, nh) in cell_norm_map.items():
                        coord = f"{get_column_letter(cc)}{rr}"
                        cur.execute(
                            """
                            UPDATE template_fields
                               SET norm_x = ?, norm_y = ?, norm_w = ?, norm_h = ?
                             WHERE template_id = ? AND page_index = ? AND cell_coordinate = ?
                            """,
                            (nx, ny, nw, nh, self.template["id"], p_idx, coord)
                        )
                    conn.commit()
                finally:
                    conn.close()

        raw_pdf = self.template.get("printable_pdf_path") or os.path.join(
            "data", "printable_pdfs", f"{self.template['id']}_{self.template['name']}.pdf"
        )
        if "data" in raw_pdf and not os.path.exists(os.path.dirname(raw_pdf)):
            raw_pdf = os.path.normpath(raw_pdf[raw_pdf.find("data"):])

        self.template["printable_pdf_path"] = raw_pdf
        update_template_in_sqlite(
            self.db_path,
            self.template["id"],
            self.template["name"],
            raw_pdf,
            pages_meta_updates
        )
        self.orientations_changed = True

    def _get_checked_page_indices(self) -> List[int]:
        checked = []
        for r in range(self.table.rowCount()):
            it = self.table.item(r, 0)
            if it and it.checkState() == Qt.Checked:
                checked.append(int(it.data(Qt.UserRole)))
        return checked

    def action_open_single_sheet_pdf(self, page_idx: int):
        self._apply_ui_orientations_to_template_and_db()
        tid = self.template["id"]
        tname = self.template["name"]
        out_pdf = os.path.join("data", "printable_pdfs", f"{tid}_{tname}_Sheet_P{page_idx}.pdf")
        MultiOrientationFormPrinter.generate_pdf(
            out_pdf, tid, tname, self.template.get("version", 1),
            self.template["pages"], selected_page_indices=[page_idx]
        )
        abs_pdf = os.path.abspath(out_pdf)
        if sys.platform.startswith("win"):
            os.startfile(abs_pdf)
        else:
            QMessageBox.information(self, "Sheet PDF Generated", f"Sheet P{page_idx} PDF saved to:\n{abs_pdf}")

    def action_print_single_sheet(self, page_idx: int):
        self._apply_ui_orientations_to_template_and_db()
        MultiOrientationFormPrinter.print_to_windows_printer(
            self,
            self.template["id"],
            self.template["name"],
            self.template.get("version", 1),
            self.template["pages"],
            selected_page_indices=[page_idx]
        )

    def action_print_checked_sheets(self):
        self._apply_ui_orientations_to_template_and_db()
        checked = self._get_checked_page_indices()
        if not checked:
            QMessageBox.information(self, "No Sheets Checked", "Please check at least one sheet in the table to print.")
            return
        MultiOrientationFormPrinter.print_to_windows_printer(
            self,
            self.template["id"],
            self.template["name"],
            self.template.get("version", 1),
            self.template["pages"],
            selected_page_indices=checked
        )

    def action_save_and_build_pdf(self, open_after: bool = False, close_dialog: bool = True):
        self._apply_ui_orientations_to_template_and_db()
        checked = self._get_checked_page_indices()
        pdf_path = self.template["printable_pdf_path"]
        MultiOrientationFormPrinter.generate_pdf(
            pdf_path,
            self.template["id"],
            self.template["name"],
            self.template.get("version", 1),
            self.template["pages"],
            selected_page_indices=checked if checked else None
        )
        if open_after:
            abs_pdf = os.path.abspath(pdf_path)
            if sys.platform.startswith("win"):
                os.startfile(abs_pdf)
            else:
                QMessageBox.information(self, "Printable PDF Ready", f"PDF generated at:\n{abs_pdf}")
        if close_dialog:
            self.accept()


class EditTemplateDialog(QDialog):
    """
    Dialog to Edit an existing Template:
    - Rename template display name.
    - Optionally replace/re-parse the Master Excel (.xlsx) file.
    - Configure per-sheet orientation (Portrait vs Landscape) and rebuild the PDF.
    """
    def __init__(self, parent: QWidget, db, db_path: str, template: Dict[str, Any]):
        super().__init__(parent)
        self.db = db
        self.db_path = db_path
        self.template = template
        self.new_excel_path: Optional[str] = None
        self.saved_ok = False

        self.setWindowTitle(f"Edit Template — {template['id']} ({template['name']})")
        self.resize(680, 420)
        self.setLayoutDirection(Qt.LeftToRight)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(14, 14, 14, 14)
        layout.setSpacing(10)

        # Row 1: Template ID & Name
        form_row1 = QHBoxLayout()
        form_row1.addWidget(QLabel(f"Template ID:  [{template['id']}]     |     Template Name:"))
        self.txt_name = QLineEdit(str(template.get("name", "")))
        form_row1.addWidget(self.txt_name, 1)
        layout.addLayout(form_row1)

        # Row 2: Master Excel File replacement (optional)
        form_row2 = QHBoxLayout()
        form_row2.addWidget(QLabel("Master Excel (.xlsx):"))
        self.txt_excel = QLineEdit(str(template.get("master_file_path", "")))
        self.txt_excel.setReadOnly(True)
        form_row2.addWidget(self.txt_excel, 1)

        btn_browse_xls = QPushButton("Replace Excel File...")
        btn_browse_xls.setObjectName("secondaryBtn")
        btn_browse_xls.clicked.connect(self.action_browse_replacement_excel)
        form_row2.addWidget(btn_browse_xls)
        layout.addLayout(form_row2)

        # Row 3: Per-Sheet Orientation Table
        lbl_sh = QLabel("Per-Sheet Page Orientation (Portrait vs. Landscape):")
        lbl_sh.setStyleSheet("font-weight: bold; color: #60A5FA; margin-top: 4px;")
        layout.addWidget(lbl_sh)

        self.table_sheets = QTableWidget()
        self.table_sheets.setColumnCount(3)
        self.table_sheets.setHorizontalHeaderLabels(["Sheet #", "Sheet Title", "Printable Orientation"])
        self.table_sheets.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeToContents)
        self.table_sheets.horizontalHeader().setSectionResizeMode(1, QHeaderView.Stretch)
        self.table_sheets.horizontalHeader().setSectionResizeMode(2, QHeaderView.Stretch)
        self._populate_sheets_table(self.template["pages"])
        layout.addWidget(self.table_sheets, 1)

        # Bottom Buttons
        bot = QHBoxLayout()
        bot.addStretch()
        btn_cancel = QPushButton("Cancel")
        btn_cancel.setObjectName("secondaryBtn")
        btn_cancel.clicked.connect(self.reject)
        bot.addWidget(btn_cancel)

        btn_save = QPushButton("Save Changes && Rebuild PDF")
        btn_save.setObjectName("successBtn")
        btn_save.clicked.connect(self.action_save_changes)
        bot.addWidget(btn_save)
        layout.addLayout(bot)

    def _populate_sheets_table(self, pages: List[Dict[str, Any]]):
        self.table_sheets.setRowCount(len(pages))
        for r, p in enumerate(pages):
            p_idx = int(p["page_index"])
            is_land = bool(p.get("layout_meta", {}).get("landscape", False))

            it_idx = QTableWidgetItem(f"P{p_idx}")
            it_idx.setFlags(Qt.ItemIsEnabled)
            it_idx.setTextAlignment(Qt.AlignCenter)
            self.table_sheets.setItem(r, 0, it_idx)

            it_name = QTableWidgetItem(str(p["sheet_name"]))
            it_name.setFlags(Qt.ItemIsEnabled)
            self.table_sheets.setItem(r, 1, it_name)

            cmb = QComboBox()
            cmb.addItem("Portrait — A4 Vertical (عمودی)", False)
            cmb.addItem("Landscape — A4 Horizontal (افقی)", True)
            cmb.setCurrentIndex(1 if is_land else 0)
            self.table_sheets.setCellWidget(r, 2, cmb)

    def action_browse_replacement_excel(self):
        fp, _ = QFileDialog.getOpenFileName(
            self, "Select Replacement Master Excel Workbook (.xlsx)", "", "Excel Workbook (*.xlsx)"
        )
        if fp:
            self.new_excel_path = fp
            self.txt_excel.setText(fp)
            if not self.txt_name.text().strip():
                self.txt_name.setText(os.path.splitext(os.path.basename(fp))[0])

    def action_save_changes(self):
        new_name = self.txt_name.text().strip()
        if not new_name:
            QMessageBox.warning(self, "Invalid Name", "Template Name cannot be empty.")
            return

        tid = self.template["id"]
        pdf_out = os.path.join("data", "printable_pdfs", f"{tid}_{new_name}.pdf")

        if self.new_excel_path and os.path.exists(self.new_excel_path):
            from formocr.core.excel_engine import ExcelTemplateEngine
            dest_excel = os.path.join("data", "templates", f"{tid}_{os.path.basename(self.new_excel_path)}")
            os.makedirs(os.path.dirname(dest_excel), exist_ok=True)
            shutil.copy2(self.new_excel_path, dest_excel)
            pages, fields = ExcelTemplateEngine.parse_workbook(dest_excel, tid)
            for r, p in enumerate(pages):
                is_land = False
                if r < self.table_sheets.rowCount():
                    cmb = self.table_sheets.cellWidget(r, 2)
                    if isinstance(cmb, QComboBox):
                        is_land = bool(cmb.currentData())
                p.setdefault("layout_meta", {})["landscape"] = is_land
                cell_norm_map, _ = MultiOrientationFormPrinter.compute_sheet_table_geometry(p, is_land)
                for f in fields:
                    if int(f["page_index"]) == int(p["page_index"]):
                        rc = (int(f["row_index"]), int(f["col_index"]))
                        if rc in cell_norm_map:
                            f["norm_x"], f["norm_y"], f["norm_w"], f["norm_h"] = cell_norm_map[rc]

            delete_template_from_sqlite(self.db_path, tid)
            MultiOrientationFormPrinter.generate_pdf(pdf_out, tid, new_name, 1, pages)
            self.db.save_template(tid, new_name, os.path.basename(self.new_excel_path), dest_excel, pdf_out, pages, fields, 1)
        else:
            pages = self.template["pages"]
            pages_meta_updates: Dict[int, Dict[str, Any]] = {}
            for r, p in enumerate(pages):
                p_idx = int(p["page_index"])
                cmb = self.table_sheets.cellWidget(r, 2)
                is_land = bool(cmb.currentData()) if isinstance(cmb, QComboBox) else False
                meta = p.setdefault("layout_meta", {})
                prev_land = bool(meta.get("landscape", False))
                meta["landscape"] = is_land
                pages_meta_updates[p_idx] = meta

                if prev_land != is_land:
                    cell_norm_map, _ = MultiOrientationFormPrinter.compute_sheet_table_geometry(p, is_land)
                    conn = sqlite3.connect(self.db_path)
                    try:
                        cur = conn.cursor()
                        for (rr, cc), (nx, ny, nw, nh) in cell_norm_map.items():
                            coord = f"{get_column_letter(cc)}{rr}"
                            cur.execute(
                                """
                                UPDATE template_fields
                                   SET norm_x = ?, norm_y = ?, norm_w = ?, norm_h = ?
                                 WHERE template_id = ? AND page_index = ? AND cell_coordinate = ?
                                """,
                                (nx, ny, nw, nh, tid, p_idx, coord)
                            )
                        conn.commit()
                    finally:
                        conn.close()

            MultiOrientationFormPrinter.generate_pdf(pdf_out, tid, new_name, self.template.get("version", 1), pages)
            update_template_in_sqlite(self.db_path, tid, new_name, pdf_out, pages_meta_updates)

        self.saved_ok = True
        self.accept()
