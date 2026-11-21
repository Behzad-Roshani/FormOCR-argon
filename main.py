# -*- coding: utf-8 -*-
"""
FormOCR Industrial Edition v2.8.1 — Main Desktop GUI Application (PySide6 / Qt6).
Upgrades in v2.3:
1. Zero-lag image loading & instant rotation (no automatic heavy OCR on click/rotate).
2. Explicit workflow controls: 'Auto-Detect QR' and 'Process Checked' buttons.
3. Background QThread processing (BatchOCRWorker) with live Progress Bar & Cancel button.
4. Dual-table Template Studio: Column-Level Validation Rules + Single-Cell Overrides.
5. Checkable batch queue with smart status filters, scan deletion, persistent folder memory,
   and dual Excel export modes (Merged Single Workbook vs. Batch Separate Files).
"""
import os
import sys
import time
import shutil
from datetime import datetime
from typing import Dict, Any, List, Optional

import cv2
import numpy as np
import openpyxl
from openpyxl.utils import get_column_letter

from PySide6.QtCore import Qt, QThread, Signal, QSettings
from PySide6.QtGui import QAction, QColor, QFont, QImage, QPixmap, QBrush, QGuiApplication
from PySide6.QtWidgets import (
    QApplication, QMainWindow, QWidget, QVBoxLayout, QHBoxLayout,
    QTabWidget, QDockWidget, QListWidget, QListWidgetItem, QLabel,
    QPushButton, QFileDialog, QTableWidget, QTableWidgetItem, QHeaderView,
    QComboBox, QMessageBox, QSplitter, QStatusBar, QDialog, QProgressBar,
    QFrame, QInputDialog, QAbstractItemView
)

from formocr.core.database import DatabaseManager
from formocr.core.excel_engine import ExcelTemplateEngine
from formocr.core.pdf_generator import PrintableFormGenerator
from formocr.core.vision_pipeline import VisionPipeline, load_image_unicode
from formocr.core.ocr_engine import HandwrittenOCREngine, validate_cell_value
from formocr.core.license_manager import LicenseManager
from formocr.utils.persian_text import normalize_numeric_string
from formocr.ui.grid_calibrator import (
    InteractiveGridCalibratorDialog,
    slice_cell_with_border_eraser
)
from formocr.ui.splash_3d import Industrial3DSplashScreen
from formocr.ui.template_manager import (
    MultiOrientationFormPrinter,
    PrintAndOrientationDialog,
    EditTemplateDialog,
    delete_template_from_sqlite,
    DataTypeComboDelegate,
    format_data_type_display,
    parse_data_type_from_text
)

# Preserve original Portrait PDF generator (top-center QR & separated fiducials) and hook multi-orientation support
MultiOrientationFormPrinter._orig_portrait_generate_pdf = staticmethod(PrintableFormGenerator.generate_pdf)
PrintableFormGenerator.generate_pdf = staticmethod(MultiOrientationFormPrinter.generate_pdf)


DATA_TYPE_OPTIONS = [
    ("float",   "Decimal / Float"),
    ("int",     "Integer"),
    ("date",    "Date (YYYY/MM/DD)"),
    ("time",    "Time (HH:MM)"),
    ("percent", "Percentage (%)"),
    ("code",    "Numeric Code / ID"),
    ("str",     "Text / String"),
]


def infer_smart_data_type(col_header: str, current_type: str) -> str:
    """Auto-infers 'date' or 'time' from Persian/English column headers if not already set."""
    t = (current_type or "float").strip().lower()
    if t in ("date", "time", "percent", "code", "int"):
        return t
    hdr = (col_header or "").strip()
    if "تاریخ" in hdr or "date" in hdr.lower():
        return "date"
    if "ساعت" in hdr or "زمان" in hdr or "time" in hdr.lower():
        return "time"
    if "درصد" in hdr or "%" in hdr:
        return "percent"
    return t if t in ("float", "int", "str") else "float"


def create_data_type_combobox(selected_type: str = "float") -> QComboBox:
    """Creates a styled QComboBox populated with standard industrial data types."""
    cmb = QComboBox()
    norm_t = (selected_type or "float").strip().lower()
    sel_idx = 0
    for idx, (code_val, label_txt) in enumerate(DATA_TYPE_OPTIONS):
        cmb.addItem(label_txt, code_val)
        if code_val == norm_t:
            sel_idx = idx
    cmb.setCurrentIndex(sel_idx)
    return cmb


def create_data_type_table_item(selected_type: str = "float") -> QTableWidgetItem:
    """Creates a fast, zero-overhead QTableWidgetItem backed by DataTypeComboDelegate."""
    norm_t = (selected_type or "float").strip().lower()
    it = QTableWidgetItem(format_data_type_display(norm_t))
    it.setData(Qt.UserRole, norm_t)
    it.setTextAlignment(Qt.AlignCenter)
    return it


def get_table_row_data_type(table: QTableWidget, row: int, col: int = 3) -> str:
    """Reads the data type code from a delegate-backed QTableWidgetItem (or QComboBox fallback)."""
    w = table.cellWidget(row, col)
    if isinstance(w, QComboBox):
        return str(w.currentData() or "float")
    it = table.item(row, col)
    if not it:
        return "float"
    role_val = it.data(Qt.UserRole)
    if role_val:
        return str(role_val).strip().lower()
    return parse_data_type_from_text(it.text())


def set_table_row_data_type(table: QTableWidget, row: int, col: int, type_code: str):
    """Updates the data type on a delegate-backed QTableWidgetItem in O(1) time without creating widgets."""
    norm_t = (type_code or "float").strip().lower()
    it = table.item(row, col)
    if it is None:
        table.setItem(row, col, create_data_type_table_item(norm_t))
    else:
        it.setData(Qt.UserRole, norm_t)
        it.setText(format_data_type_display(norm_t))


def validate_cell_value_v26(
    val_str: str,
    conf: float,
    expected_type: str,
    min_val: Optional[float],
    max_val: Optional[float]
):
    """Extended validator supporting float, int, date, time, percent, code, and str."""
    raw = (val_str or "").strip()
    if raw == "":
        return "EMPTY", "Empty cell"

    etype = (expected_type or "float").strip().lower()

    if etype == "date":
        # Accept digits with '/', '-', '.' or 4-8 digit compact date numbers
        cleaned = raw.replace("/", "").replace("-", "").replace(".", "").replace(" ", "")
        if not cleaned.isdigit() or len(cleaned) < 2:
            return "RED", f"Invalid Date format: '{raw}' (Expected e.g. 1403/08/15)"
        if conf < 0.78:
            return "YELLOW", f"Low confidence Date ({int(conf*100)}%)"
        return "GREEN", f"Valid Date ({int(conf*100)}%)"

    if etype == "time":
        # Accept HH:MM, HH.MM, or 1-4 digit hour/time
        cleaned = raw.replace(":", "").replace(".", "").replace(" ", "")
        if not cleaned.isdigit() or len(cleaned) > 6:
            return "RED", f"Invalid Time format: '{raw}' (Expected e.g. 14:30)"
        if ":" in raw or "." in raw:
            parts = raw.replace(".", ":").split(":")
            try:
                hh = int(parts[0])
                mm = int(parts[1]) if len(parts) > 1 and parts[1] != "" else 0
                if not (0 <= hh <= 24 and 0 <= mm <= 59):
                    return "RED", f"Time out of range: '{raw}' (00:00 - 24:00)"
            except ValueError:
                return "RED", f"Invalid Time: '{raw}'"
        else:
            try:
                v_num = float(raw)
                if min_val is not None and v_num < min_val:
                    return "RED", f"Time {v_num} < Min ({min_val})"
                if max_val is not None and v_num > max_val:
                    return "RED", f"Time {v_num} > Max ({max_val})"
            except ValueError:
                pass
        if conf < 0.78:
            return "YELLOW", f"Low confidence Time ({int(conf*100)}%)"
        return "GREEN", f"Valid Time ({int(conf*100)}%)"

    if etype in ("code", "str"):
        if etype == "code":
            cleaned = raw.replace("-", "").replace("/", "").replace(".", "").replace(" ", "")
            if not cleaned.isalnum():
                return "YELLOW", f"Review Code '{raw}'"
        if conf < 0.75:
            return "YELLOW", f"Low confidence ({int(conf*100)}%)"
        return "GREEN", f"Verified ({int(conf*100)}%)"

    if etype == "percent":
        eff_min = 0.0 if min_val is None else min_val
        eff_max = 100.0 if max_val is None else max_val
        return validate_cell_value(raw.replace("%", "").strip(), conf, "float", eff_min, eff_max)

    if etype == "int":
        try:
            f_val = float(raw)
            if not f_val.is_integer():
                return "RED", f"Type Error: '{raw}' is decimal, expected Integer"
        except ValueError:
            return "RED", f"Invalid Integer: '{raw}'"
        return validate_cell_value(raw, conf, "int", min_val, max_val)

    return validate_cell_value(raw, conf, "float", min_val, max_val)



DARK_STYLESHEET = """
QMainWindow, QWidget {
    background-color: #14161A;
    color: #E2E8F0;
    font-family: 'Segoe UI', Tahoma, Arial, sans-serif;
    font-size: 12px;
}
QMenuBar {
    background-color: #1A1D24;
    color: #E2E8F0;
    border-bottom: 1px solid #2A2E39;
    padding: 2px 6px;
}
QMenuBar::item {
    padding: 5px 10px;
    border-radius: 4px;
}
QMenuBar::item:selected {
    background-color: #2563EB;
    color: #FFFFFF;
}
QMenu {
    background-color: #1E222A;
    color: #E2E8F0;
    border: 1px solid #334155;
    padding: 4px;
}
QMenu::item {
    padding: 6px 24px 6px 12px;
    border-radius: 3px;
}
QMenu::item:selected {
    background-color: #2563EB;
    color: #FFFFFF;
}
QTabWidget::pane {
    border: 1px solid #262A34;
    background: #181B20;
    border-radius: 4px;
}
QTabBar::tab {
    background: #1E222A;
    color: #94A3B8;
    padding: 7px 16px;
    margin-right: 2px;
    border: 1px solid #262A34;
    border-bottom: none;
    border-top-left-radius: 4px;
    border-top-right-radius: 4px;
    font-weight: 600;
}
QTabBar::tab:selected {
    background: #2563EB;
    color: #FFFFFF;
    border-color: #2563EB;
}
QDockWidget {
    border: 1px solid #262A34;
    font-weight: 600;
    color: #CBD5E1;
}
QDockWidget::title {
    background: #1E222A;
    padding: 6px 10px;
    border-bottom: 1px solid #262A34;
}
QPushButton {
    background-color: #2563EB;
    color: #FFFFFF;
    border: 1px solid #3B82F6;
    border-radius: 4px;
    padding: 5px 12px;
    min-height: 24px;
    font-weight: 600;
}
QPushButton:hover {
    background-color: #1D4ED8;
}
QPushButton:disabled {
    background-color: #1E293B;
    color: #64748B;
    border-color: #334155;
}
QPushButton#secondaryBtn {
    background-color: #262B36;
    color: #E2E8F0;
    border: 1px solid #3B4252;
}
QPushButton#secondaryBtn:hover {
    background-color: #333A48;
}
QPushButton#successBtn {
    background-color: #059669;
    color: #FFFFFF;
    border: 1px solid #10B981;
}
QPushButton#successBtn:hover {
    background-color: #047857;
}
QPushButton#dangerBtn {
    background-color: #991B1B;
    color: #FEE2E2;
    border: 1px solid #DC2626;
}
QPushButton#dangerBtn:hover {
    background-color: #7F1D1D;
}
QTableWidget {
    background-color: #181B20;
    alternate-background-color: #1E222A;
    gridline-color: #2D3340;
    color: #F1F5F9;
    selection-background-color: #2563EB;
    selection-color: #FFFFFF;
    border: 1px solid #262A34;
}
QHeaderView::section {
    background-color: #1E222A;
    color: #CBD5E1;
    padding: 5px;
    border: 1px solid #2D3340;
    font-weight: 600;
}
QListWidget, QLineEdit, QComboBox {
    background-color: #1E222A;
    border: 1px solid #334155;
    color: #F8FAFC;
    padding: 4px 8px;
    min-height: 22px;
    border-radius: 4px;
}
QListWidget::item {
    padding: 6px 8px;
    margin: 2px 0px;
    border-radius: 4px;
    border-left: 4px solid transparent;
}
QListWidget::item:hover {
    background-color: #263040;
}
QListWidget::item:selected,
QListWidget::item:selected:active,
QListWidget::item:selected:!active {
    background-color: #0284C7;
    color: #FFFFFF;
    font-weight: bold;
    border-left: 5px solid #10B981;
}
QProgressBar {
    background-color: #1E222A;
    border: 1px solid #334155;
    border-radius: 4px;
    text-align: center;
    color: #FFFFFF;
    font-weight: bold;
    min-height: 18px;
}
QProgressBar::chunk {
    background-color: #2563EB;
    border-radius: 3px;
}
QStatusBar {
    background-color: #0F1115;
    color: #94A3B8;
    border-top: 1px solid #262A34;
    font-size: 11px;
}
"""

LIGHT_STYLESHEET = """
QMainWindow, QWidget {
    background-color: #F8FAFC;
    color: #1E293B;
    font-family: 'Segoe UI', Tahoma, Arial, sans-serif;
    font-size: 12px;
}
QMenuBar {
    background-color: #F1F5F9;
    color: #0F172A;
    border-bottom: 1px solid #CBD5E1;
    padding: 2px 6px;
}
QMenuBar::item:selected {
    background-color: #2563EB;
    color: #FFFFFF;
}
QMenu {
    background-color: #FFFFFF;
    color: #1E293B;
    border: 1px solid #CBD5E1;
    padding: 4px;
}
QMenu::item:selected {
    background-color: #2563EB;
    color: #FFFFFF;
}
QTabWidget::pane {
    border: 1px solid #CBD5E1;
    background: #FFFFFF;
    border-radius: 4px;
}
QTabBar::tab {
    background: #E2E8F0;
    color: #475569;
    padding: 7px 16px;
    margin-right: 2px;
    border: 1px solid #CBD5E1;
    border-bottom: none;
    border-top-left-radius: 4px;
    border-top-right-radius: 4px;
    font-weight: 600;
}
QTabBar::tab:selected {
    background: #2563EB;
    color: #FFFFFF;
}
QDockWidget::title {
    background: #E2E8F0;
    padding: 6px 10px;
    border-bottom: 1px solid #CBD5E1;
    font-weight: 600;
}
QPushButton {
    background-color: #2563EB;
    color: #FFFFFF;
    border: 1px solid #1D4ED8;
    border-radius: 4px;
    padding: 5px 12px;
    min-height: 24px;
    font-weight: 600;
}
QPushButton:hover {
    background-color: #1D4ED8;
}
QPushButton#secondaryBtn {
    background-color: #E2E8F0;
    color: #1E293B;
    border: 1px solid #CBD5E1;
}
QPushButton#secondaryBtn:hover {
    background-color: #CBD5E1;
}
QPushButton#successBtn {
    background-color: #059669;
    color: #FFFFFF;
    border: 1px solid #047857;
}
QPushButton#dangerBtn {
    background-color: #DC2626;
    color: #FFFFFF;
    border: 1px solid #B91C1C;
}
QTableWidget {
    background-color: #FFFFFF;
    gridline-color: #CBD5E1;
    color: #0F172A;
    selection-background-color: #BFDBFE;
    selection-color: #0F172A;
    border: 1px solid #CBD5E1;
}
QHeaderView::section {
    background-color: #F1F5F9;
    color: #1E293B;
    padding: 5px;
    border: 1px solid #CBD5E1;
    font-weight: 600;
}
QListWidget, QLineEdit, QComboBox {
    background-color: #FFFFFF;
    border: 1px solid #CBD5E1;
    color: #0F172A;
    padding: 4px 8px;
    min-height: 22px;
    border-radius: 4px;
}
QListWidget::item {
    padding: 6px 8px;
    margin: 2px 0px;
    border-radius: 4px;
    border-left: 4px solid transparent;
}
QListWidget::item:hover {
    background-color: #E2E8F0;
}
QListWidget::item:selected,
QListWidget::item:selected:active,
QListWidget::item:selected:!active {
    background-color: #0284C7;
    color: #FFFFFF;
    font-weight: bold;
    border-left: 5px solid #059669;
}
QProgressBar {
    background-color: #E2E8F0;
    border: 1px solid #CBD5E1;
    border-radius: 4px;
    text-align: center;
    color: #0F172A;
    font-weight: bold;
    min-height: 18px;
}
QProgressBar::chunk {
    background-color: #2563EB;
    border-radius: 3px;
}
QStatusBar {
    background-color: #E2E8F0;
    color: #334155;
    border-top: 1px solid #CBD5E1;
    font-size: 11px;
}
"""


def rotate_bgr_image(bgr: np.ndarray, angle_deg: int) -> np.ndarray:
    """Fast lossless 90-degree step rotation using OpenCV."""
    angle = angle_deg % 360
    if angle == 90:
        return cv2.rotate(bgr, cv2.ROTATE_90_CLOCKWISE)
    elif angle == 180:
        return cv2.rotate(bgr, cv2.ROTATE_180)
    elif angle == 270:
        return cv2.rotate(bgr, cv2.ROTATE_90_COUNTERCLOCKWISE)
    return bgr


def cv2_to_qpixmap(bgr_img: np.ndarray, max_w: int = 800, max_h: int = 1000) -> QPixmap:
    rgb = cv2.cvtColor(bgr_img, cv2.COLOR_BGR2RGB)
    h, w, ch = rgb.shape
    bytes_per_line = ch * w
    qimg = QImage(rgb.data, w, h, bytes_per_line, QImage.Format_RGB888).copy()
    pix = QPixmap.fromImage(qimg)
    return pix.scaled(max_w, max_h, Qt.KeepAspectRatio, Qt.SmoothTransformation)


def resolve_local_template_path(raw_path: str) -> str:
    """Safely resolves master Excel path across environments."""
    resolved = os.path.normpath(raw_path)
    if not os.path.exists(resolved):
        if "data" in resolved:
            idx = resolved.find("data")
            alt1 = os.path.normpath(resolved[idx:])
            if os.path.exists(alt1):
                return alt1
        alt2 = os.path.join("data", "templates", os.path.basename(raw_path))
        if os.path.exists(alt2):
            return alt2
    return resolved


def export_verified_to_target_path(
    master_excel_path: str,
    target_out_path: str,
    page_cell_values: Dict[int, Dict[str, Any]]
) -> str:
    """
    Copies master Excel file to user-selected path, injects verified values,
    applies strict horizontal & vertical center alignment to every filled cell
    (including Date and Time columns), and scales font size proportionally to cell dimensions.
    """
    from datetime import time as dt_time
    from openpyxl.styles import Alignment, Font as XlFont

    src_path = resolve_local_template_path(master_excel_path)
    os.makedirs(os.path.dirname(os.path.abspath(target_out_path)), exist_ok=True)
    shutil.copy2(src_path, target_out_path)

    wb = openpyxl.load_workbook(target_out_path)
    center_align = Alignment(horizontal="center", vertical="center", wrap_text=False)

    for page_idx, cell_map in page_cell_values.items():
        if 1 <= page_idx <= len(wb.sheetnames):
            ws = wb[wb.sheetnames[page_idx - 1]]
            for coord, raw_val in cell_map.items():
                if raw_val is None or str(raw_val).strip() == "":
                    continue
                val_str = str(raw_val).strip()
                cell = ws[coord]

                # Inject value with native Excel type (Time, Float, Int, or Date string)
                try:
                    if ":" in val_str and len(val_str.split(":")) == 2:
                        hh_s, mm_s = val_str.split(":")
                        if hh_s.isdigit() and mm_s.isdigit():
                            hh_i, mm_i = int(hh_s), int(mm_s)
                            if 0 <= hh_i <= 23 and 0 <= mm_i <= 59:
                                cell.value = dt_time(hh_i, mm_i)
                                cell.number_format = "h:mm"
                            else:
                                cell.value = val_str
                        else:
                            cell.value = val_str
                    elif "/" in val_str:
                        cell.value = val_str
                    elif "." in val_str:
                        cell.value = float(val_str)
                    elif val_str.lstrip("-").isdigit():
                        cell.value = int(val_str)
                    else:
                        cell.value = val_str
                except Exception:
                    cell.value = val_str

                # Force horizontal & vertical center alignment for ALL columns (including Date & Time)
                cell.alignment = center_align

                # Scale font size proportionally to row height and column width so values are large & crisp
                row_h = ws.row_dimensions[cell.row].height or 22.0
                col_letter = get_column_letter(cell.column)
                col_w = ws.column_dimensions[col_letter].width or 12.0

                orig_font = cell.font
                orig_size = float(orig_font.size) if (orig_font and orig_font.size) else 11.0
                size_by_h = max(12, min(16, int(round(row_h * 0.32))))
                if len(val_str) >= 8 and col_w <= 15.0:
                    target_size = min(size_by_h, 14)
                else:
                    target_size = size_by_h
                target_size = max(int(round(orig_size)), target_size)

                cell.font = XlFont(
                    name=(orig_font.name if (orig_font and orig_font.name) else "Calibri"),
                    size=target_size,
                    bold=(orig_font.bold if orig_font else False),
                    italic=(orig_font.italic if orig_font else False),
                    color=(orig_font.color if orig_font else None),
                )

    wb.save(target_out_path)
    return target_out_path


class BatchOCRWorker(QThread):
    """Background worker thread for non-blocking QR detection, homography, and OCR."""
    progress_updated = Signal(int, str)
    scan_completed = Signal(int, dict)
    batch_finished = Signal(int, bool)

    def __init__(
        self,
        mode: str,
        tasks: List[Dict[str, Any]],
        templates_by_id: Dict[str, Dict[str, Any]],
        ocr_engine: HandwrittenOCREngine
    ):
        super().__init__()
        self.mode = mode  # "qr_only" or "full_ocr"
        self.tasks = tasks
        self.templates_by_id = templates_by_id
        self.ocr_engine = ocr_engine
        self._cancel_requested = False

    def request_cancel(self):
        self._cancel_requested = True

    def run(self):
        total_scans = len(self.tasks)
        completed_scans = 0

        for s_idx, task in enumerate(self.tasks):
            if self._cancel_requested:
                break

            scan_id = task["id"]
            fp = task["filepath"]
            rot = task.get("rotation", 0)
            fname = os.path.basename(fp)

            bgr = load_image_unicode(fp)
            if bgr is None:
                continue
            if rot != 0:
                bgr = rotate_bgr_image(bgr, rot)

            # Step 1: Fast QR detection
            self.progress_updated.emit(
                int((s_idx / max(1, total_scans)) * 100),
                f"[{s_idx + 1}/{total_scans}] Reading QR code: {fname}..."
            )
            qr_info = VisionPipeline.detect_qr_payload(bgr)
            tid = task["template_id"]
            p_idx = task["page_index"]
            qr_raw = "Manual"

            if qr_info:
                qr_raw = qr_info.get("raw", "QR OK")
                det_tid = qr_info.get("template_id")
                det_pidx = qr_info.get("page_index")
                if det_tid in self.templates_by_id:
                    tid = det_tid
                    p_idx = int(det_pidx or 1)

            if self.mode == "qr_only":
                payload = {
                    "mode": "qr_only",
                    "template_id": tid,
                    "page_index": p_idx,
                    "qr_raw": qr_raw,
                }
                self.scan_completed.emit(scan_id, payload)
                completed_scans += 1
                continue

            # Step 2: 4-Corner Homography & Perspective Warp
            self.progress_updated.emit(
                int((s_idx / max(1, total_scans)) * 100),
                f"[{s_idx + 1}/{total_scans}] Calibrating geometry: {fname}..."
            )
            warped, is_calibrated = VisionPipeline.calibrate_and_warp(bgr)

            tpl = self.templates_by_id.get(tid)
            if not tpl:
                continue

            # Restore true 1:1 physical aspect ratio for Landscape A4 sheets (2970x2100)
            # VisionPipeline.calibrate_and_warp always returns Portrait (2100x2970), which stretches
            # Landscape digits vertically by 2x and makes them look like '1' if not restored.
            page_info_cur = next((p for p in tpl["pages"] if int(p["page_index"]) == int(p_idx)), None)
            is_land_page = bool(page_info_cur.get("layout_meta", {}).get("landscape", False)) if page_info_cur else False
            if not is_land_page and bgr.shape[1] > bgr.shape[0] * 1.15:
                is_land_page = True
            if is_land_page and warped is not None and warped.shape[0] > warped.shape[1]:
                warped = cv2.resize(warped, (2970, 2100), interpolation=cv2.INTER_CUBIC)

            p_fields = [f for f in tpl["fields"] if f["page_index"] == p_idx]
            total_fields = max(1, len(p_fields))
            page_res: Dict[str, Dict[str, Any]] = {}
            counts = {"GREEN": 0, "YELLOW": 0, "RED": 0, "EMPTY": 0}

            for f_idx, f in enumerate(p_fields):
                if self._cancel_requested:
                    break

                if f_idx % 12 == 0 or f_idx == total_fields - 1:
                    overall_pct = int(((s_idx + (f_idx + 1) / total_fields) / total_scans) * 100)
                    self.progress_updated.emit(
                        overall_pct,
                        f"[{s_idx + 1}/{total_scans}] {fname} — Cell {f['cell_coordinate']} ({f_idx + 1}/{total_fields})"
                    )

                coord = f["cell_coordinate"]
                slice_info = slice_cell_with_border_eraser(
                    warped, f["norm_x"], f["norm_y"], f["norm_w"], f["norm_h"]
                )
                eff_type = infer_smart_data_type(
                    str(f.get("column_name") or ""),
                    str(f.get("expected_type") or "float")
                )
                if slice_info["is_empty"]:
                    val_str, conf = "", 1.0
                else:
                    val_str, conf = self.ocr_engine.recognize_cell(
                        slice_info["inner_binary"], slice_info["crop_bgr"], expected_type=eff_type
                    )

                status, msg = validate_cell_value_v26(
                    val_str, conf, eff_type, f["min_val"], f["max_val"]
                )
                counts[status] = counts.get(status, 0) + 1
                page_res[coord] = {
                    "val": val_str,
                    "conf": conf,
                    "status": status,
                    "msg": msg,
                    "crop_bgr": slice_info["crop_bgr"],
                    "column_name": f["column_name"],
                    "expected_type": eff_type,
                    "min_val": f["min_val"],
                    "max_val": f["max_val"],
                }

            if self._cancel_requested:
                break

            if counts["RED"] > 0:
                scan_status = "ERROR"
            elif counts["YELLOW"] > 0:
                scan_status = "REVIEW"
            else:
                scan_status = "VERIFIED"

            payload = {
                "mode": "full_ocr",
                "template_id": tid,
                "page_index": p_idx,
                "qr_raw": qr_raw,
                "is_calibrated": is_calibrated,
                "warped_bgr": warped,
                "results": page_res,
                "counts": counts,
                "status": scan_status,
            }
            self.scan_completed.emit(scan_id, payload)
            completed_scans += 1

        self.progress_updated.emit(100 if not self._cancel_requested else 0, "Done")
        self.batch_finished.emit(completed_scans, self._cancel_requested)


class IndustrialSplashScreen(QDialog):
    """Frameless Industrial Startup Splash Screen."""
    def __init__(self):
        super().__init__()
        self.setWindowFlags(Qt.SplashScreen | Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint)
        self.setFixedSize(520, 300)
        self.setLayoutDirection(Qt.LeftToRight)
        self.setStyleSheet("""
            QDialog {
                background-color: #111318;
                border: 2px solid #2563EB;
                border-radius: 8px;
            }
            QLabel { color: #E2E8F0; font-family: 'Segoe UI', Arial; }
            QProgressBar {
                background-color: #1E222A;
                border: 1px solid #334155;
                border-radius: 4px;
                height: 10px;
                text-align: center;
                color: transparent;
            }
            QProgressBar::chunk {
                background-color: #2563EB;
                border-radius: 3px;
            }
        """)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(28, 26, 28, 22)
        layout.setSpacing(10)

        lbl_badge = QLabel("INDUSTRIAL QUALITY CONTROL SUITE • OFFLINE EDITION v2.8.1")
        lbl_badge.setStyleSheet("color: #3B82F6; font-size: 10px; font-weight: bold; letter-spacing: 1.2px;")
        layout.addWidget(lbl_badge)

        lbl_title = QLabel("FormOCR Industrial")
        lbl_title.setStyleSheet("color: #FFFFFF; font-size: 26px; font-weight: bold;")
        layout.addWidget(lbl_title)

        lbl_sub = QLabel("Multi-Threaded Handwritten Form Digitization & Batch Excel Engine")
        lbl_sub.setStyleSheet("color: #94A3B8; font-size: 12px;")
        layout.addWidget(lbl_sub)

        layout.addSpacing(12)

        info_frame = QFrame()
        info_frame.setStyleSheet("background-color: #181B22; border: 1px solid #262A34; border-radius: 6px; padding: 8px;")
        info_layout = QVBoxLayout(info_frame)
        info_layout.setContentsMargins(10, 8, 10, 8)
        info_layout.setSpacing(4)

        self.lbl_hw = QLabel("• Hardware Accelerator : Detecting compute providers...")
        self.lbl_hw.setStyleSheet("color: #CBD5E1; font-size: 11px;")
        info_layout.addWidget(self.lbl_hw)

        self.lbl_lic = QLabel("• Cryptographic License : Verifying RSA-2048 signature...")
        self.lbl_lic.setStyleSheet("color: #CBD5E1; font-size: 11px;")
        info_layout.addWidget(self.lbl_lic)

        self.lbl_db = QLabel("• Local SQLite Storage  : Mounting template repository...")
        self.lbl_db.setStyleSheet("color: #CBD5E1; font-size: 11px;")
        info_layout.addWidget(self.lbl_db)

        layout.addWidget(info_frame)
        layout.addStretch()

        self.lbl_step = QLabel("Initializing core subsystems...")
        self.lbl_step.setStyleSheet("color: #94A3B8; font-size: 11px;")
        layout.addWidget(self.lbl_step)

        self.progress = QProgressBar()
        self.progress.setRange(0, 100)
        self.progress.setValue(10)
        layout.addWidget(self.progress)

    def update_step(self, pct: int, step_txt: str, hw_txt: str = "", lic_txt: str = "", db_txt: str = ""):
        self.progress.setValue(pct)
        self.lbl_step.setText(step_txt)
        if hw_txt:
            self.lbl_hw.setText(f"• Hardware Accelerator : {hw_txt}")
        if lic_txt:
            self.lbl_lic.setText(f"• Cryptographic License : {lic_txt}")
        if db_txt:
            self.lbl_db.setText(f"• Local SQLite Storage  : {db_txt}")
        QApplication.processEvents()


class FormOCRMainWindow(QMainWindow):
    def __init__(self, db: DatabaseManager, ocr_engine: HandwrittenOCREngine, lic_info: tuple):
        super().__init__()
        self.setWindowTitle("FormOCR Industrial v2.8.1 — Multi-Threaded Batch Form Digitization Suite")
        self.setLayoutDirection(Qt.LeftToRight)

        screen = QGuiApplication.primaryScreen()
        if screen:
            avail = screen.availableGeometry()
            w = min(1400, int(avail.width() * 0.92))
            h = min(850, int(avail.height() * 0.88))
            self.resize(max(1040, w), max(680, h))
        else:
            self.resize(1280, 780)
        self.setMinimumSize(1000, 640)

        self.db = db
        self.ocr_engine = ocr_engine
        self.lic_ok, self.lic_msg, self.lic_payload = lic_info
        self.settings = QSettings("FormOCR_Industrial", "FormOCR_v23")

        self.current_theme = "dark"
        self.scan_items: List[Dict[str, Any]] = []
        self._next_scan_id = 1
        self.active_scan_id: Optional[int] = None

        self.active_template: Optional[Dict[str, Any]] = None
        self.active_page_idx: int = 1
        self.coord_By_rc: Dict[tuple, str] = {}
        self.updating_grid = False
        self.updating_batch_list = False
        self.worker: Optional[BatchOCRWorker] = None

        self._ensure_default_template_loaded()
        self._build_menus()
        self._build_central_ui()
        self._build_dock_widgets()
        self._apply_theme("dark")
        self._refresh_templates_ui()
        self._sync_Contextual_docks()

    def _get_last_dir(self, key: str, fallback: str) -> str:
        val = self.settings.value(key, "")
        if val and os.path.exists(str(val)):
            return str(val)
        return fallback if os.path.exists(fallback) else ""

    def _set_last_dir(self, key: str, path: str):
        if path:
            folder = path if os.path.isdir(path) else os.path.dirname(path)
            if folder:
                self.settings.setValue(key, folder)

    def _ensure_default_template_loaded(self):
        existing = self.db.list_templates()
        sample_excel = os.path.join("data", "templates", "فرم ثبت ستون های سیانوری.xlsx")
        if not existing and os.path.exists(sample_excel):
            tid = "T01"
            pages, fields = ExcelTemplateEngine.parse_workbook(sample_excel, tid)
            pdf_out = os.path.join("data", "printable_pdfs", "T01_Cyanide_Columns_Report.pdf")
            PrintableFormGenerator.generate_pdf(pdf_out, tid, "فرم ثبت ستون های سیانوری", 1, pages)
            self.db.save_template(
                tid, "فرم ثبت ستون های سیانوری", "فرم ثبت ستون های سیانوری.xlsx",
                sample_excel, pdf_out, pages, fields, 1
            )

    def _build_menus(self):
        menubar = self.menuBar()

        # 1. File Menu
        file_menu = menubar.addMenu("&File")
        act_add_imgs = QAction("1. Load Scanned Form Photos (Instant)...", self)
        act_add_imgs.setShortcut("Ctrl+O")
        act_add_imgs.triggered.connect(self.action_ingest_images)
        file_menu.addAction(act_add_imgs)

        act_detect_qr = QAction("2. Auto-Detect Template & Sheet (QR)...", self)
        act_detect_qr.setShortcut("Ctrl+R")
        act_detect_qr.triggered.connect(self.action_auto_detect_qr)
        file_menu.addAction(act_detect_qr)

        act_proc = QAction("3. Process Checked / Current Scans (OCR)...", self)
        act_proc.setShortcut("Ctrl+P")
        act_proc.triggered.connect(self.action_process_scans)
        file_menu.addAction(act_proc)

        act_export = QAction("4. Export Verified Excel (.xlsx)...", self)
        act_export.setShortcut("Ctrl+S")
        act_export.triggered.connect(self.action_export_verified_excel)
        file_menu.addAction(act_export)

        file_menu.addSeparator()
        act_import_tpl = QAction("Import Master Excel Template (.xlsx)...", self)
        act_import_tpl.triggered.connect(self.action_admin_upload_excel)
        file_menu.addAction(act_import_tpl)

        file_menu.addSeparator()
        act_exit = QAction("E&xit", self)
        act_exit.setShortcut("Ctrl+Q")
        act_exit.triggered.connect(self.close)
        file_menu.addAction(act_exit)

        # 2. View Menu
        view_menu = menubar.addMenu("&View")
        act_theme = QAction("Switch Theme (Dark / Light)", self)
        act_theme.setShortcut("Ctrl+T")
        act_theme.triggered.connect(self.toggle_theme)
        view_menu.addAction(act_theme)
        view_menu.addSeparator()

        act_layout_split = QAction("Layout: Default Split View", self)
        act_layout_split.triggered.connect(lambda: self.apply_workspace_preset("split"))
        view_menu.addAction(act_layout_split)

        act_layout_img = QAction("Layout: Image Preview Focus", self)
        act_layout_img.triggered.connect(lambda: self.apply_workspace_preset("image"))
        view_menu.addAction(act_layout_img)

        act_layout_review = QAction("Layout: Data Grid Focus (Maximize Table)", self)
        act_layout_review.triggered.connect(lambda: self.apply_workspace_preset("review"))
        view_menu.addAction(act_layout_review)

        # 3. Tools Menu
        tools_menu = menubar.addMenu("&Tools")
        act_demo = QAction("Generate && Load Synthetic Demo Scan", self)
        act_demo.setShortcut("Ctrl+D")
        act_demo.triggered.connect(self.action_generate_and_load_demo_scan)
        tools_menu.addAction(act_demo)

        act_print_setup = QAction("Print && Per-Sheet Orientation Setup...", self)
        act_print_setup.setShortcut("Ctrl+Shift+P")
        act_print_setup.triggered.connect(self.action_admin_print_setup)
        tools_menu.addAction(act_print_setup)

        act_open_pdf = QAction("Open Active Printable Form PDF", self)
        act_open_pdf.triggered.connect(self.action_admin_open_pdf)
        tools_menu.addAction(act_open_pdf)

        # 4. Help Menu
        help_menu = menubar.addMenu("&Help")
        act_lic = QAction("Hardware && License Status...", self)
        act_lic.triggered.connect(self.show_license_dialog)
        help_menu.addAction(act_lic)

        self.status_bar = QStatusBar()
        self.setStatusBar(self.status_bar)

        # Embedded Progress Bar & Cancel Button inside Status Bar
        self.progress_bar = QProgressBar()
        self.progress_bar.setMaximumWidth(280)
        self.progress_bar.setRange(0, 100)
        self.progress_bar.setValue(0)
        self.progress_bar.setVisible(False)
        self.status_bar.addPermanentWidget(self.progress_bar)

        self.btn_cancel_proc = QPushButton("Cancel")
        self.btn_cancel_proc.setObjectName("dangerBtn")
        self.btn_cancel_proc.setVisible(False)
        self.btn_cancel_proc.clicked.connect(self.action_cancel_processing)
        self.status_bar.addPermanentWidget(self.btn_cancel_proc)

        self._update_status_bar("Ready — Load scans to begin (no auto-processing lag)")

    def _update_status_bar(self, msg: str):
        lic_badge = "Licensed" if self.lic_ok else "Trial"
        self.status_bar.showMessage(
            f" {msg}   |   Engine: {self.ocr_engine.provider_label}   |   ID: {LicenseManager.get_machine_id()} ({lic_badge})"
        )

    def _build_central_ui(self):
        self.tabs = QTabWidget()
        self.setCentralWidget(self.tabs)

        # =====================================================================
        # TAB 1: OPERATOR WORKSPACE (Step-by-Step Non-Blocking Workflow)
        # =====================================================================
        self.tab_operator = QWidget()
        op_layout = QVBoxLayout(self.tab_operator)
        op_layout.setContentsMargins(8, 8, 8, 8)
        op_layout.setSpacing(6)

        top_bar = QHBoxLayout()
        top_bar.setSpacing(6)

        self.btn_load_scans = QPushButton("1. Load Scans")
        self.btn_load_scans.setToolTip("Load photos instantly without running OCR [Ctrl+O]")
        self.btn_load_scans.clicked.connect(self.action_ingest_images)
        top_bar.addWidget(self.btn_load_scans)

        self.btn_detect_qr = QPushButton("2. Auto-Detect")
        self.btn_detect_qr.setObjectName("secondaryBtn")
        self.btn_detect_qr.setToolTip("Detect Template & Sheet from QR code on checked scans [Ctrl+R]")
        self.btn_detect_qr.clicked.connect(self.action_auto_detect_qr)
        top_bar.addWidget(self.btn_detect_qr)

        self.btn_process_scans = QPushButton("3. Process Scans")
        self.btn_process_scans.setToolTip("Run 4-corner calibration & handwriting OCR on checked scans in background [Ctrl+P]")
        self.btn_process_scans.clicked.connect(self.action_process_scans)
        top_bar.addWidget(self.btn_process_scans)

        top_bar.addSpacing(4)
        top_bar.addWidget(QLabel("Template:"))
        self.cmb_op_template = QComboBox()
        self.cmb_op_template.setMinimumWidth(155)
        self.cmb_op_template.currentIndexChanged.connect(self.on_operator_template_changed)
        top_bar.addWidget(self.cmb_op_template)

        top_bar.addWidget(QLabel("Sheet:"))
        self.cmb_op_page = QComboBox()
        self.cmb_op_page.setMinimumWidth(140)
        self.cmb_op_page.currentIndexChanged.connect(self.on_operator_page_changed)
        top_bar.addWidget(self.cmb_op_page)

        top_bar.addStretch()

        self.btn_toggle_docks = QPushButton("Panels")
        self.btn_toggle_docks.setObjectName("secondaryBtn")
        self.btn_toggle_docks.setToolTip("Show or hide Scan Queue & Cell Handwriting Inspector panels")
        self.btn_toggle_docks.clicked.connect(self.action_toggle_operator_docks)
        top_bar.addWidget(self.btn_toggle_docks)

        self.btn_export_excel = QPushButton("4. Export Excel")
        self.btn_export_excel.setObjectName("successBtn")
        self.btn_export_excel.setToolTip("Export checked scans (Merged into 1 Excel or Batch Separate Files) [Ctrl+S]")
        self.btn_export_excel.clicked.connect(self.action_export_verified_excel)
        top_bar.addWidget(self.btn_export_excel)

        op_layout.addLayout(top_bar)

        self.review_grid = QTableWidget()
        self.review_grid.setAlternatingRowColors(False)
        self.review_grid.cellClicked.connect(self.on_review_cell_clicked)
        self.review_grid.itemChanged.connect(self.on_review_cell_edited)
        op_layout.addWidget(self.review_grid)

        self.tabs.addTab(self.tab_operator, "Operator Workspace")

        # =====================================================================
        # TAB 2: TEMPLATE STUDIO (Column-Level Rules + Single-Cell Overrides)
        # =====================================================================
        self.tab_admin = QWidget()
        adm_layout = QVBoxLayout(self.tab_admin)
        adm_layout.setContentsMargins(8, 8, 8, 8)
        adm_layout.setSpacing(6)

        adm_top = QHBoxLayout()
        adm_top.setSpacing(6)

        btn_new_tpl = QPushButton("+ Add Template")
        btn_new_tpl.setToolTip("Import a new Master Excel (.xlsx) template and configure per-sheet orientations")
        btn_new_tpl.clicked.connect(self.action_admin_upload_excel)
        adm_top.addWidget(btn_new_tpl)

        btn_edit_tpl = QPushButton("Edit Template...")
        btn_edit_tpl.setObjectName("secondaryBtn")
        btn_edit_tpl.setToolTip("Rename selected template, replace Master Excel file, or change sheet orientations")
        btn_edit_tpl.clicked.connect(self.action_admin_edit_template)
        adm_top.addWidget(btn_edit_tpl)

        btn_del_tpl = QPushButton("Delete")
        btn_del_tpl.setObjectName("dangerBtn")
        btn_del_tpl.setToolTip("Delete selected template from database")
        btn_del_tpl.clicked.connect(self.action_admin_delete_template)
        adm_top.addWidget(btn_del_tpl)

        btn_print_setup = QPushButton("Print / Sheet Setup...")
        btn_print_setup.setToolTip("Configure Portrait/Landscape per sheet, print individual sheets, or generate per-sheet PDFs [Ctrl+Shift+P]")
        btn_print_setup.clicked.connect(self.action_admin_print_setup)
        adm_top.addWidget(btn_print_setup)

        btn_open_pdf = QPushButton("Open PDF")
        btn_open_pdf.setObjectName("secondaryBtn")
        btn_open_pdf.setToolTip("Open the printable PDF for the active template")
        btn_open_pdf.clicked.connect(self.action_admin_open_pdf)
        adm_top.addWidget(btn_open_pdf)

        btn_cal_grid = QPushButton("Calibrate Grid...")
        btn_cal_grid.setObjectName("secondaryBtn")
        btn_cal_grid.setToolTip("Load a sample photo of the printed form and visually drag/lock column & row grid lines once for this template")
        btn_cal_grid.clicked.connect(self.action_admin_calibrate_grid)
        adm_top.addWidget(btn_cal_grid)

        btn_apply_cols = QPushButton("Apply Col Rules")
        btn_apply_cols.setObjectName("secondaryBtn")
        btn_apply_cols.setToolTip("Propagate Type/Min/Max from the top Column Rules table down to all cells in that column")
        btn_apply_cols.clicked.connect(self.action_admin_apply_column_rules_to_cells)
        adm_top.addWidget(btn_apply_cols)

        btn_save_rules = QPushButton("Save All Rules")
        btn_save_rules.setObjectName("successBtn")
        btn_save_rules.setToolTip("Save both Column Rules and Cell Overrides to database")
        btn_save_rules.clicked.connect(self.action_admin_save_validation_rules)
        adm_top.addWidget(btn_save_rules)

        adm_top.addStretch()
        adm_layout.addLayout(adm_top)

        adm_split = QSplitter(Qt.Horizontal)

        left_tpl_box = QWidget()
        left_tpl_layout = QVBoxLayout(left_tpl_box)
        left_tpl_layout.setContentsMargins(0, 0, 0, 0)
        left_tpl_layout.setSpacing(4)
        lbl_tpl_list = QLabel("Registered Templates (Active marked with ▶):")
        lbl_tpl_list.setStyleSheet("font-weight: bold; color: #38BDF8;")
        left_tpl_layout.addWidget(lbl_tpl_list)

        self.list_admin_templates = QListWidget()
        self.list_admin_templates.currentRowChanged.connect(self.on_admin_template_selected)
        left_tpl_layout.addWidget(self.list_admin_templates, 1)
        adm_split.addWidget(left_tpl_box)

        # Right side vertical splitter: Top = Column Rules, Bottom = Cell Overrides
        right_rules_split = QSplitter(Qt.Vertical)

        col_box = QWidget()
        col_layout = QVBoxLayout(col_box)
        col_layout.setContentsMargins(0, 0, 0, 0)
        col_layout.setSpacing(4)
        lbl_col_hdr = QLabel("1. Column-Level Validation Rules (Applies to all rows in the column):")
        lbl_col_hdr.setStyleSheet("font-weight: bold; color: #60A5FA;")
        col_layout.addWidget(lbl_col_hdr)

        self.table_admin_columns = QTableWidget()
        self.table_admin_columns.setColumnCount(6)
        self.table_admin_columns.setHorizontalHeaderLabels([
            "Page", "Col Letter", "Column Header", "Data Type", "Min Value", "Max Value"
        ])
        self.table_admin_columns.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        self.table_admin_columns.setEditTriggers(QAbstractItemView.AllEditTriggers)
        self._dt_delegate_cols = DataTypeComboDelegate(self.table_admin_columns)
        self.table_admin_columns.setItemDelegateForColumn(3, self._dt_delegate_cols)
        col_layout.addWidget(self.table_admin_columns)
        right_rules_split.addWidget(col_box)

        cell_box = QWidget()
        cell_layout = QVBoxLayout(cell_box)
        cell_layout.setContentsMargins(0, 0, 0, 0)
        cell_layout.setSpacing(4)
        lbl_cell_hdr = QLabel("2. Single-Cell Overrides (Customize individual cells if needed):")
        lbl_cell_hdr.setStyleSheet("font-weight: bold; color: #94A3B8;")
        cell_layout.addWidget(lbl_cell_hdr)

        self.table_admin_fields = QTableWidget()
        self.table_admin_fields.setColumnCount(7)
        self.table_admin_fields.setHorizontalHeaderLabels([
            "Page", "Cell", "Header Label", "Data Type", "Min", "Max", "Geometry (X, Y, W, H)"
        ])
        self.table_admin_fields.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        self.table_admin_fields.setEditTriggers(QAbstractItemView.AllEditTriggers)
        self._dt_delegate_cells = DataTypeComboDelegate(self.table_admin_fields)
        self.table_admin_fields.setItemDelegateForColumn(3, self._dt_delegate_cells)
        cell_layout.addWidget(self.table_admin_fields)
        right_rules_split.addWidget(cell_box)

        right_rules_split.setSizes([240, 440])
        adm_split.addWidget(right_rules_split)
        adm_split.setSizes([250, 920])
        adm_layout.addWidget(adm_split)

        self.tabs.addTab(self.tab_admin, "Template Studio")

        # =====================================================================
        # TAB 3: EXPORT LOGS
        # =====================================================================
        self.tab_history = QWidget()
        hist_layout = QVBoxLayout(self.tab_history)
        hist_layout.setContentsMargins(8, 8, 8, 8)
        self.table_history = QTableWidget()
        self.table_history.setColumnCount(6)
        self.table_history.setHorizontalHeaderLabels([
            "ID", "Template", "Exported Excel Path", "Filled Cells", "Verified (Green)", "Timestamp"
        ])
        self.table_history.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        hist_layout.addWidget(self.table_history)
        self.tabs.addTab(self.tab_history, "Export Logs")
        self.tabs.currentChanged.connect(self.on_main_tab_changed)

    def _build_dock_widgets(self):
        self.dock_preview = QDockWidget("Batch Scan Queue && Sheet Preview", self)
        self.dock_preview.setAllowedAreas(Qt.LeftDockWidgetArea | Qt.RightDockWidgetArea)
        prev_container = QWidget()
        prev_layout = QVBoxLayout(prev_container)
        prev_layout.setContentsMargins(6, 6, 6, 6)
        prev_layout.setSpacing(5)

        # Filter & Check Controls Row
        filter_row = QHBoxLayout()
        filter_row.setSpacing(4)
        filter_row.addWidget(QLabel("Filter:"))
        self.cmb_batch_filter = QComboBox()
        self.cmb_batch_filter.addItems([
            "All Scans",
            "Unprocessed",
            "Has Errors / Review",
            "Verified Only"
        ])
        self.cmb_batch_filter.currentIndexChanged.connect(self._rebuild_batch_list_ui)
        filter_row.addWidget(self.cmb_batch_filter, 1)
        prev_layout.addLayout(filter_row)

        batch_btn_row = QHBoxLayout()
        batch_btn_row.setSpacing(4)
        btn_chk_all = QPushButton("Check All")
        btn_chk_all.setObjectName("secondaryBtn")
        btn_chk_all.clicked.connect(lambda: self._set_all_visible_checks(True))
        batch_btn_row.addWidget(btn_chk_all)

        btn_unchk_all = QPushButton("Uncheck")
        btn_unchk_all.setObjectName("secondaryBtn")
        btn_unchk_all.clicked.connect(lambda: self._set_all_visible_checks(False))
        batch_btn_row.addWidget(btn_unchk_all)

        btn_del_scan = QPushButton("Delete")
        btn_del_scan.setObjectName("dangerBtn")
        btn_del_scan.setToolTip("Remove selected or checked scans from queue")
        btn_del_scan.clicked.connect(self.action_delete_scans)
        batch_btn_row.addWidget(btn_del_scan)
        prev_layout.addLayout(batch_btn_row)

        # Vertical Splitter so user can freely resize Scan List height vs. Image Preview height
        dock_splitter = QSplitter(Qt.Vertical)

        queue_box = QWidget()
        queue_layout = QVBoxLayout(queue_box)
        queue_layout.setContentsMargins(0, 0, 0, 0)
        queue_layout.setSpacing(4)

        self.list_batch = QListWidget()
        self.list_batch.setMinimumHeight(90)
        self.list_batch.currentRowChanged.connect(self.on_batch_image_selected)
        self.list_batch.itemChanged.connect(self.on_batch_item_check_changed)
        queue_layout.addWidget(self.list_batch, 1)
        dock_splitter.addWidget(queue_box)

        preview_box = QWidget()
        preview_layout = QVBoxLayout(preview_box)
        preview_layout.setContentsMargins(0, 2, 0, 0)
        preview_layout.setSpacing(4)

        # Instant Rotation Bar (Zero OCR Re-Trigger)
        rot_row = QHBoxLayout()
        rot_row.setSpacing(6)
        btn_rot_left = QPushButton("↺ Rotate Left")
        btn_rot_left.setObjectName("secondaryBtn")
        btn_rot_left.setToolTip("Rotate image 90° counter-clockwise instantly (without running OCR)")
        btn_rot_left.clicked.connect(lambda: self.action_rotate_current_scan(-90))
        rot_row.addWidget(btn_rot_left)

        btn_rot_right = QPushButton("↻ Rotate Right")
        btn_rot_right.setObjectName("secondaryBtn")
        btn_rot_right.setToolTip("Rotate image 90° clockwise instantly (without running OCR)")
        btn_rot_right.clicked.connect(lambda: self.action_rotate_current_scan(90))
        rot_row.addWidget(btn_rot_right)
        preview_layout.addLayout(rot_row)

        self.lbl_qr_status = QLabel("Status: Unprocessed  |  QR: —")
        self.lbl_qr_status.setStyleSheet("color: #94A3B8; font-size: 11px;")
        self.lbl_qr_status.setWordWrap(True)
        preview_layout.addWidget(self.lbl_qr_status)

        self.lbl_sheet_preview = QLabel("No scan loaded\n(Click '1. Load Scans' to add photos)")
        self.lbl_sheet_preview.setAlignment(Qt.AlignCenter)
        self.lbl_sheet_preview.setMinimumSize(220, 140)
        self.lbl_sheet_preview.setStyleSheet("border: 1px dashed #334155; border-radius: 4px; color: #64748B;")
        preview_layout.addWidget(self.lbl_sheet_preview, 1)

        dock_splitter.addWidget(preview_box)
        dock_splitter.setSizes([240, 320])
        prev_layout.addWidget(dock_splitter, 1)

        self.dock_preview.setWidget(prev_container)
        self.addDockWidget(Qt.LeftDockWidgetArea, self.dock_preview)

        # Bottom Dock: Cell Handwriting Inspector + 4 Colored KPI Status Badges
        self.dock_crop = QDockWidget("Cell Handwriting Inspector && Sheet Summary", self)
        self.dock_crop.setAllowedAreas(Qt.BottomDockWidgetArea | Qt.LeftDockWidgetArea | Qt.RightDockWidgetArea)
        crop_container = QWidget()
        crop_layout = QHBoxLayout(crop_container)
        crop_layout.setContentsMargins(8, 4, 8, 4)
        crop_layout.setSpacing(14)

        self.lbl_crop_img = QLabel("Click any processed cell to zoom handwriting")
        self.lbl_crop_img.setAlignment(Qt.AlignCenter)
        self.lbl_crop_img.setFixedSize(260, 74)
        self.lbl_crop_img.setStyleSheet("border: 1px solid #3B82F6; border-radius: 4px; background-color: #0F172A; color: #64748B;")
        crop_layout.addWidget(self.lbl_crop_img)

        self.lbl_crop_details = QLabel("Cell: —   |   Value: —   |   Confidence: —   |   Status: —")
        self.lbl_crop_details.setStyleSheet("font-size: 12px; font-weight: 500;")
        self.lbl_crop_details.setWordWrap(True)
        crop_layout.addWidget(self.lbl_crop_details, 1)

        # Right side of Cell Handwriting Inspector: 4 Colored KPI Badges
        kpi_box = QFrame()
        kpi_box.setStyleSheet("background: transparent; border: none;")
        kpi_layout = QHBoxLayout(kpi_box)
        kpi_layout.setContentsMargins(4, 0, 4, 0)
        kpi_layout.setSpacing(6)

        self.lbl_kpi_green = QLabel("Verified: 0")
        self.lbl_kpi_green.setAlignment(Qt.AlignCenter)
        self.lbl_kpi_green.setStyleSheet("background:#065F46; color:#ECFDF5; padding:5px 10px; border-radius:4px; font-weight:bold;")
        kpi_layout.addWidget(self.lbl_kpi_green)

        self.lbl_kpi_yellow = QLabel("Review: 0")
        self.lbl_kpi_yellow.setAlignment(Qt.AlignCenter)
        self.lbl_kpi_yellow.setStyleSheet("background:#78350F; color:#FEF3C7; padding:5px 10px; border-radius:4px; font-weight:bold;")
        kpi_layout.addWidget(self.lbl_kpi_yellow)

        self.lbl_kpi_red = QLabel("Errors: 0")
        self.lbl_kpi_red.setAlignment(Qt.AlignCenter)
        self.lbl_kpi_red.setStyleSheet("background:#7F1D1D; color:#FEE2E2; padding:5px 10px; border-radius:4px; font-weight:bold;")
        kpi_layout.addWidget(self.lbl_kpi_red)

        self.lbl_kpi_blank = QLabel("Blank: 0")
        self.lbl_kpi_blank.setAlignment(Qt.AlignCenter)
        self.lbl_kpi_blank.setStyleSheet("background:#262B36; color:#CBD5E1; padding:5px 10px; border-radius:4px; font-weight:bold;")
        kpi_layout.addWidget(self.lbl_kpi_blank)

        crop_layout.addWidget(kpi_box)

        self.dock_crop.setWidget(crop_container)
        self.addDockWidget(Qt.BottomDockWidgetArea, self.dock_crop)

    def _apply_theme(self, theme_name: str):
        self.current_theme = theme_name
        self.setStyleSheet(DARK_STYLESHEET if theme_name == "dark" else LIGHT_STYLESHEET)

    def toggle_theme(self):
        new_t = "light" if self.current_theme == "dark" else "dark"
        self._apply_theme(new_t)
        self._rebuild_operator_review_grid()

    def apply_workspace_preset(self, mode: str):
        self.tabs.setCurrentIndex(0)
        if mode == "review":
            self.dock_preview.hide()
            self.dock_crop.show()
        elif mode == "image":
            self.dock_preview.show()
            self.dock_crop.hide()
        else:
            self.dock_preview.show()
            self.dock_crop.show()

    def on_main_tab_changed(self, tab_idx: int):
        """Automatically hides scan docks in Template Studio / Export Logs to maximize workspace."""
        self._sync_Contextual_docks()

    def _sync_Contextual_docks(self):
        """
        Shows Batch Scan Queue & Cell Inspector docks ONLY in Operator Workspace (Tab 0)
        and ONLY when scans are loaded in the queue. Hides them automatically in Template Studio & Export Logs.
        """
        if self.tabs.currentIndex() != 0:
            self.dock_preview.hide()
            self.dock_crop.hide()
            return

        if len(self.scan_items) == 0:
            self.dock_preview.hide()
            self.dock_crop.hide()
        else:
            self.dock_preview.show()
            # Show bottom inspector dock if any scan has been processed or is active
            has_processed = any(bool(s.get("results")) for s in self.scan_items)
            if has_processed or self.active_scan_id is not None:
                self.dock_crop.show()

    def action_toggle_operator_docks(self):
        if self.dock_preview.isVisible() or self.dock_crop.isVisible():
            self.dock_preview.hide()
            self.dock_crop.hide()
        else:
            self.dock_preview.show()
            self.dock_crop.show()

    def _get_scan_by_id(self, scan_id: Optional[int]) -> Optional[Dict[str, Any]]:
        if scan_id is None:
            return None
        for item in self.scan_items:
            if item["id"] == scan_id:
                return item
        return None

    def _refresh_templates_ui(self):
        templates = self.db.list_templates()
        self.cmb_op_template.blockSignals(True)
        self.cmb_op_template.clear()
        self.list_admin_templates.clear()

        for t in templates:
            label = f"{t['id']} — {t['name']} ({t['total_pages']}p)"
            self.cmb_op_template.addItem(label, t["id"])
            item = QListWidgetItem(label)
            item.setData(Qt.UserRole, t["id"])
            self.list_admin_templates.addItem(item)

        self.cmb_op_template.blockSignals(False)
        if templates:
            self.cmb_op_template.setCurrentIndex(0)
            self.list_admin_templates.setCurrentRow(0)
            self.on_operator_template_changed(0)
        self._refresh_history_table()

    def on_operator_template_changed(self, idx: int):
        tid = self.cmb_op_template.currentData()
        if not tid:
            return
        self.active_template = self.db.get_template(tid)
        self.cmb_op_page.blockSignals(True)
        self.cmb_op_page.clear()
        if self.active_template:
            for p in self.active_template["pages"]:
                self.cmb_op_page.addItem(f"P{p['page_index']}: {p['sheet_name']}", p["page_index"])
        self.cmb_op_page.blockSignals(False)
        self.active_page_idx = 1

        # Also update the active scan's assigned template if one is selected
        cur_scan = self._get_scan_by_id(self.active_scan_id)
        if cur_scan:
            cur_scan["template_id"] = tid
            cur_scan["page_index"] = 1
            self._update_single_batch_list_label(cur_scan["id"])

        self._rebuild_operator_review_grid()

    def on_operator_page_changed(self, idx: int):
        p_idx = self.cmb_op_page.currentData()
        if p_idx:
            self.active_page_idx = int(p_idx)
            cur_scan = self._get_scan_by_id(self.active_scan_id)
            if cur_scan:
                cur_scan["page_index"] = self.active_page_idx
                self._update_single_batch_list_label(cur_scan["id"])
            self._rebuild_operator_review_grid()

    # =========================================================================
    # STEP 1: INSTANT IMAGE LOADING, ROTATION, FILTERING & DELETION
    # =========================================================================
    def action_ingest_images(self):
        start_dir = self._get_last_dir("last_scan_dir", "data/sample_scans")
        files, _ = QFileDialog.getOpenFileNames(
            self, "Select Scanned Handwritten Form Photos", start_dir, "Images (*.png *.jpg *.jpeg *.bmp)"
        )
        if files:
            self._set_last_dir("last_scan_dir", files[0])
            self._add_image_files_without_processing(files)

    def _add_image_files_without_processing(self, filepaths: List[str]):
        default_tid = self.active_template["id"] if self.active_template else "T01"
        default_pidx = self.active_page_idx or 1

        for fp in filepaths:
            scan_item = {
                "id": self._next_scan_id,
                "filepath": fp,
                "filename": os.path.basename(fp),
                "rotation": 0,
                "checked": True,
                "status": "UNPROCESSED",
                "template_id": default_tid,
                "page_index": default_pidx,
                "qr_raw": "Not Checked",
                "is_calibrated": False,
                "warped_bgr": None,
                "results": {},
                "counts": {"GREEN": 0, "YELLOW": 0, "RED": 0, "EMPTY": 0},
            }
            self._next_scan_id += 1
            self.scan_items.append(scan_item)

        self._rebuild_batch_list_ui()
        if self.list_batch.count() > 0 and self.active_scan_id is None:
            self.list_batch.setCurrentRow(0)
        self._sync_Contextual_docks()
        self._update_status_bar(f"Loaded {len(filepaths)} scan(s) instantly. Click '2. Auto-Detect' or '3. Process Scans'.")

    def _format_scan_item_label(self, item: Dict[str, Any]) -> str:
        st = item["status"]
        tid = item["template_id"]
        pidx = item["page_index"]
        rot_txt = f" [{item['rotation']}°]" if item.get("rotation", 0) != 0 else ""
        is_act = (item.get("id") == self.active_scan_id)
        prefix = "▶ " if is_act else "   "

        if st == "UNPROCESSED":
            badge = f"[Unprocessed | {tid}-P{pidx}]"
        elif st == "DETECTED":
            badge = f"[QR: {tid}-P{pidx}]"
        elif st == "ERROR":
            c = item["counts"]
            badge = f"[ERR:{c['RED']} REV:{c['YELLOW']} | {tid}-P{pidx}]"
        elif st == "REVIEW":
            c = item["counts"]
            badge = f"[REV:{c['YELLOW']} | {tid}-P{pidx}]"
        else:
            c = item["counts"]
            badge = f"[OK:{c['GREEN']} | {tid}-P{pidx}]"

        return f"{prefix}{badge}{rot_txt} {item['filename']}"

    def _refresh_all_batch_list_labels(self):
        self.updating_batch_list = True
        for r in range(self.list_batch.count()):
            lw = self.list_batch.item(r)
            sid = lw.data(Qt.UserRole)
            scan = self._get_scan_by_id(sid)
            if scan:
                lw.setText(self._format_scan_item_label(scan))
                fnt = lw.font()
                fnt.setBold(sid == self.active_scan_id)
                lw.setFont(fnt)
        self.updating_batch_list = False

    def _passes_filter(self, item: Dict[str, Any], filter_idx: int) -> bool:
        st = item["status"]
        if filter_idx == 1:  # Unprocessed
            return st in ("UNPROCESSED", "DETECTED")
        elif filter_idx == 2:  # Has Errors / Review
            return st in ("ERROR", "REVIEW")
        elif filter_idx == 3:  # Verified Only
            return st == "VERIFIED"
        return True

    def _rebuild_batch_list_ui(self):
        self.updating_batch_list = True
        filter_idx = self.cmb_batch_filter.currentIndex()
        prev_selected_id = self.active_scan_id

        self.list_batch.clear()
        row_to_select = -1

        for item in self.scan_items:
            if not self._passes_filter(item, filter_idx):
                continue
            lw = QListWidgetItem(self._format_scan_item_label(item))
            lw.setFlags(Qt.ItemIsEnabled | Qt.ItemIsSelectable | Qt.ItemIsUserCheckable)
            lw.setCheckState(Qt.Checked if item["checked"] else Qt.Unchecked)
            lw.setData(Qt.UserRole, item["id"])

            if item["status"] == "ERROR":
                lw.setForeground(QBrush(QColor("#FCA5A5" if self.current_theme == "dark" else "#B91C1C")))
            elif item["status"] == "REVIEW":
                lw.setForeground(QBrush(QColor("#FDE68A" if self.current_theme == "dark" else "#92400E")))
            elif item["status"] == "VERIFIED":
                lw.setForeground(QBrush(QColor("#6EE7B7" if self.current_theme == "dark" else "#065F46")))

            self.list_batch.addItem(lw)
            if item["id"] == prev_selected_id:
                row_to_select = self.list_batch.count() - 1

        self.updating_batch_list = False
        if row_to_select >= 0:
            self.list_batch.setCurrentRow(row_to_select)
        elif self.list_batch.count() > 0:
            self.list_batch.setCurrentRow(0)
        else:
            self.active_scan_id = None
            self.lbl_sheet_preview.clear()
            self.lbl_sheet_preview.setText("No scan matching filter")
            self._rebuild_operator_review_grid()

    def _update_single_batch_list_label(self, scan_id: int):
        scan = self._get_scan_by_id(scan_id)
        if not scan:
            return
        self.updating_batch_list = True
        for r in range(self.list_batch.count()):
            lw = self.list_batch.item(r)
            if lw.data(Qt.UserRole) == scan_id:
                lw.setText(self._format_scan_item_label(scan))
                break
        self.updating_batch_list = False

    def on_batch_item_check_changed(self, item: QListWidgetItem):
        if self.updating_batch_list:
            return
        scan_id = item.data(Qt.UserRole)
        scan = self._get_scan_by_id(scan_id)
        if scan:
            scan["checked"] = (item.checkState() == Qt.Checked)

    def _set_all_visible_checks(self, checked: bool):
        self.updating_batch_list = True
        for r in range(self.list_batch.count()):
            lw = self.list_batch.item(r)
            lw.setCheckState(Qt.Checked if checked else Qt.Unchecked)
            scan = self._get_scan_by_id(lw.data(Qt.UserRole))
            if scan:
                scan["checked"] = checked
        self.updating_batch_list = False

    def action_delete_scans(self):
        if not self.scan_items:
            return
        checked_ids = [s["id"] for s in self.scan_items if s["checked"]]
        if checked_ids:
            ans = QMessageBox.question(
                self,
                "Delete Scans",
                f"Remove {len(checked_ids)} checked scan(s) from the queue?\n( Choose 'No' to delete only the currently highlighted scan )",
                QMessageBox.Yes | QMessageBox.No | QMessageBox.Cancel
            )
            if ans == QMessageBox.Cancel:
                return
            elif ans == QMessageBox.Yes:
                self.scan_items = [s for s in self.scan_items if s["id"] not in checked_ids]
            else:
                if self.active_scan_id is not None:
                    self.scan_items = [s for s in self.scan_items if s["id"] != self.active_scan_id]
        else:
            if self.active_scan_id is not None:
                self.scan_items = [s for s in self.scan_items if s["id"] != self.active_scan_id]

        self.active_scan_id = None
        self._rebuild_batch_list_ui()
        self._sync_Contextual_docks()
        self._update_status_bar("Removed selected scan(s) from queue.")

    def action_rotate_current_scan(self, delta_deg: int):
        scan = self._get_scan_by_id(self.active_scan_id)
        if not scan:
            return
        scan["rotation"] = (scan.get("rotation", 0) + delta_deg) % 360
        # Rotate cached warped preview or raw preview immediately without running OCR
        if scan["warped_bgr"] is not None:
            scan["warped_bgr"] = rotate_bgr_image(scan["warped_bgr"], delta_deg)
        self._display_scan_preview_and_cached_grid(scan)
        self._update_single_batch_list_label(scan["id"])
        self._update_status_bar(
            f"Rotated {scan['filename']} to {scan['rotation']}° (Instant preview — click '3. Process Scans' if you need to re-read numbers)"
        )

    def on_batch_image_selected(self, row_idx: int):
        if self.updating_batch_list or row_idx < 0 or row_idx >= self.list_batch.count():
            return
        lw = self.list_batch.item(row_idx)
        scan_id = lw.data(Qt.UserRole)
        scan = self._get_scan_by_id(scan_id)
        if not scan:
            return
        self.active_scan_id = scan_id
        self._refresh_all_batch_list_labels()
        self._display_scan_preview_and_cached_grid(scan)

    def _display_scan_preview_and_cached_grid(self, scan: Dict[str, Any]):
        """Displays image preview and cached OCR table in < 5ms without running OCR."""
        tid = scan["template_id"]
        p_idx = scan["page_index"]

        if not self.active_template or self.active_template["id"] != tid:
            tpl = self.db.get_template(tid)
            if tpl:
                self.active_template = tpl
                for i in range(self.cmb_op_template.count()):
                    if self.cmb_op_template.itemData(i) == tid:
                        self.cmb_op_template.blockSignals(True)
                        self.cmb_op_template.setCurrentIndex(i)
                        self.cmb_op_template.blockSignals(False)
                        break
                self.cmb_op_page.blockSignals(True)
                self.cmb_op_page.clear()
                for p in tpl["pages"]:
                    self.cmb_op_page.addItem(f"P{p['page_index']}: {p['sheet_name']}", p["page_index"])
                self.cmb_op_page.blockSignals(False)

        self.active_page_idx = p_idx
        self.cmb_op_page.blockSignals(True)
        self.cmb_op_page.setCurrentIndex(max(0, p_idx - 1))
        self.cmb_op_page.blockSignals(False)

        # Show cached warped image if processed, otherwise fast raw image
        if scan["warped_bgr"] is not None:
            self.lbl_sheet_preview.setPixmap(cv2_to_qpixmap(scan["warped_bgr"], 255, 350))
        else:
            bgr = load_image_unicode(scan["filepath"])
            if bgr is not None:
                if scan.get("rotation", 0) != 0:
                    bgr = rotate_bgr_image(bgr, scan["rotation"])
                self.lbl_sheet_preview.setPixmap(cv2_to_qpixmap(bgr, 255, 350))

        cal_str = "Homography OK" if scan["is_calibrated"] else ("Unprocessed" if scan["status"] == "UNPROCESSED" else "Raw/Manual")
        self.lbl_qr_status.setText(f"Status: {scan['status']}  |  QR: {scan['qr_raw']}  |  {cal_str}")
        self._rebuild_operator_review_grid()

    # =========================================================================
    # STEP 2 & 3: BACKGROUND MULTI-THREADED QR AUTO-DETECT & OCR PROCESSING
    # =========================================================================
    def _get_target_scans_for_action(self) -> List[Dict[str, Any]]:
        checked = [s for s in self.scan_items if s["checked"]]
        if checked:
            return checked
        cur = self._get_scan_by_id(self.active_scan_id)
        return [cur] if cur else []

    def action_auto_detect_qr(self):
        targets = self._get_target_scans_for_action()
        if not targets:
            QMessageBox.information(self, "No Scans", "Please load at least one scan first.")
            return
        self._start_background_worker("qr_only", targets)

    def action_process_scans(self):
        targets = self._get_target_scans_for_action()
        if not targets:
            QMessageBox.information(self, "No Scans", "Please load at least one scan first.")
            return
        self._start_background_worker("full_ocr", targets)

    def _start_background_worker(self, mode: str, targets: List[Dict[str, Any]]):
        if self.worker and self.worker.isRunning():
            QMessageBox.warning(self, "Busy", "Background processing is already running.")
            return

        templates_by_id = {}
        for t in self.db.list_templates():
            full_t = self.db.get_template(t["id"])
            if full_t:
                templates_by_id[t["id"]] = full_t

        self.btn_load_scans.setEnabled(False)
        self.btn_detect_qr.setEnabled(False)
        self.btn_process_scans.setEnabled(False)
        self.btn_export_excel.setEnabled(False)
        self.progress_bar.setValue(0)
        self.progress_bar.setVisible(True)
        self.btn_cancel_proc.setVisible(True)

        self.worker = BatchOCRWorker(mode, targets, templates_by_id, self.ocr_engine)
        self.worker.progress_updated.connect(self._on_worker_progress)
        self.worker.scan_completed.connect(self._on_worker_scan_completed)
        self.worker.batch_finished.connect(self._on_worker_finished)
        self.worker.start()

    def action_cancel_processing(self):
        if self.worker and self.worker.isRunning():
            self.worker.request_cancel()
            self._update_status_bar("Cancelling background task...")

    def _on_worker_progress(self, pct: int, msg: str):
        self.progress_bar.setValue(pct)
        self._update_status_bar(msg)

    def _on_worker_scan_completed(self, scan_id: int, payload: Dict[str, Any]):
        scan = self._get_scan_by_id(scan_id)
        if not scan:
            return
        scan["template_id"] = payload["template_id"]
        scan["page_index"] = payload["page_index"]
        scan["qr_raw"] = payload["qr_raw"]

        if payload["mode"] == "qr_only":
            if scan["status"] == "UNPROCESSED":
                scan["status"] = "DETECTED"
        else:
            scan["is_calibrated"] = payload["is_calibrated"]
            scan["warped_bgr"] = payload["warped_bgr"]
            scan["results"] = payload["results"]
            scan["counts"] = payload["counts"]
            scan["status"] = payload["status"]

        self._update_single_batch_list_label(scan_id)
        if scan_id == self.active_scan_id:
            self._display_scan_preview_and_cached_grid(scan)

    def _on_worker_finished(self, completed_count: int, was_cancelled: bool):
        self.btn_load_scans.setEnabled(True)
        self.btn_detect_qr.setEnabled(True)
        self.btn_process_scans.setEnabled(True)
        self.btn_export_excel.setEnabled(True)
        self.progress_bar.setVisible(False)
        self.btn_cancel_proc.setVisible(False)

        self._rebuild_batch_list_ui()
        if was_cancelled:
            self._update_status_bar(f"Processing cancelled after {completed_count} scan(s).")
        else:
            self._update_status_bar(f"Completed processing {completed_count} scan(s) in background.")

    def action_generate_and_load_demo_scan(self):
        if not self.active_template:
            return
        from formocr.utils.sample_scan_generator import SampleScanGenerator
        tid = self.active_template["id"]
        pages = [p for p in self.active_template["pages"] if p["page_index"] == self.active_page_idx]
        if not pages:
            return
        p_info = pages[0]
        p_fields = [f for f in self.active_template["fields"] if f["page_index"] == self.active_page_idx]
        out_scan = os.path.join("data", "sample_scans", f"Sample_Scan_{tid}_Page_{self.active_page_idx}.png")
        SampleScanGenerator.generate_synthetic_scan(
            out_scan, tid, self.active_template["version"], p_info, p_fields, len(self.active_template["pages"]), True
        )
        self._add_image_files_without_processing([out_scan])
        self.list_batch.setCurrentRow(self.list_batch.count() - 1)
        self.action_process_scans()

    # =========================================================================
    # OPERATOR REVIEW GRID & LIVE EDITING
    # =========================================================================
    def _rebuild_operator_review_grid(self):
        if not self.active_template:
            return
        pages = [p for p in self.active_template["pages"] if p["page_index"] == self.active_page_idx]
        if not pages:
            return
        p_info = pages[0]
        meta = p_info.get("layout_meta", {})
        is_sheet_rtl = bool(meta.get("is_rtl", False))
        max_r = meta.get("max_row", 28)
        max_c = meta.get("max_col", 11)
        merged_ranges = meta.get("merged_ranges", [])
        static_cells = meta.get("static_cells", [])

        self.updating_grid = True
        self.review_grid.setUpdatesEnabled(False)
        self.review_grid.blockSignals(True)
        self.review_grid.setLayoutDirection(Qt.RightToLeft if is_sheet_rtl else Qt.LeftToRight)
        self.review_grid.clearSpans()
        self.review_grid.clear()
        self.review_grid.setRowCount(max_r)
        self.review_grid.setColumnCount(max_c)

        col_labels = [get_column_letter(c) for c in range(1, max_c + 1)]
        self.review_grid.setHorizontalHeaderLabels(col_labels)
        self.review_grid.verticalHeader().setDefaultSectionSize(25)

        for rng in merged_ranges:
            r_span = rng["max_row"] - rng["min_row"] + 1
            c_span = rng["max_col"] - rng["min_col"] + 1
            if r_span > 1 or c_span > 1:
                self.review_grid.setSpan(rng["min_row"] - 1, rng["min_col"] - 1, r_span, c_span)

        for sc in static_cells:
            r0 = sc["row"] - 1
            c0 = sc["col"] - 1
            item = QTableWidgetItem(sc["text"])
            item.setFlags(Qt.ItemIsEnabled)
            item.setTextAlignment(Qt.AlignCenter)
            item.setFont(QFont("Segoe UI", 9, QFont.Bold))
            item.setBackground(QBrush(QColor("#283040" if self.current_theme == "dark" else "#E2E8F0")))
            item.setForeground(QBrush(QColor("#F8FAFC" if self.current_theme == "dark" else "#0F172A")))
            self.review_grid.setItem(r0, c0, item)

        page_fields = [f for f in self.active_template["fields"] if f["page_index"] == self.active_page_idx]
        cur_scan = self._get_scan_by_id(self.active_scan_id)
        page_res = cur_scan["results"] if (cur_scan and cur_scan["page_index"] == self.active_page_idx) else {}
        self.coord_By_rc.clear()

        cnt_green, cnt_yellow, cnt_red, cnt_empty = 0, 0, 0, 0

        for f in page_fields:
            r0 = f["row_index"] - 1
            c0 = f["col_index"] - 1
            coord = f["cell_coordinate"]
            self.coord_By_rc[(r0, c0)] = coord

            cell_state = page_res.get(coord, {})
            val_str = cell_state.get("val", "")
            status = cell_state.get("status", "EMPTY")
            msg = cell_state.get("msg", "Unprocessed / Empty")

            item = QTableWidgetItem(val_str)
            item.setTextAlignment(Qt.AlignCenter)
            item.setToolTip(f"Cell {coord} ({f['column_name']})\n{msg}")

            if status == "GREEN":
                cnt_green += 1
                item.setBackground(QBrush(QColor("#065F46" if self.current_theme == "dark" else "#D1FAE5")))
                item.setForeground(QBrush(QColor("#ECFDF5" if self.current_theme == "dark" else "#065F46")))
            elif status == "YELLOW":
                cnt_yellow += 1
                item.setBackground(QBrush(QColor("#78350F" if self.current_theme == "dark" else "#FEF3C7")))
                item.setForeground(QBrush(QColor("#FEF3C7" if self.current_theme == "dark" else "#92400E")))
            elif status == "RED":
                cnt_red += 1
                item.setBackground(QBrush(QColor("#7F1D1D" if self.current_theme == "dark" else "#FEE2E2")))
                item.setForeground(QBrush(QColor("#FEE2E2" if self.current_theme == "dark" else "#991B1B")))
            else:
                cnt_empty += 1

            self.review_grid.setItem(r0, c0, item)

        self.review_grid.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        self.lbl_kpi_green.setText(f"Verified: {cnt_green}")
        self.lbl_kpi_yellow.setText(f"Review: {cnt_yellow}")
        self.lbl_kpi_red.setText(f"Errors: {cnt_red}")
        self.lbl_kpi_blank.setText(f"Blank: {cnt_empty}")
        self.review_grid.blockSignals(False)
        self.review_grid.setUpdatesEnabled(True)
        self.updating_grid = False

    def on_review_cell_clicked(self, row: int, col: int):
        coord = self.coord_By_rc.get((row, col))
        if not coord:
            return
        cur_scan = self._get_scan_by_id(self.active_scan_id)
        if not cur_scan:
            return
        c_info = cur_scan["results"].get(coord)
        if not c_info:
            return
        crop_bgr = c_info.get("crop_bgr")
        if crop_bgr is not None:
            self.lbl_crop_img.setPixmap(cv2_to_qpixmap(crop_bgr, 250, 68))
        conf_pct = int(c_info.get("conf", 1.0) * 100)
        self.lbl_crop_details.setText(
            f"Cell: {coord} ({c_info.get('column_name', '')})   |   "
            f"Value: {c_info.get('val') or '[BLANK]'}   |   "
            f"Confidence: {conf_pct}%   |   "
            f"Status: {c_info.get('msg', '')}"
        )

    def on_review_cell_edited(self, item: QTableWidgetItem):
        if self.updating_grid:
            return
        row, col = item.row(), item.column()
        coord = self.coord_By_rc.get((row, col))
        if not coord:
            return
        cur_scan = self._get_scan_by_id(self.active_scan_id)
        if not cur_scan:
            return

        # Allow manual entry even if scan wasn't OCR'd yet
        c_info = cur_scan["results"].get(coord)
        if not c_info:
            field_meta = next(
                (f for f in (self.active_template["fields"] if self.active_template else [])
                 if f["page_index"] == self.active_page_idx and f["cell_coordinate"] == coord),
                {}
            )
            c_info = {
                "column_name": field_meta.get("column_name", ""),
                "expected_type": field_meta.get("expected_type", "float"),
                "min_val": field_meta.get("min_val"),
                "max_val": field_meta.get("max_val"),
                "crop_bgr": None,
            }
            cur_scan["results"][coord] = c_info

        new_raw = item.text().strip()
        norm_val = normalize_numeric_string(new_raw) if new_raw else ""
        status, msg = validate_cell_value_v26(
            norm_val, 1.0, c_info.get("expected_type", "float"), c_info.get("min_val"), c_info.get("max_val")
        )
        c_info["val"] = norm_val
        c_info["conf"] = 1.0
        c_info["status"] = status
        c_info["msg"] = msg + " (Edited)"

        # Recalculate scan counts & status badge
        counts = {"GREEN": 0, "YELLOW": 0, "RED": 0, "EMPTY": 0}
        for v in cur_scan["results"].values():
            st = v.get("status", "EMPTY")
            counts[st] = counts.get(st, 0) + 1
        cur_scan["counts"] = counts
        if counts["RED"] > 0:
            cur_scan["status"] = "ERROR"
        elif counts["YELLOW"] > 0:
            cur_scan["status"] = "REVIEW"
        else:
            cur_scan["status"] = "VERIFIED"

        self._update_single_batch_list_label(cur_scan["id"])
        self._rebuild_operator_review_grid()

    # =========================================================================
    # STEP 4: MULTI-SCAN & BATCH EXCEL EXPORT WITH PERSISTENT DIRECTORY MEMORY
    # =========================================================================
    def action_export_verified_excel(self):
        if not self.active_template:
            return
        targets = [s for s in self.scan_items if s["checked"] and s["results"]]
        if not targets:
            cur = self._get_scan_by_id(self.active_scan_id)
            if cur and cur["results"]:
                targets = [cur]
        if not targets:
            QMessageBox.information(
                self, "No Processed Scans",
                "Please process at least one checked scan (Step 3) before exporting to Excel."
            )
            return

        modes = [
            "1. Merge Checked Scans into ONE Excel File (Multi-Sheet Workbook)",
            "2. Export Separate Excel File for Each Checked Scan (Batch Folder)"
        ]
        choice, ok = QInputDialog.getItem(
            self,
            "Select Excel Export Mode",
            f"Exporting {len(targets)} processed scan(s). Choose export mode:",
            modes, 0, False
        )
        if not ok:
            return

        last_export_dir = self._get_last_dir("last_export_dir", os.path.join("data", "exports"))
        os.makedirs(last_export_dir, exist_ok=True)
        ts = datetime.now().strftime("%Y-%m-%d_%H-%M-%S")

        if choice.startswith("1."):
            default_fname = os.path.join(last_export_dir, f"{self.active_template['name']}_{ts}.xlsx")
            save_path, _ = QFileDialog.getSaveFileName(
                self, "Save Merged Excel Workbook", default_fname, "Excel Workbook (*.xlsx)"
            )
            if not save_path:
                return
            self._set_last_dir("last_export_dir", save_path)

            page_values: Dict[int, Dict[str, Any]] = {}
            total_cells, high_conf, reviewed = 0, 0, 0

            for s in targets:
                p_idx = s["page_index"]
                page_values.setdefault(p_idx, {})
                for coord, info in s["results"].items():
                    val = info.get("val", "")
                    if val != "":
                        page_values[p_idx][coord] = val
                        total_cells += 1
                        if info.get("status") == "GREEN":
                            high_conf += 1
                        else:
                            reviewed += 1

            out_path = export_verified_to_target_path(
                self.active_template["master_file_path"], save_path, page_values
            )
            self.db.log_export(self.active_template["id"], out_path, total_cells, high_conf, reviewed)
            self._refresh_history_table()
            QMessageBox.information(
                self, "Merged Export Complete",
                f"Exported {len(targets)} scan(s) ({total_cells} filled cells) into:\n\n{os.path.abspath(out_path)}"
            )
        else:
            out_dir = QFileDialog.getExistingDirectory(
                self, "Select Destination Folder for Batch Excel Export", last_export_dir
            )
            if not out_dir:
                return
            self._set_last_dir("last_export_dir", out_dir)

            exported_files = []
            for idx, s in enumerate(targets, 1):
                tpl = self.db.get_template(s["template_id"]) or self.active_template
                p_idx = s["page_index"]
                page_values = {p_idx: {}}
                total_cells, high_conf, reviewed = 0, 0, 0

                for coord, info in s["results"].items():
                    val = info.get("val", "")
                    if val != "":
                        page_values[p_idx][coord] = val
                        total_cells += 1
                        if info.get("status") == "GREEN":
                            high_conf += 1
                        else:
                            reviewed += 1

                scan_stem = os.path.splitext(s["filename"])[0]
                fname = f"{tpl['name']}_P{p_idx}_{scan_stem}_{ts}_{idx}.xlsx"
                target_fp = os.path.join(out_dir, fname)
                export_verified_to_target_path(tpl["master_file_path"], target_fp, page_values)
                self.db.log_export(tpl["id"], target_fp, total_cells, high_conf, reviewed)
                exported_files.append(target_fp)

            self._refresh_history_table()
            QMessageBox.information(
                self, "Batch Export Complete",
                f"Successfully exported {len(exported_files)} separate Excel workbooks to:\n\n{os.path.abspath(out_dir)}"
            )

    # =========================================================================
    # TEMPLATE STUDIO: HIGH-SPEED DELEGATE TABLES & FULL TEMPLATE CRUD
    # =========================================================================
    def _get_db_file_path(self) -> str:
        for attr in ("db_path", "_db_path", "filepath", "db_file"):
            val = getattr(self.db, attr, None)
            if val and isinstance(val, str):
                return val
        return os.path.join("data", "formocr.db")

    def _get_selected_admin_template_id(self) -> Optional[str]:
        item = self.list_admin_templates.currentItem()
        if item and item.data(Qt.UserRole):
            return str(item.data(Qt.UserRole))
        if getattr(self, "_active_admin_tid", None):
            return str(self._active_admin_tid)
        if self.list_admin_templates.count() > 0:
            first_it = self.list_admin_templates.item(0)
            if first_it and first_it.data(Qt.UserRole):
                return str(first_it.data(Qt.UserRole))
        if self.active_template and self.active_template.get("id"):
            return str(self.active_template["id"])
        return None

    def on_admin_template_selected(self, row: int):
        if row < 0 or row >= self.list_admin_templates.count():
            return
        item = self.list_admin_templates.item(row)
        if not item:
            return
        tid = item.data(Qt.UserRole)
        self._active_admin_tid = tid

        # Block signals on list_admin_templates while updating '▶ ' prefix so currentItem is never lost
        self.list_admin_templates.blockSignals(True)
        for idx_r in range(self.list_admin_templates.count()):
            it_r = self.list_admin_templates.item(idx_r)
            raw_lbl = it_r.data(Qt.UserRole + 1)
            if not raw_lbl:
                raw_lbl = it_r.text().lstrip("▶ ").strip()
                it_r.setData(Qt.UserRole + 1, raw_lbl)
            is_sel = (idx_r == row)
            it_r.setText(f"▶ {raw_lbl}" if is_sel else f"   {raw_lbl}")
            fnt = it_r.font()
            fnt.setBold(is_sel)
            it_r.setFont(fnt)
        self.list_admin_templates.blockSignals(False)

        tpl = self.db.get_template(tid)
        if not tpl:
            return
        fields = tpl["fields"]

        # Suspend UI repaints during table population (< 3ms total instead of ~3000ms)
        self.table_admin_columns.setUpdatesEnabled(False)
        self.table_admin_columns.blockSignals(True)
        self.table_admin_fields.setUpdatesEnabled(False)
        self.table_admin_fields.blockSignals(True)
        try:
            # 1. Populate Top Table: Unique Columns per Page (using fast delegate-backed items)
            col_groups: Dict[tuple, Dict[str, Any]] = {}
            for f in fields:
                key = (f["page_index"], f["col_index"])
                if key not in col_groups:
                    col_hdr = str(f.get("column_name") or "")
                    smart_t = infer_smart_data_type(col_hdr, str(f.get("expected_type") or "float"))
                    col_groups[key] = {
                        "page_index": f["page_index"],
                        "col_index": f["col_index"],
                        "col_letter": get_column_letter(f["col_index"]),
                        "column_name": col_hdr,
                        "expected_type": smart_t,
                        "min_val": f["min_val"],
                        "max_val": f["max_val"],
                    }

            sorted_cols = [col_groups[k] for k in sorted(col_groups.keys())]
            self.table_admin_columns.setRowCount(len(sorted_cols))
            for i, cg in enumerate(sorted_cols):
                p_it = QTableWidgetItem(str(cg["page_index"]))
                p_it.setFlags(Qt.ItemIsEnabled | Qt.ItemIsSelectable)
                p_it.setTextAlignment(Qt.AlignCenter)

                c_it = QTableWidgetItem(cg["col_letter"])
                c_it.setFlags(Qt.ItemIsEnabled | Qt.ItemIsSelectable)
                c_it.setTextAlignment(Qt.AlignCenter)
                c_it.setData(Qt.UserRole, cg["col_index"])

                self.table_admin_columns.setItem(i, 0, p_it)
                self.table_admin_columns.setItem(i, 1, c_it)
                self.table_admin_columns.setItem(i, 2, QTableWidgetItem(cg["column_name"]))
                self.table_admin_columns.setItem(i, 3, create_data_type_table_item(cg["expected_type"]))
                self.table_admin_columns.setItem(i, 4, QTableWidgetItem("" if cg["min_val"] is None else str(cg["min_val"])))
                self.table_admin_columns.setItem(i, 5, QTableWidgetItem("" if cg["max_val"] is None else str(cg["max_val"])))

            # 2. Populate Bottom Table: Individual Cells (zero QComboBox widget overhead!)
            self.table_admin_fields.setRowCount(len(fields))
            for i, f in enumerate(fields):
                p_item = QTableWidgetItem(str(f["page_index"]))
                p_item.setFlags(Qt.ItemIsEnabled | Qt.ItemIsSelectable)
                p_item.setTextAlignment(Qt.AlignCenter)

                c_item = QTableWidgetItem(f["cell_coordinate"])
                c_item.setFlags(Qt.ItemIsEnabled | Qt.ItemIsSelectable)
                c_item.setTextAlignment(Qt.AlignCenter)
                c_item.setData(Qt.UserRole, f["col_index"])

                col_hdr = str(f.get("column_name") or "")
                smart_t = infer_smart_data_type(col_hdr, str(f.get("expected_type") or "float"))

                self.table_admin_fields.setItem(i, 0, p_item)
                self.table_admin_fields.setItem(i, 1, c_item)
                self.table_admin_fields.setItem(i, 2, QTableWidgetItem(col_hdr))
                self.table_admin_fields.setItem(i, 3, create_data_type_table_item(smart_t))
                self.table_admin_fields.setItem(i, 4, QTableWidgetItem("" if f["min_val"] is None else str(f["min_val"])))
                self.table_admin_fields.setItem(i, 5, QTableWidgetItem("" if f["max_val"] is None else str(f["max_val"])))
                coords_txt = f"({f['norm_x']:.3f}, {f['norm_y']:.3f}, {f['norm_w']:.3f}, {f['norm_h']:.3f})"
                norm_item = QTableWidgetItem(coords_txt)
                norm_item.setFlags(Qt.ItemIsEnabled | Qt.ItemIsSelectable)
                self.table_admin_fields.setItem(i, 6, norm_item)
        finally:
            self.table_admin_columns.blockSignals(False)
            self.table_admin_columns.setUpdatesEnabled(True)
            self.table_admin_fields.blockSignals(False)
            self.table_admin_fields.setUpdatesEnabled(True)

    def action_admin_apply_column_rules_to_cells(self):
        """Copies Data Type, Min, and Max from the Column Rules table down to all matching cells in < 2ms."""
        col_rules: Dict[tuple, Dict[str, str]] = {}
        for r in range(self.table_admin_columns.rowCount()):
            p_idx = int(self.table_admin_columns.item(r, 0).text())
            col_letter = self.table_admin_columns.item(r, 1).text().strip()
            col_name = self.table_admin_columns.item(r, 2).text().strip()
            exp_type = get_table_row_data_type(self.table_admin_columns, r, 3)
            min_txt = self.table_admin_columns.item(r, 4).text().strip()
            max_txt = self.table_admin_columns.item(r, 5).text().strip()
            col_rules[(p_idx, col_letter)] = {
                "col_name": col_name,
                "exp_type": exp_type,
                "min_txt": min_txt,
                "max_txt": max_txt,
            }

        updated_cells = 0
        self.table_admin_fields.setUpdatesEnabled(False)
        self.table_admin_fields.blockSignals(True)
        try:
            for r in range(self.table_admin_fields.rowCount()):
                p_idx = int(self.table_admin_fields.item(r, 0).text())
                coord = self.table_admin_fields.item(r, 1).text().strip()
                col_letter = "".join(ch for ch in coord if ch.isalpha())
                rule = col_rules.get((p_idx, col_letter))
                if rule:
                    self.table_admin_fields.item(r, 2).setText(rule["col_name"])
                    set_table_row_data_type(self.table_admin_fields, r, 3, rule["exp_type"])
                    self.table_admin_fields.item(r, 4).setText(rule["min_txt"])
                    self.table_admin_fields.item(r, 5).setText(rule["max_txt"])
                    updated_cells += 1
        finally:
            self.table_admin_fields.blockSignals(False)
            self.table_admin_fields.setUpdatesEnabled(True)

        self._update_status_bar(f"Applied column validation rules across {updated_cells} cells.")

    def action_admin_save_validation_rules(self):
        tid = self._get_selected_admin_template_id()
        if not tid:
            QMessageBox.information(self, "Select Template", "Please select a template first.")
            return

        ans = QMessageBox.question(
            self,
            "Apply Column Rules?",
            "Do you want to apply changes from the top 'Column-Level Rules' table to all rows before saving?\n\n"
            "• Click 'Yes' to apply column rules across all rows.\n"
            "• Click 'No' to save the exact individual cell values shown in the bottom table.",
            QMessageBox.Yes | QMessageBox.No | QMessageBox.Cancel
        )
        if ans == QMessageBox.Cancel:
            return
        if ans == QMessageBox.Yes:
            self.action_admin_apply_column_rules_to_cells()

        rules_by_page: Dict[int, List[Dict[str, Any]]] = {}
        for r in range(self.table_admin_fields.rowCount()):
            p_idx = int(self.table_admin_fields.item(r, 0).text())
            coord = self.table_admin_fields.item(r, 1).text()
            col_name = self.table_admin_fields.item(r, 2).text().strip()
            exp_type = get_table_row_data_type(self.table_admin_fields, r, 3)
            min_txt = self.table_admin_fields.item(r, 4).text().strip()
            max_txt = self.table_admin_fields.item(r, 5).text().strip()
            try:
                min_v = float(min_txt) if min_txt else None
            except ValueError:
                min_v = None
            try:
                max_v = float(max_txt) if max_txt else None
            except ValueError:
                max_v = None
            rules_by_page.setdefault(p_idx, []).append({
                "cell_coordinate": coord,
                "column_name": col_name,
                "expected_type": exp_type,
                "min_val": min_v,
                "max_val": max_v,
            })

        for p_idx, r_list in rules_by_page.items():
            self.db.update_template_fields_rules(tid, p_idx, r_list)
        self.on_operator_template_changed(self.cmb_op_template.currentIndex())
        QMessageBox.information(self, "Rules Saved", "Column & Cell validation rules saved to database.")

    def action_admin_upload_excel(self):
        start_dir = self._get_last_dir("last_tpl_dir", "")
        excel_file, _ = QFileDialog.getOpenFileName(
            self, "Select Master Excel Workbook (.xlsx)", start_dir, "Excel Workbook (*.xlsx)"
        )
        if not excel_file:
            return
        self._set_last_dir("last_tpl_dir", excel_file)

        tid = self.db.next_template_id()
        base_name = os.path.splitext(os.path.basename(excel_file))[0]
        dest_excel = os.path.join("data", "templates", f"{tid}_{os.path.basename(excel_file)}")
        os.makedirs(os.path.dirname(dest_excel), exist_ok=True)
        shutil.copy2(excel_file, dest_excel)

        pages, fields = ExcelTemplateEngine.parse_workbook(dest_excel, tid)
        pdf_out = os.path.join("data", "printable_pdfs", f"{tid}_{base_name}.pdf")

        self.db.save_template(tid, base_name, os.path.basename(excel_file), dest_excel, pdf_out, pages, fields, 1)
        tpl = self.db.get_template(tid)
        db_file = self._get_db_file_path()

        if tpl:
            setup_dlg = PrintAndOrientationDialog(self, db_path=db_file, template=tpl, import_mode=True)
            setup_dlg.exec()
            if not os.path.exists(pdf_out):
                MultiOrientationFormPrinter.generate_pdf(pdf_out, tid, base_name, 1, tpl["pages"])

        self._refresh_templates_ui()
        for r in range(self.list_admin_templates.count()):
            if self.list_admin_templates.item(r).data(Qt.UserRole) == tid:
                self.list_admin_templates.setCurrentRow(r)
                break
        self._update_status_bar(f"Registered template '{base_name}' ({tid}) with per-sheet print setup.")

    def action_admin_edit_template(self):
        tid = self._get_selected_admin_template_id()
        if not tid:
            QMessageBox.information(self, "Select Template", "Please select a template from the list to edit.")
            return
        tpl = self.db.get_template(tid)
        if not tpl:
            return
        db_file = self._get_db_file_path()
        dlg = EditTemplateDialog(self, db=self.db, db_path=db_file, template=tpl)
        if dlg.exec() == QDialog.Accepted and dlg.saved_ok:
            self._refresh_templates_ui()
            for r in range(self.list_admin_templates.count()):
                if self.list_admin_templates.item(r).data(Qt.UserRole) == tid:
                    self.list_admin_templates.setCurrentRow(r)
                    break
            self._update_status_bar(f"Updated template {tid} and rebuilt printable PDF.")

    def action_admin_delete_template(self):
        tid = self._get_selected_admin_template_id()
        if not tid:
            QMessageBox.information(self, "Select Template", "Please select a template from the list to delete.")
            return
        tpl = self.db.get_template(tid)
        if not tpl:
            return
        ans = QMessageBox.question(
            self,
            "Confirm Delete Template",
            f"Are you sure you want to permanently delete Template '{tid} — {tpl['name']}'?\n\n"
            "All sheet definitions and validation rules for this template will be removed.",
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.No
        )
        if ans != QMessageBox.Yes:
            return
        db_file = self._get_db_file_path()
        delete_template_from_sqlite(db_file, tid)
        self._active_admin_tid = None
        self.table_admin_columns.setRowCount(0)
        self.table_admin_fields.setRowCount(0)
        self._refresh_templates_ui()
        self._update_status_bar(f"Deleted template {tid} ({tpl['name']}).")

    def action_admin_print_setup(self):
        tid = self._get_selected_admin_template_id()
        if not tid:
            QMessageBox.information(self, "Select Template", "Please select a template first.")
            return
        tpl = self.db.get_template(tid)
        if not tpl:
            return
        db_file = self._get_db_file_path()
        dlg = PrintAndOrientationDialog(self, db_path=db_file, template=tpl, import_mode=False)
        dlg.exec()
        if dlg.orientations_changed:
            cur_row = max(0, self.list_admin_templates.currentRow())
            self.on_admin_template_selected(cur_row)
            self.on_operator_template_changed(self.cmb_op_template.currentIndex())
            self._update_status_bar(f"Updated per-sheet print orientations for Template {tid}.")

    def action_admin_calibrate_grid(self):
        tid = self._get_selected_admin_template_id()
        if not tid:
            QMessageBox.information(self, "Select Template", "Please select a template from the list first.")
            return
        tpl = self.db.get_template(tid)
        if not tpl:
            return

        warped_bgr = None
        initial_pidx = 1
        photo_name = ""

        start_dir = self._get_last_dir("last_scan_dir", "data/sample_scans")
        fp, _ = QFileDialog.getOpenFileName(
            self,
            f"Select Sample Scan Photo for Sheet 1 of '{tpl['name']}' (or Cancel to load per-sheet inside Calibrator)",
            start_dir,
            "Images (*.png *.jpg *.jpeg *.bmp)"
        )
        if fp:
            self._set_last_dir("last_scan_dir", fp)
            bgr = load_image_unicode(fp)
            if bgr is not None:
                qr_info = VisionPipeline.detect_qr_payload(bgr)
                if qr_info and qr_info.get("page_index"):
                    det_p = int(qr_info["page_index"])
                    if any(int(p["page_index"]) == det_p for p in tpl["pages"]):
                        initial_pidx = det_p
                warped_bgr, _ = VisionPipeline.calibrate_and_warp(bgr)
                photo_name = os.path.basename(fp)

        db_file = self._get_db_file_path()
        dlg = InteractiveGridCalibratorDialog(
            self,
            db_path=db_file,
            template=tpl,
            warped_bgr=warped_bgr,
            initial_page_idx=initial_pidx,
            initial_photo_name=photo_name
        )
        dlg.exec()
        if dlg.saved_ok:
            cur_row = max(0, self.list_admin_templates.currentRow())
            self.on_admin_template_selected(cur_row)
            self.on_operator_template_changed(self.cmb_op_template.currentIndex())
            self._update_status_bar(f"Calibrated and locked per-sheet grid coordinates for Template {tid}.")

    def action_admin_open_pdf(self):
        tid = self._get_selected_admin_template_id()
        if not tid:
            return
        tpl = self.db.get_template(tid)
        if not tpl:
            return
        raw_pdf = tpl.get("printable_pdf_path") or os.path.join("data", "printable_pdfs", f"{tid}_{tpl['name']}.pdf")
        if not os.path.exists(raw_pdf) and "data" in raw_pdf:
            raw_pdf = os.path.normpath(raw_pdf[raw_pdf.find("data"):])
        if not os.path.exists(raw_pdf):
            MultiOrientationFormPrinter.generate_pdf(raw_pdf, tid, tpl["name"], tpl.get("version", 1), tpl["pages"])
        if os.path.exists(raw_pdf):
            pdf_path = os.path.abspath(raw_pdf)
            if sys.platform.startswith("win"):
                os.startfile(pdf_path)
            else:
                QMessageBox.information(self, "Printable PDF", f"PDF Path:\n{pdf_path}")

    def _refresh_history_table(self):
        rows = self.db.get_export_history()
        self.table_history.setRowCount(len(rows))
        for i, r in enumerate(rows):
            self.table_history.setItem(i, 0, QTableWidgetItem(str(r["id"])))
            self.table_history.setItem(i, 1, QTableWidgetItem(str(r.get("template_name") or r["template_id"])))
            self.table_history.setItem(i, 2, QTableWidgetItem(str(r["exported_filepath"])))
            self.table_history.setItem(i, 3, QTableWidgetItem(str(r["total_cells"])))
            self.table_history.setItem(i, 4, QTableWidgetItem(str(r["high_confidence_count"])))
            self.table_history.setItem(i, 5, QTableWidgetItem(str(r["export_timestamp"])))

    def show_license_dialog(self):
        QMessageBox.information(
            self,
            "Hardware & License Status",
            f"Machine ID:\n{LicenseManager.get_machine_id()}\n\n"
            f"License Status:\n{self.lic_msg}\n\n"
            f"Compute Provider:\n{self.ocr_engine.provider_label}"
        )


def main():
    app = QApplication(sys.argv)

    splash = Industrial3DSplashScreen(duration_sec=6.5)
    splash.show()
    QApplication.processEvents()

    state = {"ocr": None, "lic": None, "db": None}

    def init_ocr():
        state["ocr"] = HandwrittenOCREngine("models/handwritten_ocr.onnx")
        splash.set_telemetry(hw_txt=state["ocr"].provider_label)

    def init_lic():
        state["lic"] = LicenseManager.verify_license_file("license.key")
        lic_short = "Verified Commercial Key" if state["lic"][0] else "Evaluation Mode"
        splash.set_telemetry(lic_txt=lic_short)

    def init_db():
        state["db"] = DatabaseManager("data/formocr.db")
        splash.set_telemetry(db_txt="formocr.db Mounted (SQLite3)")

    splash.run_startup_sequence([
        (0.05, "1/5 • Initializing Homography & Geometry Engine...", None),
        (0.22, "2/5 • Loading Attention-CRNN Handwritten Neural Engine...", init_ocr),
        (0.48, "3/5 • Verifying RSA-2048 Hardware-Locked License...", init_lic),
        (0.72, "4/5 • Mounting Local SQLite Template & Rule Repository...", init_db),
        (0.90, "5/5 • Preparing DARAVID Industrial Workspace...", None),
    ])

    win = FormOCRMainWindow(db=state["db"], ocr_engine=state["ocr"], lic_info=state["lic"])
    splash.close()
    win.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
