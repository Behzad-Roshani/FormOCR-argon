# -*- coding: utf-8 -*-
"""
FormOCR Industrial Edition v2.5 — Multi-Sheet Interactive Template Grid Calibrator & Border-Line Eraser.
Upgrades in v2.5:
- Independent Per-Sheet Calibration: Each sheet in a multi-sheet Excel template has its own independent
  sample scan photo, its own vertical/horizontal grid lines, and saves independently to SQLite.
- Built-in 'Load Photo for Sheet...' and 90-degree rotation controls directly inside the calibrator window.
- Morphological Border-Line Eraser during cell slicing so printed cell borders are never misread as digit '1'.
"""
import os
import sqlite3
from typing import Dict, Any, List, Tuple, Optional

import cv2
import numpy as np
from openpyxl.utils import get_column_letter

from PySide6.QtCore import Qt, QRectF, QPointF
from PySide6.QtGui import QImage, QPixmap, QPainter, QPen, QColor, QFont, QCursor
from PySide6.QtWidgets import (
    QDialog, QVBoxLayout, QHBoxLayout, QLabel, QPushButton,
    QComboBox, QCheckBox, QMessageBox, QWidget, QScrollArea, QSlider, QFileDialog
)

from formocr.core.vision_pipeline import VisionPipeline, load_image_unicode


def rotate_bgr_90(bgr: np.ndarray, angle_deg: int) -> np.ndarray:
    angle = angle_deg % 360
    if angle == 90:
        return cv2.rotate(bgr, cv2.ROTATE_90_CLOCKWISE)
    elif angle == 180:
        return cv2.rotate(bgr, cv2.ROTATE_180)
    elif angle == 270:
        return cv2.rotate(bgr, cv2.ROTATE_90_COUNTERCLOCKWISE)
    return bgr


def create_placeholder_sheet_canvas(width: int = 2100, height: int = 2970) -> np.ndarray:
    """Creates a clean light-gray page canvas when no photo has been loaded for a sheet yet."""
    canvas = np.full((height, width, 3), 245, dtype=np.uint8)
    cv2.rectangle(canvas, (70, 70), (width - 70, height - 70), (180, 180, 180), 3)
    return canvas


def slice_cell_with_border_eraser(
    warped_bgr: np.ndarray,
    norm_x: float,
    norm_y: float,
    norm_w: float,
    norm_h: float
) -> Dict[str, Any]:
    """
    Slices a cell from the warped sheet image using calibrated normalized coordinates
    and actively removes printed table border lines along all 4 edges so vertical
    table lines are never mistaken for the digit '1' on empty or filled cells.
    """
    H, W = warped_bgr.shape[:2]
    x1 = max(0, min(W - 2, int(round(norm_x * W))))
    y1 = max(0, min(H - 2, int(round(norm_y * H))))
    x2 = max(x1 + 2, min(W, int(round((norm_x + norm_w) * W))))
    y2 = max(y1 + 2, min(H, int(round((norm_y + norm_h) * H))))

    crop_bgr = warped_bgr[y1:y2, x1:x2].copy()
    ch, cw = crop_bgr.shape[:2]
    if ch < 8 or cw < 8:
        return {
            "is_empty": True,
            "ink_ratio": 0.0,
            "inner_binary": np.zeros((28, 28), dtype=np.uint8),
            "crop_bgr": crop_bgr,
        }

    gray = cv2.cvtColor(crop_bgr, cv2.COLOR_BGR2GRAY)
    binary = cv2.adaptiveThreshold(
        gray, 255, cv2.ADAPTIVE_THRESH_GAUSSIAN_C, cv2.THRESH_BINARY_INV, 15, 6
    )

    # 1. Shave outer margin (where printed cell borders sit)
    pad_x = max(3, int(round(cw * 0.08)))
    pad_y = max(3, int(round(ch * 0.12)))
    if cw - 2 * pad_x <= 4 or ch - 2 * pad_y <= 4:
        pad_x = max(1, cw // 10)
        pad_y = max(1, ch // 10)

    inner = binary[pad_y:ch - pad_y, pad_x:cw - pad_x].copy()
    ih, iw = inner.shape[:2]

    # 2. Morphological Border-Line Eraser:
    if ih >= 10 and iw >= 10:
        v_kernel = cv2.getStructuringElement(cv2.MORPH_RECT, (1, max(7, int(ih * 0.72))))
        v_lines = cv2.morphologyEx(inner, cv2.MORPH_OPEN, v_kernel)
        edge_mask_v = np.zeros_like(inner)
        edge_w = max(4, int(iw * 0.22))
        edge_mask_v[:, :edge_w] = 255
        edge_mask_v[:, iw - edge_w:] = 255
        v_border_artifacts = cv2.bitwise_and(v_lines, edge_mask_v)
        v_border_artifacts = cv2.dilate(v_border_artifacts, np.ones((3, 3), dtype=np.uint8), iterations=1)
        inner = cv2.subtract(inner, v_border_artifacts)

        h_kernel = cv2.getStructuringElement(cv2.MORPH_RECT, (max(7, int(iw * 0.68)), 1))
        h_lines = cv2.morphologyEx(inner, cv2.MORPH_OPEN, h_kernel)
        edge_mask_h = np.zeros_like(inner)
        edge_h = max(3, int(ih * 0.22))
        edge_mask_h[:edge_h, :] = 255
        edge_mask_h[ih - edge_h:, :] = 255
        h_border_artifacts = cv2.bitwise_and(h_lines, edge_mask_h)
        h_border_artifacts = cv2.dilate(h_border_artifacts, np.ones((3, 3), dtype=np.uint8), iterations=1)
        inner = cv2.subtract(inner, h_border_artifacts)

    # 3. Connected-component cleanup: remove tiny speckle noise or border slivers
    num_labels, labels, stats, _ = cv2.connectedComponentsWithStats(inner, connectivity=8)
    cleaned = np.zeros_like(inner)
    valid_ink_pixels = 0
    for lbl in range(1, num_labels):
        x_c, y_c, w_c, h_c, area = stats[lbl]
        if area < 7:
            continue
        if (x_c <= 1 or x_c + w_c >= iw - 1) and w_c <= max(3, int(iw * 0.08)) and h_c >= int(ih * 0.55):
            continue
        if (y_c <= 1 or y_c + h_c >= ih - 1) and h_c <= max(3, int(ih * 0.10)) and w_c >= int(iw * 0.55):
            continue
        cleaned[labels == lbl] = 255
        valid_ink_pixels += area

    ink_ratio = float(valid_ink_pixels) / float(max(1, ih * iw))
    is_empty = bool(ink_ratio < 0.016 or valid_ink_pixels < 14)

    return {
        "is_empty": is_empty,
        "ink_ratio": ink_ratio,
        "inner_binary": cleaned,
        "crop_bgr": crop_bgr,
    }


def auto_detect_grid_lines_on_warped(
    warped_bgr: np.ndarray,
    current_v_lines: List[float],
    current_h_lines: List[float],
    search_radius_norm: float = 0.018
) -> Tuple[List[float], List[float]]:
    """
    Snaps vertical (X) and horizontal (Y) normalized grid lines to the strongest
    actual printed table lines detected on the warped sample scan for the current sheet.
    """
    H, W = warped_bgr.shape[:2]
    gray = cv2.cvtColor(warped_bgr, cv2.COLOR_BGR2GRAY)
    bw = cv2.adaptiveThreshold(
        gray, 255, cv2.ADAPTIVE_THRESH_MEAN_C, cv2.THRESH_BINARY_INV, 17, 7
    )

    min_x = max(0, int((min(current_v_lines) - 0.03) * W))
    max_x = min(W, int((max(current_v_lines) + 0.03) * W))
    min_y = max(0, int((min(current_h_lines) - 0.03) * H))
    max_y = min(H, int((max(current_h_lines) + 0.03) * H))

    v_kernel = cv2.getStructuringElement(cv2.MORPH_RECT, (1, 35))
    v_map = cv2.morphologyEx(bw, cv2.MORPH_OPEN, v_kernel)
    v_proj = np.sum(v_map[min_y:max_y, :], axis=0).astype(np.float32)

    h_kernel = cv2.getStructuringElement(cv2.MORPH_RECT, (35, 1))
    h_map = cv2.morphologyEx(bw, cv2.MORPH_OPEN, h_kernel)
    h_proj = np.sum(h_map[:, min_x:max_x], axis=1).astype(np.float32)

    rad_x = max(6, int(search_radius_norm * W))
    rad_y = max(5, int(search_radius_norm * H))

    new_v = []
    for vx in current_v_lines:
        px = int(round(vx * W))
        lo = max(10, px - rad_x)
        hi = min(W - 10, px + rad_x)
        if hi > lo and np.max(v_proj[lo:hi + 1]) > 255 * 25:
            best_px = lo + int(np.argmax(v_proj[lo:hi + 1]))
            new_v.append(float(best_px) / float(W))
        else:
            new_v.append(vx)

    new_h = []
    for hy in current_h_lines:
        py = int(round(hy * H))
        lo = max(10, py - rad_y)
        hi = min(H - 10, py + rad_y)
        if hi > lo and np.max(h_proj[lo:hi + 1]) > 255 * 25:
            best_py = lo + int(np.argmax(h_proj[lo:hi + 1]))
            new_h.append(float(best_py) / float(H))
        else:
            new_h.append(hy)

    return sorted(new_v), sorted(new_h)


def save_calibrated_grid_for_page_to_db(
    db_path: str,
    template_id: str,
    page_index: int,
    col_indices_sorted: List[int],
    row_indices_sorted: List[int],
    v_lines_norm: List[float],
    h_lines_norm: List[float],
    is_rtl: bool
) -> int:
    """
    Persists calibrated (norm_x, norm_y, norm_w, norm_h) into SQLite `template_fields`
    for ONE specific sheet (`page_index`) of a template.
    """
    num_cols = len(col_indices_sorted)
    num_rows = len(row_indices_sorted)
    if len(v_lines_norm) != num_cols + 1 or len(h_lines_norm) != num_rows + 1:
        raise ValueError("Grid boundary line count mismatch.")

    col_geom: Dict[int, Tuple[float, float]] = {}
    for idx, col_idx in enumerate(col_indices_sorted):
        left_i = (num_cols - 1 - idx) if is_rtl else idx
        nx = float(v_lines_norm[left_i])
        nw = max(0.005, float(v_lines_norm[left_i + 1] - v_lines_norm[left_i]))
        col_geom[col_idx] = (nx, nw)

    row_geom: Dict[int, Tuple[float, float]] = {}
    for idx, row_idx in enumerate(row_indices_sorted):
        ny = float(h_lines_norm[idx])
        nh = max(0.005, float(h_lines_norm[idx + 1] - h_lines_norm[idx]))
        row_geom[row_idx] = (ny, nh)

    updated = 0
    conn = sqlite3.connect(db_path)
    try:
        cur = conn.cursor()
        for r_idx in row_indices_sorted:
            ny, nh = row_geom[r_idx]
            for c_idx in col_indices_sorted:
                nx, nw = col_geom[c_idx]
                coord = f"{get_column_letter(c_idx)}{r_idx}"
                cur.execute(
                    """
                    UPDATE template_fields
                       SET norm_x = ?, norm_y = ?, norm_w = ?, norm_h = ?
                     WHERE template_id = ? AND page_index = ? AND cell_coordinate = ?
                    """,
                    (nx, ny, nw, nh, template_id, page_index, coord)
                )
                updated += cur.rowcount
        conn.commit()
    finally:
        conn.close()
    return updated


class InteractiveGridCanvas(QWidget):
    """
    Interactive zoomable canvas displaying the warped template image and draggable
    Vertical (Column) and Horizontal (Row) grid lines for the active sheet.
    """
    def __init__(
        self,
        warped_bgr: np.ndarray,
        v_lines: List[float],
        h_lines: List[float],
        col_labels: List[str],
        row_labels: List[str],
        on_lines_modified=None,
        parent=None
    ):
        super().__init__(parent)
        self.setMouseTracking(True)
        self.v_lines = list(v_lines)
        self.h_lines = list(h_lines)
        self.col_labels = col_labels
        self.row_labels = row_labels
        self.on_lines_modified = on_lines_modified

        self.img_w = 2100
        self.img_h = 2970
        self.base_pixmap = QPixmap()
        self.zoom = 0.45
        self.drag_mode: Optional[str] = None
        self.drag_idx: int = -1
        self.last_mouse_pos = QPointF()
        self.hover_mode: Optional[str] = None
        self.hover_idx: int = -1

        self.set_warped_image(warped_bgr)

    def set_warped_image(self, warped_bgr: np.ndarray):
        rgb = cv2.cvtColor(warped_bgr, cv2.COLOR_BGR2RGB)
        h, w, ch = rgb.shape
        self.img_w = w
        self.img_h = h
        qimg = QImage(rgb.data, w, h, ch * w, QImage.Format_RGB888).copy()
        self.base_pixmap = QPixmap.fromImage(qimg)
        self._update_canvas_size()
        self.update()

    def set_zoom(self, zoom_factor: float):
        self.zoom = max(0.25, min(1.5, zoom_factor))
        self._update_canvas_size()
        self.update()

    def _update_canvas_size(self):
        self.setFixedSize(int(self.img_w * self.zoom), int(self.img_h * self.zoom))

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        painter.setRenderHint(QPainter.SmoothPixmapTransform, True)

        W = self.width()
        H = self.height()
        if not self.base_pixmap.isNull():
            painter.drawPixmap(0, 0, W, H, self.base_pixmap)

        if not self.v_lines or not self.h_lines:
            return

        x_min = int(self.v_lines[0] * W)
        x_max = int(self.v_lines[-1] * W)
        y_min = int(self.h_lines[0] * H)
        y_max = int(self.h_lines[-1] * H)

        painter.fillRect(QRectF(x_min, y_min, x_max - x_min, y_max - y_min), QColor(37, 99, 235, 28))

        font = QFont("Segoe UI", 9, QFont.Bold)
        painter.setFont(font)

        # Vertical Lines (Columns)
        for i, vx in enumerate(self.v_lines):
            px = int(round(vx * W))
            is_active = (self.drag_mode == "v" and self.drag_idx == i) or (self.hover_mode == "v" and self.hover_idx == i)
            is_outer = (i == 0 or i == len(self.v_lines) - 1)
            pen = QPen(
                QColor("#10B981") if is_active else (QColor("#2563EB") if is_outer else QColor("#06B6D4")),
                3 if (is_active or is_outer) else 2,
                Qt.SolidLine
            )
            painter.setPen(pen)
            painter.drawLine(px, max(0, y_min - 28), px, min(H, y_max + 20))

            if i < len(self.v_lines) - 1 and i < len(self.col_labels):
                next_px = int(round(self.v_lines[i + 1] * W))
                cx = (px + next_px) // 2
                badge_rect = QRectF(cx - 16, max(4, y_min - 24), 32, 18)
                painter.fillRect(badge_rect, QColor(15, 23, 42, 210))
                painter.setPen(QColor("#38BDF8"))
                painter.drawText(badge_rect, Qt.AlignCenter, self.col_labels[i])

        # Horizontal Lines (Rows)
        for j, hy in enumerate(self.h_lines):
            py = int(round(hy * H))
            is_active = (self.drag_mode == "h" and self.drag_idx == j) or (self.hover_mode == "h" and self.hover_idx == j)
            is_outer = (j == 0 or j == len(self.h_lines) - 1)
            pen = QPen(
                QColor("#EF4444") if is_active else (QColor("#D97706") if is_outer else QColor("#F59E0B")),
                3 if (is_active or is_outer) else 1.6,
                Qt.SolidLine
            )
            painter.setPen(pen)
            painter.drawLine(max(0, x_min - 36), py, min(W, x_max + 20), py)

            if j < len(self.h_lines) - 1 and j < len(self.row_labels):
                next_py = int(round(self.h_lines[j + 1] * H))
                cy = (py + next_py) // 2
                badge_rect = QRectF(max(2, x_min - 34), cy - 8, 30, 16)
                painter.fillRect(badge_rect, QColor(15, 23, 42, 210))
                painter.setPen(QColor("#FBBF24"))
                painter.drawText(badge_rect, Qt.AlignCenter, self.row_labels[j])

    def _hit_test(self, pos: QPointF) -> Tuple[Optional[str], int]:
        W = max(1, self.width())
        H = max(1, self.height())
        x = pos.x()
        y = pos.y()
        tol_px = 7.0

        best_v_dist = tol_px + 1.0
        best_v_idx = -1
        for i, vx in enumerate(self.v_lines):
            d = abs(x - vx * W)
            if d <= tol_px and d < best_v_dist:
                best_v_dist = d
                best_v_idx = i

        best_h_dist = tol_px + 1.0
        best_h_idx = -1
        for j, hy in enumerate(self.h_lines):
            d = abs(y - hy * H)
            if d <= tol_px and d < best_h_dist:
                best_h_dist = d
                best_h_idx = j

        if best_v_idx >= 0 and best_v_dist <= best_h_dist:
            return "v", best_v_idx
        if best_h_idx >= 0:
            return "h", best_h_idx
        return None, -1

    def mousePressEvent(self, event):
        if event.button() != Qt.LeftButton:
            return
        pos = event.position()
        self.last_mouse_pos = pos

        if event.modifiers() & Qt.ShiftModifier:
            self.drag_mode = "all"
            self.drag_idx = -1
            self.setCursor(QCursor(Qt.SizeAllCursor))
            self.update()
            return

        mode, idx = self._hit_test(pos)
        self.drag_mode = mode
        self.drag_idx = idx
        self.update()

    def mouseMoveEvent(self, event):
        pos = event.position()
        W = float(max(1, self.width()))
        H = float(max(1, self.height()))

        if self.drag_mode == "all":
            dx = (pos.x() - self.last_mouse_pos.x()) / W
            dy = (pos.y() - self.last_mouse_pos.y()) / H
            self.last_mouse_pos = pos
            if self.v_lines[0] + dx > 0.01 and self.v_lines[-1] + dx < 0.99:
                self.v_lines = [v + dx for v in self.v_lines]
            if self.h_lines[0] + dy > 0.01 and self.h_lines[-1] + dy < 0.99:
                self.h_lines = [h + dy for h in self.h_lines]
            if self.on_lines_modified:
                self.on_lines_modified()
            self.update()
            return

        if self.drag_mode == "v" and 0 <= self.drag_idx < len(self.v_lines):
            nx = pos.x() / W
            lo = self.v_lines[self.drag_idx - 1] + 0.006 if self.drag_idx > 0 else 0.01
            hi = self.v_lines[self.drag_idx + 1] - 0.006 if self.drag_idx < len(self.v_lines) - 1 else 0.99
            self.v_lines[self.drag_idx] = max(lo, min(hi, nx))
            if self.on_lines_modified:
                self.on_lines_modified()
            self.update()
            return

        if self.drag_mode == "h" and 0 <= self.drag_idx < len(self.h_lines):
            ny = pos.y() / H
            lo = self.h_lines[self.drag_idx - 1] + 0.004 if self.drag_idx > 0 else 0.01
            hi = self.h_lines[self.drag_idx + 1] - 0.004 if self.drag_idx < len(self.h_lines) - 1 else 0.99
            self.h_lines[self.drag_idx] = max(lo, min(hi, ny))
            if self.on_lines_modified:
                self.on_lines_modified()
            self.update()
            return

        mode, idx = self._hit_test(pos)
        self.hover_mode = mode
        self.hover_idx = idx
        if mode == "v":
            self.setCursor(QCursor(Qt.SplitHCursor))
        elif mode == "h":
            self.setCursor(QCursor(Qt.SplitVCursor))
        else:
            self.setCursor(QCursor(Qt.ArrowCursor))
        self.update()

    def mouseReleaseEvent(self, event):
        self.drag_mode = None
        self.drag_idx = -1
        self.update()


class InteractiveGridCalibratorDialog(QDialog):
    """
    Multi-Sheet Interactive Grid Calibrator Dialog (v2.5):
    - Each sheet (`page_index`) maintains its own independent sample photo and grid coordinates.
    - User can select any sheet from 'Target Sheet', click 'Load Photo for Sheet...' to load that
      sheet's specific printed scan, adjust lines, and save each sheet independently.
    """
    def __init__(
        self,
        parent,
        db_path: str,
        template: Dict[str, Any],
        warped_bgr: Optional[np.ndarray] = None,
        initial_page_idx: int = 1,
        initial_photo_name: str = ""
    ):
        super().__init__(parent)
        self.setWindowTitle(f"Multi-Sheet Interactive Grid Calibrator — {template['id']} ({template['name']})")
        self.resize(1220, 840)
        self.setLayoutDirection(Qt.LeftToRight)

        self.db_path = db_path
        self.template = template
        self.page_idx = initial_page_idx
        self.saved_ok = False
        self.last_browse_dir = "data/sample_scans" if os.path.exists("data/sample_scans") else ""

        # Per-sheet state dictionary: page_index -> dict of grid state & photo
        self.sheet_states: Dict[int, Dict[str, Any]] = {}
        for p in template["pages"]:
            pidx = int(p["page_index"])
            v_lines, h_lines, col_labels, row_labels, col_sorted, row_sorted, is_rtl = (
                self._extract_initial_grid_from_template(pidx)
            )
            has_init_img = (pidx == initial_page_idx and warped_bgr is not None)
            self.sheet_states[pidx] = {
                "sheet_name": p["sheet_name"],
                "v_lines": v_lines,
                "h_lines": h_lines,
                "col_labels": col_labels,
                "row_labels": row_labels,
                "col_indices_sorted": col_sorted,
                "row_indices_sorted": row_sorted,
                "is_rtl": is_rtl,
                "raw_bgr": warped_bgr.copy() if has_init_img else None,
                "warped_bgr": warped_bgr.copy() if has_init_img else create_placeholder_sheet_canvas(),
                "photo_name": initial_photo_name if has_init_img else "No photo loaded for this sheet",
                "rotation": 0,
                "has_photo": has_init_img,
                "modified": False,
                "saved_to_db": False,
            }

        layout = QVBoxLayout(self)
        layout.setContentsMargins(10, 10, 10, 10)
        layout.setSpacing(6)

        # Row 1: Sheet Selector + Per-Sheet Photo Loader & Rotation + Save Controls
        top_bar = QHBoxLayout()
        top_bar.setSpacing(6)

        top_bar.addWidget(QLabel("Target Sheet:"))
        self.cmb_sheet = QComboBox()
        self.cmb_sheet.setMinimumWidth(185)
        for p in template["pages"]:
            self.cmb_sheet.addItem(f"P{p['page_index']}: {p['sheet_name']}", int(p["page_index"]))
        self.cmb_sheet.setCurrentIndex(max(0, initial_page_idx - 1))
        self.cmb_sheet.currentIndexChanged.connect(self._on_sheet_changed)
        top_bar.addWidget(self.cmb_sheet)

        btn_load_photo = QPushButton("Load Photo for This Sheet...")
        btn_load_photo.setToolTip("Select a scanned photo specifically for the currently selected sheet")
        btn_load_photo.clicked.connect(self.action_load_photo_for_current_sheet)
        top_bar.addWidget(btn_load_photo)

        btn_rot_l = QPushButton("↺ 90°")
        btn_rot_l.setObjectName("secondaryBtn")
        btn_rot_l.setToolTip("Rotate current sheet photo 90° counter-clockwise")
        btn_rot_l.clicked.connect(lambda: self.action_rotate_sheet_photo(-90))
        top_bar.addWidget(btn_rot_l)

        btn_rot_r = QPushButton("↻ 90°")
        btn_rot_r.setObjectName("secondaryBtn")
        btn_rot_r.setToolTip("Rotate current sheet photo 90° clockwise")
        btn_rot_r.clicked.connect(lambda: self.action_rotate_sheet_photo(90))
        top_bar.addWidget(btn_rot_r)

        top_bar.addStretch()

        self.chk_copy_all = QCheckBox("Also copy this grid to other sheets")
        self.chk_copy_all.setChecked(False)
        self.chk_copy_all.setToolTip("Unchecked (default): saves ONLY the active sheet. Checked: copies this grid to all sheets.")
        top_bar.addWidget(self.chk_copy_all)

        btn_save_sheet = QPushButton("Save Current Sheet Grid")
        btn_save_sheet.setObjectName("secondaryBtn")
        btn_save_sheet.setToolTip("Save the calibrated grid for the current sheet to database (keeps window open to calibrate next sheet)")
        btn_save_sheet.clicked.connect(lambda: self.action_save_grid(close_after=False))
        top_bar.addWidget(btn_save_sheet)

        btn_save_close = QPushButton("Save All && Close")
        btn_save_close.setObjectName("successBtn")
        btn_save_close.setToolTip("Save all calibrated sheets to database and close calibrator")
        btn_save_close.clicked.connect(lambda: self.action_save_grid(close_after=True))
        top_bar.addWidget(btn_save_close)

        layout.addLayout(top_bar)

        # Row 2: Grid Alignment Tools + Zoom + Active Sheet Photo Status
        tools_bar = QHBoxLayout()
        tools_bar.setSpacing(8)

        btn_auto = QPushButton("Auto-Snap Lines to Image")
        btn_auto.setToolTip("Automatically snap vertical & horizontal lines to the printed black borders on this sheet's scan")
        btn_auto.clicked.connect(self.action_auto_snap)
        tools_bar.addWidget(btn_auto)

        btn_even_rows = QPushButton("Distribute Rows Evenly")
        btn_even_rows.setObjectName("secondaryBtn")
        btn_even_rows.setToolTip("Align just the Top-most and Bottom-most horizontal lines, then click to space all rows equally")
        btn_even_rows.clicked.connect(self.action_distribute_rows_evenly)
        tools_bar.addWidget(btn_even_rows)

        btn_even_cols = QPushButton("Distribute Cols Evenly")
        btn_even_cols.setObjectName("secondaryBtn")
        btn_even_cols.setToolTip("Space all columns equally between the Left-most and Right-most vertical lines")
        btn_even_cols.clicked.connect(self.action_distribute_cols_evenly)
        tools_bar.addWidget(btn_even_cols)

        tools_bar.addWidget(QLabel("Zoom:"))
        self.slider_zoom = QSlider(Qt.Horizontal)
        self.slider_zoom.setRange(25, 135)
        self.slider_zoom.setValue(48)
        self.slider_zoom.setFixedWidth(110)
        self.slider_zoom.valueChanged.connect(self._on_zoom_changed)
        tools_bar.addWidget(self.slider_zoom)

        tools_bar.addSpacing(10)
        self.lbl_sheet_photo_status = QLabel("")
        self.lbl_sheet_photo_status.setStyleSheet("color: #38BDF8; font-weight: bold; font-size: 11px;")
        tools_bar.addWidget(self.lbl_sheet_photo_status, 1)

        layout.addLayout(tools_bar)

        lbl_help = QLabel(
            "• Per-Sheet Calibration: Select each sheet in 'Target Sheet' and click 'Load Photo for This Sheet...' to load its scan   |   "
            "• Drag CYAN Vertical Lines (Columns) & AMBER Horizontal Lines (Rows)   |   "
            "• Hold SHIFT + Drag to move the whole table"
        )
        lbl_help.setStyleSheet("color: #93C5FD; font-size: 11px; background: #1E293B; padding: 4px 8px; border-radius: 4px;")
        layout.addWidget(lbl_help)

        st = self.sheet_states[self.page_idx]
        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(False)
        self.scroll.setAlignment(Qt.AlignCenter)
        self.canvas = InteractiveGridCanvas(
            st["warped_bgr"],
            st["v_lines"],
            st["h_lines"],
            st["col_labels"],
            st["row_labels"],
            on_lines_modified=self._on_canvas_lines_modified
        )
        self.canvas.set_zoom(self.slider_zoom.value() / 100.0)
        self.scroll.setWidget(self.canvas)
        layout.addWidget(self.scroll, 1)

        self._update_sheet_status_banner()

    def _extract_initial_grid_from_template(self, p_idx: int):
        pages = [p for p in self.template["pages"] if int(p["page_index"]) == int(p_idx)]
        meta = pages[0].get("layout_meta", {}) if pages else {}
        is_rtl = bool(meta.get("is_rtl", True))

        p_fields = [f for f in self.template["fields"] if int(f["page_index"]) == int(p_idx)]
        if not p_fields:
            p_fields = self.template["fields"]

        col_indices_sorted = sorted({f["col_index"] for f in p_fields})
        row_indices_sorted = sorted({f["row_index"] for f in p_fields})

        col_boxes = {}
        for f in p_fields:
            c = f["col_index"]
            if c not in col_boxes:
                col_boxes[c] = (float(f["norm_x"]), float(f["norm_x"] + f["norm_w"]))

        lr_cols = sorted(col_boxes.items(), key=lambda kv: kv[1][0])
        v_lines = [kv[1][0] for kv in lr_cols]
        v_lines.append(lr_cols[-1][1][1])

        row_boxes = {}
        for f in p_fields:
            r = f["row_index"]
            if r not in row_boxes:
                row_boxes[r] = (float(f["norm_y"]), float(f["norm_y"] + f["norm_h"]))

        tb_rows = sorted(row_boxes.items(), key=lambda kv: kv[1][0])
        h_lines = [kv[1][0] for kv in tb_rows]
        h_lines.append(tb_rows[-1][1][1])

        col_labels = [get_column_letter(kv[0]) for kv in lr_cols]
        row_labels = [f"R{kv[0]}" for kv in tb_rows]
        return v_lines, h_lines, col_labels, row_labels, col_indices_sorted, row_indices_sorted, is_rtl

    def _sync_canvas_to_current_sheet_state(self):
        if self.page_idx in self.sheet_states:
            st = self.sheet_states[self.page_idx]
            st["v_lines"] = list(self.canvas.v_lines)
            st["h_lines"] = list(self.canvas.h_lines)

    def _on_canvas_lines_modified(self):
        if self.page_idx in self.sheet_states:
            st = self.sheet_states[self.page_idx]
            st["v_lines"] = list(self.canvas.v_lines)
            st["h_lines"] = list(self.canvas.h_lines)
            st["modified"] = True
            self._update_sheet_status_banner()

    def _update_sheet_status_banner(self):
        st = self.sheet_states[self.page_idx]
        state_badge = "Saved" if st["saved_to_db"] else ("Modified (Unsaved)" if st["modified"] else "Loaded from DB")
        rot_txt = f" ({st['rotation']}°)" if st["rotation"] else ""
        self.lbl_sheet_photo_status.setText(
            f"Sheet P{self.page_idx} ({st['sheet_name']})   |   Photo: {st['photo_name']}{rot_txt}   |   Grid State: {state_badge}"
        )

    def _on_sheet_changed(self, idx: int):
        # Save current canvas lines into the outgoing sheet state before switching
        self._sync_canvas_to_current_sheet_state()

        new_pidx = self.cmb_sheet.currentData()
        if not new_pidx:
            return
        self.page_idx = int(new_pidx)
        st = self.sheet_states[self.page_idx]

        self.canvas.v_lines = list(st["v_lines"])
        self.canvas.h_lines = list(st["h_lines"])
        self.canvas.col_labels = st["col_labels"]
        self.canvas.row_labels = st["row_labels"]
        self.canvas.set_warped_image(st["warped_bgr"])
        self._update_sheet_status_banner()

    def action_load_photo_for_current_sheet(self):
        self._sync_canvas_to_current_sheet_state()
        st = self.sheet_states[self.page_idx]
        fp, _ = QFileDialog.getOpenFileName(
            self,
            f"Select Sample Printed/Scanned Photo for Sheet P{self.page_idx} ({st['sheet_name']})",
            self.last_browse_dir,
            "Images (*.png *.jpg *.jpeg *.bmp)"
        )
        if not fp:
            return
        self.last_browse_dir = os.path.dirname(fp)
        bgr = load_image_unicode(fp)
        if bgr is None:
            QMessageBox.warning(self, "Read Error", "Could not read selected image file.")
            return

        warped, _ = VisionPipeline.calibrate_and_warp(bgr)
        st["raw_bgr"] = bgr
        st["warped_bgr"] = warped
        st["photo_name"] = os.path.basename(fp)
        st["rotation"] = 0
        st["has_photo"] = True
        self.canvas.set_warped_image(warped)
        self._update_sheet_status_banner()

    def action_rotate_sheet_photo(self, delta_deg: int):
        self._sync_canvas_to_current_sheet_state()
        st = self.sheet_states[self.page_idx]
        st["rotation"] = (st.get("rotation", 0) + delta_deg) % 360
        if st["raw_bgr"] is not None:
            rot_raw = rotate_bgr_90(st["raw_bgr"], st["rotation"])
            warped, _ = VisionPipeline.calibrate_and_warp(rot_raw)
            st["warped_bgr"] = warped
        else:
            st["warped_bgr"] = rotate_bgr_90(st["warped_bgr"], delta_deg)
        self.canvas.set_warped_image(st["warped_bgr"])
        self._update_sheet_status_banner()

    def _on_zoom_changed(self, val: int):
        self.canvas.set_zoom(val / 100.0)

    def action_auto_snap(self):
        st = self.sheet_states[self.page_idx]
        if not st["has_photo"]:
            QMessageBox.information(
                self, "Load Sheet Photo First",
                f"Please click 'Load Photo for This Sheet...' to load a sample scan for Sheet P{self.page_idx} before auto-snapping."
            )
            return
        new_v, new_h = auto_detect_grid_lines_on_warped(
            st["warped_bgr"], self.canvas.v_lines, self.canvas.h_lines
        )
        self.canvas.v_lines = new_v
        self.canvas.h_lines = new_h
        self._on_canvas_lines_modified()
        self.canvas.update()

    def action_distribute_rows_evenly(self):
        n = len(self.canvas.h_lines)
        if n < 3:
            return
        y_top = self.canvas.h_lines[0]
        y_bot = self.canvas.h_lines[-1]
        self.canvas.h_lines = [y_top + (y_bot - y_top) * (i / (n - 1)) for i in range(n)]
        self._on_canvas_lines_modified()
        self.canvas.update()

    def action_distribute_cols_evenly(self):
        n = len(self.canvas.v_lines)
        if n < 3:
            return
        x_left = self.canvas.v_lines[0]
        x_right = self.canvas.v_lines[-1]
        self.canvas.v_lines = [x_left + (x_right - x_left) * (i / (n - 1)) for i in range(n)]
        self._on_canvas_lines_modified()
        self.canvas.update()

    def action_save_grid(self, close_after: bool = True):
        self._sync_canvas_to_current_sheet_state()
        cur_st = self.sheet_states[self.page_idx]

        if self.chk_copy_all.isChecked():
            # Copy current sheet's v_lines/h_lines to all compatible sheets and save all
            total_updated = 0
            saved_sheets = []
            for pidx, st in self.sheet_states.items():
                if len(st["v_lines"]) == len(cur_st["v_lines"]) and len(st["h_lines"]) == len(cur_st["h_lines"]):
                    st["v_lines"] = list(cur_st["v_lines"])
                    st["h_lines"] = list(cur_st["h_lines"])
                cnt = save_calibrated_grid_for_page_to_db(
                    db_path=self.db_path,
                    template_id=self.template["id"],
                    page_index=pidx,
                    col_indices_sorted=st["col_indices_sorted"],
                    row_indices_sorted=st["row_indices_sorted"],
                    v_lines_norm=st["v_lines"],
                    h_lines_norm=st["h_lines"],
                    is_rtl=st["is_rtl"]
                )
                st["saved_to_db"] = True
                st["modified"] = False
                total_updated += cnt
                saved_sheets.append(f"P{pidx}")
            self.saved_ok = True
            self._update_sheet_status_banner()
            QMessageBox.information(
                self,
                "All Sheets Calibrated",
                f"Saved calibrated coordinates for {total_updated} cells across all sheets ({', '.join(saved_sheets)})."
            )
            if close_after:
                self.accept()
            return

        if not close_after:
            # Save ONLY the currently active sheet and keep the dialog open so user can switch to the next sheet
            cnt = save_calibrated_grid_for_page_to_db(
                db_path=self.db_path,
                template_id=self.template["id"],
                page_index=self.page_idx,
                col_indices_sorted=cur_st["col_indices_sorted"],
                row_indices_sorted=cur_st["row_indices_sorted"],
                v_lines_norm=cur_st["v_lines"],
                h_lines_norm=cur_st["h_lines"],
                is_rtl=cur_st["is_rtl"]
            )
            cur_st["saved_to_db"] = True
            cur_st["modified"] = False
            self.saved_ok = True
            self._update_sheet_status_banner()
            QMessageBox.information(
                self,
                f"Sheet P{self.page_idx} Saved",
                f"Saved calibrated grid coordinates ({cnt} cells) specifically for Sheet P{self.page_idx} ({cur_st['sheet_name']}).\n\n"
                "You can now select another sheet from 'Target Sheet' above to load its photo and calibrate it independently."
            )
        else:
            # Save the current sheet PLUS any other sheets that were modified during this session
            total_updated = 0
            saved_sheets = []
            for pidx, st in self.sheet_states.items():
                if pidx == self.page_idx or st["modified"] or st["has_photo"]:
                    cnt = save_calibrated_grid_for_page_to_db(
                        db_path=self.db_path,
                        template_id=self.template["id"],
                        page_index=pidx,
                        col_indices_sorted=st["col_indices_sorted"],
                        row_indices_sorted=st["row_indices_sorted"],
                        v_lines_norm=st["v_lines"],
                        h_lines_norm=st["h_lines"],
                        is_rtl=st["is_rtl"]
                    )
                    st["saved_to_db"] = True
                    st["modified"] = False
                    total_updated += cnt
                    saved_sheets.append(f"P{pidx} ({st['sheet_name']})")
            self.saved_ok = True
            QMessageBox.information(
                self,
                "Grid Calibration Saved",
                f"Successfully saved independent sheet coordinates ({total_updated} cells) for:\n"
                + "\n".join(f"• {s}" for s in saved_sheets)
            )
            self.accept()
