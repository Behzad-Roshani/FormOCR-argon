# -*- coding: utf-8 -*-
"""
Computer Vision & Two-Stage Geometric Calibration Pipeline (OpenCV).
- Stage 1: Quadrant-aware local adaptive thresholding for 4-corner fiducial detection (immune to mobile shadows).
- Stage 2: Morphological Table Outer-Grid Contour Snap (eliminates paper curl & lens distortion).
- Supports both Portrait (2100x2970) and Landscape (2970x2100) sheets.
- Smart Grid-Border Line Subtraction inside sliced cells so cell borders never trigger false ink.
"""
import os
from typing import Dict, Any, List, Tuple, Optional
import numpy as np
import cv2
from PIL import Image, ImageOps

REF_W_PX = 2100
REF_H_PX = 2970

IDEAL_FIDUCIAL_CENTERS = np.array([
    [100.0, 100.0],
    [REF_W_PX - 100.0, 100.0],
    [100.0, REF_H_PX - 100.0],
    [REF_W_PX - 100.0, REF_H_PX - 100.0]
], dtype=np.float32)


def get_reference_geometry(orientation: str = "portrait") -> Tuple[int, int, np.ndarray, np.ndarray]:
    if str(orientation).lower().startswith("land"):
        w_px, h_px = 2970, 2100
        t_dst = np.array([
            [160.0, 360.0],
            [2810.0, 360.0],
            [160.0, 1940.0],
            [2810.0, 1940.0]
        ], dtype=np.float32)
    else:
        w_px, h_px = 2100, 2970
        t_dst = np.array([
            [160.0, 380.0],
            [1940.0, 380.0],
            [160.0, 2770.0],
            [1940.0, 2770.0]
        ], dtype=np.float32)

    f_dst = np.array([
        [100.0, 100.0],
        [w_px - 100.0, 100.0],
        [100.0, h_px - 100.0],
        [w_px - 100.0, h_px - 100.0]
    ], dtype=np.float32)
    return w_px, h_px, f_dst, t_dst


def load_image_unicode(filepath: str) -> Optional[np.ndarray]:
    if not os.path.exists(filepath):
        return None
    try:
        pil_img = Image.open(filepath)
        pil_img = ImageOps.exif_transpose(pil_img)
        rgb = np.array(pil_img.convert("RGB"))
        return cv2.cvtColor(rgb, cv2.COLOR_RGB2BGR)
    except Exception:
        try:
            raw = np.fromfile(filepath, dtype=np.uint8)
            return cv2.imdecode(raw, cv2.IMREAD_COLOR)
        except Exception:
            return None


def rotate_image_90(bgr_img: np.ndarray, clockwise: bool = True) -> np.ndarray:
    code = cv2.ROTATE_90_CLOCKWISE if clockwise else cv2.ROTATE_90_COUNTERCLOCKWISE
    return cv2.rotate(bgr_img, code)


class VisionPipeline:
    @staticmethod
    def detect_qr_payload(bgr_img: np.ndarray) -> Optional[Dict[str, Any]]:
        detector = cv2.QRCodeDetector()
        h, w = bgr_img.shape[:2]
        top_roi = bgr_img[0:int(h * 0.35), int(w * 0.20):int(w * 0.80)]
        candidates = [top_roi, bgr_img[0:int(h * 0.35), 0:w], bgr_img]
        for cand in candidates:
            if cand.size == 0:
                continue
            gray = cv2.cvtColor(cand, cv2.COLOR_BGR2GRAY)
            # Try raw grayscale, upscaled 2x, Otsu, and Adaptive threshold
            upscaled = cv2.resize(gray, None, fx=2.0, fy=2.0, interpolation=cv2.INTER_CUBIC)
            _, otsu = cv2.threshold(gray, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
            _, otsu_up = cv2.threshold(upscaled, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
            for test_im in [gray, otsu, upscaled, otsu_up]:
                try:
                    data, _, _ = detector.detectAndDecode(test_im)
                    if data and data.startswith("FOCR|"):
                        parts = data.strip().split("|")
                        if len(parts) >= 5:
                            return {
                                "raw": data.strip(),
                                "template_id": parts[1],
                                "version": int(parts[2]) if parts[2].isdigit() else 1,
                                "page_index": int(parts[3]) if parts[3].isdigit() else 1,
                                "total_pages": int(parts[4]) if parts[4].isdigit() else 1
                            }
                except Exception:
                    continue
        return None

    @staticmethod
    def find_fiducial_corners(bgr_img: np.ndarray) -> Optional[np.ndarray]:
        """
        Finds the 4 solid black 6x6mm square fiducial markers using local adaptive thresholding
        so shadows on mobile photos never merge or obscure a corner marker.
        """
        gray = cv2.cvtColor(bgr_img, cv2.COLOR_BGR2GRAY)
        h, w = gray.shape[:2]
        blur = cv2.GaussianBlur(gray, (5, 5), 0)

        # Combine Adaptive Mean Thresholding (shadow-proof) with Otsu fallback
        th_adapt = cv2.adaptiveThreshold(blur, 255, cv2.ADAPTIVE_THRESH_MEAN_C, cv2.THRESH_BINARY_INV, 51, 30)
        _, th_otsu = cv2.threshold(blur, 0, 255, cv2.THRESH_BINARY_INV + cv2.THRESH_OTSU)

        min_area = (w * h) * 0.00008
        max_area = (w * h) * 0.015

        candidates = []
        for thresh in [th_adapt, th_otsu]:
            contours, _ = cv2.findContours(thresh, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
            for cnt in contours:
                area = cv2.contourArea(cnt)
                if not (min_area <= area <= max_area):
                    continue
                x, y, cw, ch = cv2.boundingRect(cnt)
                aspect = float(cw) / max(float(ch), 1.0)
                extent = area / max(float(cw * ch), 1.0)
                hull_area = max(cv2.contourArea(cv2.convexHull(cnt)), 1.0)
                solidity = area / hull_area
                if 0.65 <= aspect <= 1.40 and extent >= 0.68 and solidity >= 0.82:
                    M = cv2.moments(cnt)
                    if M["m00"] > 0:
                        cx = float(M["m10"] / M["m00"])
                        cy = float(M["m01"] / M["m00"])
                        candidates.append((cx, cy, area))

        if len(candidates) < 4:
            return None

        corner_targets = [
            (0.0, 0.0),
            (float(w), 0.0),
            (0.0, float(h)),
            (float(w), float(h))
        ]
        selected = []
        for tx, ty in corner_targets:
            # Restrict search to the respective corner quadrant (within 32% of image width/height)
            quad = [c for c in candidates if abs(c[0] - tx) < w * 0.32 and abs(c[1] - ty) < h * 0.32]
            pool = quad if quad else candidates
            best_pt = min(pool, key=lambda c: (c[0] - tx) ** 2 + (c[1] - ty) ** 2)
            selected.append([best_pt[0], best_pt[1]])

        pts = np.array(selected, dtype=np.float32)
        if len({(round(p[0], 1), round(p[1], 1)) for p in pts}) < 4:
            return None
        return pts

    @staticmethod
    def calibrate_and_warp(bgr_img: np.ndarray, orientation: str = "portrait") -> Tuple[np.ndarray, bool]:
        """
        Two-Stage Sub-Pixel Geometric Calibration:
        - Stage 1: 4-Corner Fiducial Homography to reference sheet space.
        - Stage 2: Outer Table Grid Contour Snap to eliminate paper curvature & printer margin drift.
        """
        ref_w, ref_h, f_dst, t_dst = get_reference_geometry(orientation)
        src_pts = VisionPipeline.find_fiducial_corners(bgr_img)
        is_cal = False

        if src_pts is not None:
            H1 = cv2.getPerspectiveTransform(src_pts, f_dst)
            warped = cv2.warpPerspective(bgr_img, H1, (ref_w, ref_h), flags=cv2.INTER_CUBIC)
            is_cal = True
        else:
            warped = cv2.resize(bgr_img, (ref_w, ref_h), interpolation=cv2.INTER_CUBIC)

        # Stage 2: Detect actual outer table grid border and snap its 4 corners to exact t_dst
        try:
            w_gray = cv2.cvtColor(warped, cv2.COLOR_BGR2GRAY)
            w_th = cv2.adaptiveThreshold(w_gray, 255, cv2.ADAPTIVE_THRESH_GAUSSIAN_C, cv2.THRESH_BINARY_INV, 25, 8)
            hk = cv2.getStructuringElement(cv2.MORPH_RECT, (60, 1))
            vk = cv2.getStructuringElement(cv2.MORPH_RECT, (1, 60))
            grid_lines = cv2.bitwise_or(
                cv2.morphologyEx(w_th, cv2.MORPH_OPEN, hk),
                cv2.morphologyEx(w_th, cv2.MORPH_OPEN, vk)
            )
            grid_lines = cv2.dilate(grid_lines, np.ones((3, 3), np.uint8), iterations=1)
            roi_mask = np.zeros_like(grid_lines)
            y_min_roi = int(t_dst[0][1] - 70)
            y_max_roi = int(t_dst[2][1] + 70)
            x_min_roi = int(t_dst[0][0] - 60)
            x_max_roi = int(t_dst[1][0] + 60)
            roi_mask[y_min_roi:y_max_roi, x_min_roi:x_max_roi] = grid_lines[y_min_roi:y_max_roi, x_min_roi:x_max_roi]

            cnts_g, _ = cv2.findContours(roi_mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
            if cnts_g:
                largest = max(cnts_g, key=cv2.contourArea)
                if cv2.contourArea(largest) > (ref_w * ref_h * 0.30):
                    pts = largest.reshape(-1, 2).astype(np.float32)
                    tl = pts[np.argmin(pts[:, 0] + pts[:, 1])]
                    tr = pts[np.argmax(pts[:, 0] - pts[:, 1])]
                    bl = pts[np.argmin(pts[:, 0] - pts[:, 1])]
                    br = pts[np.argmax(pts[:, 0] + pts[:, 1])]
                    table_src = np.array([tl, tr, bl, br], dtype=np.float32)
                    # Sanity check: ensure detected table corners are within 65px of expected table box
                    max_drift = np.max(np.abs(table_src - t_dst))
                    if max_drift < 65.0:
                        H2 = cv2.getPerspectiveTransform(table_src, t_dst)
                        warped = cv2.warpPerspective(warped, H2, (ref_w, ref_h), flags=cv2.INTER_CUBIC)
                        is_cal = True
        except Exception:
            pass

        return warped, is_cal

    @staticmethod
    def slice_and_evaluate_cell(
        warped_bgr: np.ndarray,
        norm_x: float,
        norm_y: float,
        norm_w: float,
        norm_h: float,
        empty_ink_threshold: float = 0.012
    ) -> Dict[str, Any]:
        """
        Slices a single cell from the calibrated sheet image, removes printed border lines
        using morphological line subtraction, and calculates handwriting ink density.
        """
        h, w = warped_bgr.shape[:2]
        x1 = max(0, min(int(round(norm_x * w)), w - 2))
        y1 = max(0, min(int(round(norm_y * h)), h - 2))
        cw = int(round(norm_w * w))
        ch = int(round(norm_h * h))
        x2 = max(x1 + 2, min(x1 + cw, w))
        y2 = max(y1 + 2, min(y1 + ch, h))

        cell_crop = warped_bgr[y1:y2, x1:x2].copy()
        ch_c, cw_c = cell_crop.shape[:2]

        gray = cv2.cvtColor(cell_crop, cv2.COLOR_BGR2GRAY)
        binary = cv2.adaptiveThreshold(
            gray, 255, cv2.ADAPTIVE_THRESH_GAUSSIAN_C, cv2.THRESH_BINARY_INV, 21, 10
        )

        # 1. Clear outer border frame where grid lines sit
        mx = max(5, int(cw_c * 0.06))
        my = max(5, int(ch_c * 0.08))
        binary[:my, :] = 0
        binary[ch_c - my:, :] = 0
        binary[:, :mx] = 0
        binary[:, cw_c - mx:, ] = 0

        # 2. Subtract any long horizontal/vertical grid line remnants near cell borders
        hk = cv2.getStructuringElement(cv2.MORPH_RECT, (max(25, int(cw_c * 0.45)), 1))
        vk = cv2.getStructuringElement(cv2.MORPH_RECT, (1, max(25, int(ch_c * 0.55))))
        h_lines = cv2.morphologyEx(binary, cv2.MORPH_OPEN, hk)
        v_lines = cv2.morphologyEx(binary, cv2.MORPH_OPEN, vk)
        line_mask = np.zeros_like(binary)
        by_m = int(ch_c * 0.22)
        bx_m = int(cw_c * 0.18)
        line_mask[:by_m, :] |= h_lines[:by_m, :]
        line_mask[ch_c - by_m:, :] |= h_lines[ch_c - by_m:, :]
        line_mask[:, :bx_m] |= v_lines[:, :bx_m]
        line_mask[:, cw_c - bx_m:] |= v_lines[:, cw_c - bx_m:]
        line_mask = cv2.dilate(line_mask, np.ones((3, 3), np.uint8), iterations=1)
        binary = cv2.bitwise_and(binary, cv2.bitwise_not(line_mask))

        # 3. Filter speckle noise and thin edge fragments
        num_l, labels, stats, _ = cv2.connectedComponentsWithStats(binary, connectivity=8)
        cleaned = np.zeros_like(binary)
        for i in range(1, num_l):
            bx, by, bw, bh, area = stats[i]
            if area < 9:
                continue
            if (bx <= mx + 2 or bx + bw >= cw_c - mx - 2) and bw <= 6:
                continue
            if (by <= my + 2 or by + bh >= ch_c - my - 2) and bh <= 5:
                continue
            cleaned[labels == i] = 255

        # Crop inner region for clean display & OCR
        inner_cleaned = cleaned[my:ch_c - my, mx:cw_c - mx] if (cw_c > 2 * mx + 4 and ch_c > 2 * my + 4) else cleaned
        total_px = max(1, inner_cleaned.size)
        ink_px = int(np.count_nonzero(inner_cleaned))
        ink_density = float(ink_px) / float(total_px)
        is_empty = ink_density < empty_ink_threshold

        return {
            "crop_bgr": cell_crop,
            "inner_binary": inner_cleaned,
            "ink_density": round(ink_density, 4),
            "is_empty": is_empty,
            "bbox_px": (x1, y1, x2 - x1, y2 - y1)
        }
