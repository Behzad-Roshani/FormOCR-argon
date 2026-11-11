# -*- coding: utf-8 -*-
"""
FormOCR Industrial Edition v2.7 — Flicker-Free Split-Viewport 3D Industrial Splash Screen.
Upgrades in v2.7:
1. Zero Flicker Architecture: Offscreen double-buffered QPixmap rendering + opaque window surface
   + single-clock frame pacing (eliminates Windows DWM translucent flicker).
2. Strict Split Layout (840x450):
   - Left Static Card (x = 22..422): Solid opaque dark slate card housing the recolored Emerald-Teal
     DARAVID logo, title ('FormOCR Suite — Industrial Edition • v2.7'), and subsystem telemetry.
   - Right 3D Viewport (x = 438..818): Dedicated clipped 3D perspective viewport with rotating isometric
     form matrix, laser scanner, and holographic core shifted cleanly to the right with zero overlap.
3. Removed '3D Vision' text from version/subtitle labels.
"""
import os
import math
import time
import base64
from typing import List, Tuple, Optional

from PySide6.QtCore import Qt, QRectF, QPointF
from PySide6.QtGui import (
    QPainter, QColor, QPen, QBrush, QLinearGradient, QRadialGradient,
    QFont, QPixmap, QImage, QPolygonF, QPainterPath
)
from PySide6.QtWidgets import QDialog, QApplication


DARAVID_LOGO_B64 = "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"


def load_daravid_logo_pixmap(target_size: int = 104) -> QPixmap:
    """Loads the recolored Emerald-Teal DARAVID logo from disk or embedded Base64 fallback."""
    disk_path = os.path.join("data", "assets", "daravid_logo.png")
    pix = QPixmap()
    if os.path.exists(disk_path):
        pix.load(disk_path)
    if pix.isNull() and DARAVID_LOGO_B64:
        raw_bytes = base64.b64decode(DARAVID_LOGO_B64)
        qimg = QImage.fromData(raw_bytes, "PNG")
        pix = QPixmap.fromImage(qimg)
    if not pix.isNull():
        return pix.scaled(target_size, target_size, Qt.KeepAspectRatio, Qt.SmoothTransformation)
    return pix


class Industrial3DSplashScreen(QDialog):
    """
    Flicker-Free Split-Viewport 3D Industrial Splash Screen (840x450).
    Left panel is a rock-solid static information card; Right panel is an isolated 3D animation viewport.
    """
    def __init__(self, duration_sec: float = 6.5):
        super().__init__()
        self.setWindowFlags(Qt.SplashScreen | Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint)
        self.setAttribute(Qt.WA_OpaquePaintEvent, True)
        self.setAttribute(Qt.WA_NoSystemBackground, True)
        self.setFixedSize(840, 450)
        self.setLayoutDirection(Qt.LeftToRight)

        self.duration_sec = max(5.0, min(10.0, float(duration_sec)))
        self.start_time = time.perf_counter()
        self.progress_pct = 0.0
        self.step_text = "Initializing Core Subsystems..."
        self.hw_text = "Detecting GPU/CPU Compute Providers..."
        self.lic_text = "Verifying RSA-2048 Cryptographic Signature..."
        self.db_text = "Mounting SQLite Template Repository..."
        self._skip_requested = False

        self.logo_pix = load_daravid_logo_pixmap(102)
        self._backbuffer = QPixmap(self.width(), self.height())

        # 3D floating particles (x, y, z, speed, phase) confined to the right 3D viewport
        self.particles: List[List[float]] = []
        for i in range(24):
            px = -0.95 + (i % 6) * 0.38
            py = -0.65 + ((i // 6) % 4) * 0.42
            pz = 0.2 + (i * 0.14) % 1.3
            spd = 0.35 + (i % 5) * 0.07
            self.particles.append([px, py, pz, spd, float(i)])

    def keyPressEvent(self, event):
        if event.key() in (Qt.Key_Escape, Qt.Key_Return, Qt.Key_Space):
            self._skip_requested = True

    def set_telemetry(self, hw_txt: str = "", lic_txt: str = "", db_txt: str = ""):
        if hw_txt:
            self.hw_text = hw_txt
        if lic_txt:
            self.lic_text = lic_txt
        if db_txt:
            self.db_text = db_txt

    def run_startup_sequence(self, callbacks: List[Tuple[float, str, Optional[callable]]]):
        """
        Single-clock double-buffered startup loop (~33 FPS) so the left card never flickers
        and the right 3D viewport animates smoothly.
        """
        executed = [False] * len(callbacks)
        while True:
            elapsed = time.perf_counter() - self.start_time
            ratio = min(1.0, elapsed / self.duration_sec)
            self.progress_pct = ratio * 100.0

            for idx, (trigger_ratio, stage_msg, fn) in enumerate(callbacks):
                if ratio >= trigger_ratio and not executed[idx]:
                    self.step_text = stage_msg
                    self._render_to_backbuffer()
                    self.repaint()
                    QApplication.processEvents()
                    if fn is not None:
                        fn()
                    executed[idx] = True

            self._render_to_backbuffer()
            self.repaint()
            QApplication.processEvents()

            if ratio >= 1.0 or (self._skip_requested and all(executed)):
                break
            time.sleep(0.028)

    def _project_3d(self, x: float, y: float, z: float, cx: float, cy: float, fov: float = 305.0) -> Tuple[float, float, float]:
        dist = 3.7 + z
        if dist < 0.2:
            dist = 0.2
        scale = fov / dist
        return cx + x * scale, cy + y * scale, scale

    def _rotate_xyz(self, x: float, y: float, z: float, ax: float, ay: float, az: float) -> Tuple[float, float, float]:
        cy, sy = math.cos(ay), math.sin(ay)
        x1, z1 = x * cy + z * sy, -x * sy + z * cy
        cx, sx = math.cos(ax), math.sin(ax)
        y2, z2 = y * cx - z1 * sx, y * sx + z1 * cx
        cz, sz = math.cos(az), math.sin(az)
        x3, y3 = x1 * cz - y2 * sz, x1 * sz + y2 * cz
        return x3, y3, z2

    def _render_to_backbuffer(self):
        t = time.perf_counter() - self.start_time
        W, H = self.width(), self.height()

        self._backbuffer.fill(QColor("#090D16"))
        painter = QPainter(self._backbuffer)
        painter.setRenderHint(QPainter.Antialiasing, True)
        painter.setRenderHint(QPainter.SmoothPixmapTransform, True)

        # 1. Solid Opaque Outer Chassis Background
        bg_grad = QLinearGradient(0, 0, W, H)
        bg_grad.setColorAt(0.0, QColor("#0B0F19"))
        bg_grad.setColorAt(0.55, QColor("#0F172A"))
        bg_grad.setColorAt(1.0, QColor("#091520"))
        painter.fillRect(0, 0, W, H, QBrush(bg_grad))

        # =====================================================================
        # 2. LEFT PANEL: SOLID OPAQUE STATIC CARD (x = 22 .. 426, ZERO FLICKER)
        # =====================================================================
        card_rect = QRectF(22, 22, 404, H - 104)
        card_path = QPainterPath()
        card_path.addRoundedRect(card_rect, 10, 10)
        painter.fillPath(card_path, QColor("#131B2E"))
        painter.setPen(QPen(QColor("#26334D"), 1.5))
        painter.drawPath(card_path)

        # Recolored Emerald-Teal DARAVID Logo Badge on sleek dark slate surface
        logo_box = QRectF(38, 38, 118, 118)
        logo_bg = QPainterPath()
        logo_bg.addRoundedRect(logo_box, 12, 12)
        painter.fillPath(logo_bg, QColor("#0B111E"))
        painter.setPen(QPen(QColor("#10B981"), 2.0))
        painter.drawPath(logo_bg)

        if not self.logo_pix.isNull():
            lx = int(logo_box.x() + (logo_box.width() - self.logo_pix.width()) / 2)
            ly = int(logo_box.y() + (logo_box.height() - self.logo_pix.height()) / 2)
            painter.drawPixmap(lx, ly, self.logo_pix)

        # Title & Industrial Edition Texts (No '3D Vision' text)
        painter.setPen(QColor("#10B981"))
        painter.setFont(QFont("Segoe UI", 9, QFont.Bold))
        painter.drawText(QRectF(170, 40, 245, 18), Qt.AlignLeft | Qt.AlignVCenter, "DARAVID INDUSTRIAL SYSTEMS")

        painter.setPen(QColor("#F8FAFC"))
        painter.setFont(QFont("Segoe UI", 21, QFont.Bold))
        painter.drawText(QRectF(170, 60, 245, 34), Qt.AlignLeft | Qt.AlignVCenter, "FormOCR Suite")

        painter.setPen(QColor("#38BDF8"))
        painter.setFont(QFont("Segoe UI", 10, QFont.Bold))
        painter.drawText(QRectF(170, 95, 245, 20), Qt.AlignLeft | Qt.AlignVCenter, "Industrial Edition • v2.7")

        painter.setPen(QColor("#94A3B8"))
        painter.setFont(QFont("Segoe UI", 8.5))
        painter.drawText(
            QRectF(170, 118, 242, 40),
            Qt.AlignLeft | Qt.AlignTop | Qt.TextWordWrap,
            "Automated Handwritten Form Digitization, Multi-Sheet Grid Calibration & Excel Injection"
        )

        # Solid Opaque Telemetry Diagnostics Box inside Left Card
        diag_rect = QRectF(38, 174, 372, 142)
        diag_path = QPainterPath()
        diag_path.addRoundedRect(diag_rect, 8, 8)
        painter.fillPath(diag_path, QColor("#0B111E"))
        painter.setPen(QPen(QColor("#1E293B"), 1.2))
        painter.drawPath(diag_path)

        painter.setFont(QFont("Segoe UI", 8.5, QFont.Bold))
        painter.setPen(QColor("#64748B"))
        painter.drawText(QRectF(50, 182, 340, 16), Qt.AlignLeft | Qt.AlignVCenter, "REAL-TIME SUBSYSTEM TELEMETRY")

        telemetry_rows = [
            ("Compute Provider", self.hw_text, "#38BDF8"),
            ("Security & License", self.lic_text, "#10B981"),
            ("Template Storage", self.db_text, "#A78BFA"),
            ("Grid Calibrator", "4-Corner Homography + Border Eraser", "#FBBF24"),
        ]
        painter.setFont(QFont("Segoe UI", 9))
        for r_i, (k_lbl, v_lbl, col_hex) in enumerate(telemetry_rows):
            ry = 204 + r_i * 26
            painter.setPen(Qt.NoPen)
            painter.setBrush(QColor(col_hex))
            painter.drawEllipse(QPointF(56, ry + 7), 3.5, 3.5)

            painter.setPen(QColor("#CBD5E1"))
            painter.drawText(QRectF(66, ry, 112, 18), Qt.AlignLeft | Qt.AlignVCenter, f"{k_lbl}:")

            painter.setPen(QColor("#F8FAFC"))
            elided = v_lbl if len(v_lbl) <= 33 else v_lbl[:31] + "..."
            painter.drawText(QRectF(180, ry, 222, 18), Qt.AlignLeft | Qt.AlignVCenter, elided)

        # =====================================================================
        # 3. RIGHT PANEL: DEDICATED 3D ANIMATION VIEWPORT (x = 440 .. 818)
        # =====================================================================
        vp_rect = QRectF(440, 22, 378, H - 104)
        vp_path = QPainterPath()
        vp_path.addRoundedRect(vp_rect, 10, 10)
        painter.fillPath(vp_path, QColor("#0B111E"))
        painter.setPen(QPen(QColor("#1E293B"), 1.5))
        painter.drawPath(vp_path)

        # Strictly clip all 3D graphics to the right viewport so they never touch the left card
        painter.save()
        painter.setClipPath(vp_path)

        cx_3d = vp_rect.center().x() + 6.0   # ~635 px (well to the right)
        cy_3d = vp_rect.center().y() - 10.0  # ~184 px

        # Ambient radial glow inside right viewport
        rad_glow = QRadialGradient(cx_3d, cy_3d, 185)
        rad_glow.setColorAt(0.0, QColor(16, 185, 129, 48))
        rad_glow.setColorAt(0.5, QColor(37, 99, 235, 30))
        rad_glow.setColorAt(1.0, QColor(11, 17, 30, 0))
        painter.fillRect(vp_rect, QBrush(rad_glow))

        # Perspective 3D Horizon Grid Floor inside right viewport
        horizon_y = vp_rect.top() + vp_rect.height() * 0.68
        vp_bottom = vp_rect.bottom()
        painter.setPen(QPen(QColor(37, 99, 235, 42), 1))
        for i in range(-8, 9):
            top_x = cx_3d + i * 20
            bot_x = cx_3d + i * 68
            painter.drawLine(QPointF(top_x, horizon_y), QPointF(bot_x, vp_bottom))

        grid_shift = (t * 0.80) % 1.0
        for j in range(1, 8):
            depth = (j + grid_shift) / 7.5
            y_line = horizon_y + (depth ** 1.65) * (vp_bottom - horizon_y)
            alpha = int(20 + depth * 55)
            painter.setPen(QPen(QColor(16, 185, 129, alpha), 1))
            painter.drawLine(QPointF(vp_rect.left(), y_line), QPointF(vp_rect.right(), y_line))

        # 3D Rotating Isometric Form Matrix & Laser Scanner
        ax = 0.50 + 0.07 * math.sin(t * 1.05)
        ay = -0.42 + 0.28 * math.sin(t * 0.72)
        az = 0.10 * math.cos(t * 0.55)

        sheet_w, sheet_h = 0.96, 1.22
        corners_3d = [
            (-sheet_w, -sheet_h, 0.0),
            ( sheet_w, -sheet_h, 0.0),
            ( sheet_w,  sheet_h, 0.0),
            (-sheet_w,  sheet_h, 0.0),
        ]
        proj_corners = []
        for x, y, z in corners_3d:
            rx, ry, rz = self._rotate_xyz(x, y, z, ax, ay, az)
            px, py, _ = self._project_3d(rx, ry, rz, cx_3d, cy_3d)
            proj_corners.append(QPointF(px, py))

        # Elevated 3D shadow plane behind sheet
        back_corners = []
        for x, y, z in corners_3d:
            rx, ry, rz = self._rotate_xyz(x, y, z + 0.18, ax, ay, az)
            px, py, _ = self._project_3d(rx, ry, rz, cx_3d, cy_3d)
            back_corners.append(QPointF(px, py))
        painter.setPen(QPen(QColor(16, 185, 129, 85), 1.1, Qt.DashLine))
        painter.setBrush(Qt.NoBrush)
        painter.drawPolygon(QPolygonF(back_corners))
        for p_front, p_back in zip(proj_corners, back_corners):
            painter.drawLine(p_front, p_back)

        # Main 3D Form Plane
        sheet_poly = QPolygonF(proj_corners)
        painter.setPen(QPen(QColor(56, 189, 248, 200), 2.0))
        painter.setBrush(QColor(15, 23, 42, 185))
        painter.drawPolygon(sheet_poly)

        # 3D Table Grid Lines on Sheet
        painter.setPen(QPen(QColor(148, 163, 184, 80), 1.0))
        for col_i in range(1, 6):
            u = -sheet_w + 0.14 + (col_i / 6.0) * (2 * sheet_w - 0.28)
            p1 = self._project_3d(*self._rotate_xyz(u, -sheet_h + 0.20, 0.0, ax, ay, az), cx_3d, cy_3d)
            p2 = self._project_3d(*self._rotate_xyz(u,  sheet_h - 0.14, 0.0, ax, ay, az), cx_3d, cy_3d)
            painter.drawLine(QPointF(p1[0], p1[1]), QPointF(p2[0], p2[1]))

        for row_j in range(1, 9):
            v = -sheet_h + 0.20 + (row_j / 9.0) * (2 * sheet_h - 0.34)
            p1 = self._project_3d(*self._rotate_xyz(-sheet_w + 0.14, v, 0.0, ax, ay, az), cx_3d, cy_3d)
            p2 = self._project_3d(*self._rotate_xyz( sheet_w - 0.14, v, 0.0, ax, ay, az), cx_3d, cy_3d)
            painter.drawLine(QPointF(p1[0], p1[1]), QPointF(p2[0], p2[1]))

        # 4 Fiducial Corner Anchors
        fid_offsets = [
            (-sheet_w + 0.11, -sheet_h + 0.11),
            ( sheet_w - 0.11, -sheet_h + 0.11),
            ( sheet_w - 0.11,  sheet_h - 0.11),
            (-sheet_w + 0.11,  sheet_h - 0.11),
        ]
        painter.setPen(QPen(QColor("#10B981"), 1.8))
        painter.setBrush(QColor(16, 185, 129, 190))
        for fx, fy in fid_offsets:
            rx, ry, rz = self._rotate_xyz(fx, fy, -0.02, ax, ay, az)
            px, py, _ = self._project_3d(rx, ry, rz, cx_3d, cy_3d)
            painter.drawRect(QRectF(px - 4.0, py - 4.0, 8, 8))

        # Sweeping 3D Laser OCR Scan Line
        scan_phase = math.sin(t * 2.0)
        scan_y = scan_phase * (sheet_h - 0.16)
        lp1 = self._project_3d(*self._rotate_xyz(-sheet_w - 0.05, scan_y, -0.04, ax, ay, az), cx_3d, cy_3d)
        lp2 = self._project_3d(*self._rotate_xyz( sheet_w + 0.05, scan_y, -0.04, ax, ay, az), cx_3d, cy_3d)

        painter.setPen(QPen(QColor(16, 185, 129, 95), 7.0, Qt.SolidLine, Qt.RoundCap))
        painter.drawLine(QPointF(lp1[0], lp1[1]), QPointF(lp2[0], lp2[1]))
        painter.setPen(QPen(QColor("#6EE7B7"), 2.2, Qt.SolidLine, Qt.RoundCap))
        painter.drawLine(QPointF(lp1[0], lp1[1]), QPointF(lp2[0], lp2[1]))

        # 3D Floating Holographic Cube above Sheet
        cube_s = 0.30
        cube_pts = []
        for cz_i in (-1, 1):
            for cy_i in (-1, 1):
                for cx_i in (-1, 1):
                    rx, ry, rz = self._rotate_xyz(
                        cx_i * cube_s, cy_i * cube_s, cz_i * cube_s,
                        t * 1.3, -t * 1.0, t * 0.65
                    )
                    px, py, _ = self._project_3d(rx, ry - 0.04, rz - 0.52, cx_3d, cy_3d)
                    cube_pts.append(QPointF(px, py))

        cube_edges = [
            (0, 1), (1, 3), (3, 2), (2, 0),
            (4, 5), (5, 7), (7, 6), (6, 4),
            (0, 4), (1, 5), (2, 6), (3, 7)
        ]
        painter.setPen(QPen(QColor(56, 189, 248, 175), 1.4))
        for i1, i2 in cube_edges:
            painter.drawLine(cube_pts[i1], cube_pts[i2])

        # Rising 3D Data Nodes
        for p in self.particles:
            px_3d, py_3d, pz_3d, spd, ph = p
            z_cur = -((t * spd + ph) % 1.25)
            rx, ry, rz = self._rotate_xyz(px_3d * 0.72, py_3d * 0.80, z_cur, ax, ay, az)
            sx, sy, sc = self._project_3d(rx, ry, rz, cx_3d, cy_3d)
            alpha = int(max(0, min(210, (1.25 + z_cur) * 180)))
            r_dot = max(1.6, min(3.8, sc * 0.028))
            painter.setPen(Qt.NoPen)
            painter.setBrush(QColor(16, 185, 129, alpha))
            painter.drawEllipse(QPointF(sx, sy), r_dot, r_dot)

        painter.restore()

        # =====================================================================
        # 4. BOTTOM FULL-WIDTH PROGRESS BAR & STATUS FOOTER
        # =====================================================================
        bar_y = H - 62
        painter.setFont(QFont("Segoe UI", 9.5, QFont.Bold))
        painter.setPen(QColor("#E2E8F0"))
        painter.drawText(QRectF(24, bar_y, 620, 20), Qt.AlignLeft | Qt.AlignVCenter, self.step_text)

        painter.setPen(QColor("#10B981"))
        painter.drawText(QRectF(W - 140, bar_y, 116, 20), Qt.AlignRight | Qt.AlignVCenter, f"{int(self.progress_pct)}%")

        track_rect = QRectF(24, bar_y + 24, W - 48, 12)
        track_path = QPainterPath()
        track_path.addRoundedRect(track_rect, 6, 6)
        painter.fillPath(track_path, QColor("#1E293B"))

        fill_w = max(12.0, track_rect.width() * (self.progress_pct / 100.0))
        fill_rect = QRectF(track_rect.x(), track_rect.y(), fill_w, track_rect.height())
        fill_path = QPainterPath()
        fill_path.addRoundedRect(fill_rect, 6, 6)
        prog_grad = QLinearGradient(fill_rect.left(), 0, fill_rect.right(), 0)
        prog_grad.setColorAt(0.0, QColor("#2563EB"))
        prog_grad.setColorAt(0.55, QColor("#06B6D4"))
        prog_grad.setColorAt(1.0, QColor("#10B981"))
        painter.fillPath(fill_path, QBrush(prog_grad))

        # Outer Frame Border
        border_grad = QLinearGradient(0, 0, W, H)
        border_grad.setColorAt(0.0, QColor("#10B981"))
        border_grad.setColorAt(0.5, QColor("#2563EB"))
        border_grad.setColorAt(1.0, QColor("#10B981"))
        painter.setPen(QPen(QBrush(border_grad), 2.0))
        painter.setBrush(Qt.NoBrush)
        painter.drawRect(QRectF(1, 1, W - 2, H - 2))
        painter.end()

    def paintEvent(self, event):
        if self._backbuffer.isNull():
            self._render_to_backbuffer()
        painter = QPainter(self)
        painter.drawPixmap(0, 0, self._backbuffer)
        painter.end()
