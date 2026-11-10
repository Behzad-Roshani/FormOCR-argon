# -*- coding: utf-8 -*-
"""
Synthetic Handwritten Scan Simulator for FormOCR Industrial Edition.
Renders an exact 2100x2970 form image with:
- Top-Center QR Code (`FOCR|T01|1|1|2`)
- 4 Corner 6x6mm Solid Black Fiducial Squares
- Full RTL/LTR Excel Table grid & headers
- Realistic simulated handwritten Persian/English numbers inside selected data cells
- Optional slight camera perspective tilt & lighting shading so the operator can test
  4-point homography calibration, QR auto-identification, and 3-tier verification (Green/Yellow/Red) immediately!
"""
import os
import random
from typing import Dict, Any, List
import numpy as np
import cv2
from PIL import Image, ImageDraw, ImageFont
from formocr.utils.qr_helper import render_qr_bgr

from formocr.core.vision_pipeline import REF_W_PX, REF_H_PX, IDEAL_FIDUCIAL_CENTERS


def _get_pil_font(size: int) -> ImageFont.FreeTypeFont:
    candidates = [
        "C:/Windows/Fonts/tahoma.ttf",
        "C:/Windows/Fonts/arial.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
        "/usr/share/fonts/truetype/freefont/FreeSans.ttf",
    ]
    for p in candidates:
        if os.path.exists(p):
            try:
                return ImageFont.truetype(p, size)
            except Exception:
                continue
    return ImageFont.load_default()


class SampleScanGenerator:
    @staticmethod
    def generate_synthetic_scan(
        output_img_path: str,
        template_id: str,
        version: int,
        page_info: Dict[str, Any],
        page_fields: List[Dict[str, Any]],
        total_pages: int = 2,
        apply_camera_tilt: bool = True
    ) -> str:
        os.makedirs(os.path.dirname(os.path.abspath(output_img_path)), exist_ok=True)
        # Create white A4 canvas at 10px/mm (2100 x 2970)
        canvas_bgr = np.full((REF_H_PX, REF_W_PX, 3), 252, dtype=np.uint8)

        # 1. Draw 4 Solid Black Fiducial Squares (60x60 px centered at (100,100), (2000,100), (100,2870), (2000,2870))
        for cx, cy in IDEAL_FIDUCIAL_CENTERS:
            x1, y1 = int(cx - 30), int(cy - 30)
            x2, y2 = int(cx + 30), int(cy + 30)
            cv2.rectangle(canvas_bgr, (x1, y1), (x2, y2), (0, 0, 0), -1)

        # 2. Generate and paste Top-Center QR Code (`FOCR|T01|1|1|2`)
        page_idx = page_info["page_index"]
        qr_payload = f"FOCR|{template_id}|{version}|{page_idx}|{total_pages}"
        qr_np = render_qr_bgr(qr_payload, 200)
        qx = (REF_W_PX // 2) - 100
        qy = 70
        canvas_bgr[qy:qy + 200, qx:qx + 200] = qr_np

        # 3. Draw Table Grid & Headers using PIL for clean Unicode text
        pil_img = Image.fromarray(cv2.cvtColor(canvas_bgr, cv2.COLOR_BGR2RGB))
        draw = ImageDraw.Draw(pil_img)
        font_hdr = _get_pil_font(22)
        font_hand = _get_pil_font(28)

        meta = page_info.get("layout_meta", {})
        is_rtl = meta.get("is_rtl", True)
        max_r = meta.get("max_row", 28)
        max_c = meta.get("max_col", 11)
        col_weights = meta.get("col_weights", [10.0] * max_c)
        row_weights = meta.get("row_weights", [20.0] * max_r)
        merged_ranges = meta.get("merged_ranges", [])
        static_cells = meta.get("static_cells", [])
        t_left, t_top, t_right, t_bottom = meta.get("table_box_mm", [16.0, 38.0, 194.0, 277.0])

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

        for r in range(1, max_r + 1):
            for col in range(1, max_c + 1):
                m_info = merged_lookup.get((r, col))
                if m_info and (r != m_info[0] or col != m_info[1]):
                    continue
                end_r = m_info[2] if m_info else r
                end_c = m_info[3] if m_info else col

                xs = [col_mm_bounds[sc][0] for sc in range(col, end_c + 1)]
                ws_mm = sum(col_mm_bounds[sc][1] for sc in range(col, end_c + 1))
                x_px = int(round(min(xs) * 10.0))
                w_px = int(round(ws_mm * 10.0))

                ys = [row_mm_bounds[sr][0] for sr in range(r, end_r + 1)]
                hs_mm = sum(row_mm_bounds[sr][1] for sr in range(r, end_r + 1))
                y_px = int(round(min(ys) * 10.0))
                h_px = int(round(hs_mm * 10.0))

                if (r, col) in static_lookup:
                    draw.rectangle([x_px, y_px, x_px + w_px, y_px + h_px], fill=(238, 242, 246), outline=(60, 70, 85), width=2)
                    txt = static_lookup[(r, col)]
                    draw.text((x_px + 12, y_px + max(4, (h_px - 24) // 2)), txt, fill=(15, 23, 42), font=font_hdr)
                else:
                    draw.rectangle([x_px, y_px, x_px + w_px, y_px + h_px], fill=(252, 252, 252), outline=(120, 130, 145), width=2)

        # 4. Write realistic simulated handwritten numbers in the first 10 data rows!
        # Include valid values (Green), an out-of-range value like pH=16.5 (Red) so user sees Red alert in action,
        # and leave remaining rows completely empty to demonstrate Empty Cell Preservation!
        sample_rows_data = [
            # Row 5: Normal values
            {1: "1402/08/01", 2: "08:00", 3: "10.5", 4: "450", 5: "24.2", 6: "10.8", 7: "460", 8: "24.5", 9: "10.2", 10: "440", 11: "24.0"},
            # Row 6: Persian numerals mix
            {1: "1402/08/01", 2: "10:00", 3: "۱۱.۲", 4: "۴۵۵", 5: "۲۵.۰", 6: "۱۰.۹", 7: "۴۶۵", 8: "۲۴.۸", 9: "۱۰.۴", 10: "۴۴۵", 11: "۲۴.۱"},
            # Row 7: Contains an out-of-bounds pH (16.8 > 14.0 -> RED alert in review grid!)
            {1: "1402/08/01", 2: "12:00", 3: "16.8", 4: "470", 5: "25.4", 6: "11.1", 7: "480", 8: "25.1", 9: "10.6", 10: "450", 11: "24.7"},
            # Row 8: Normal values
            {1: "1402/08/01", 2: "14:00", 3: "10.7", 4: "462", 5: "26.1", 6: "10.5", 7: "472", 8: "25.9", 9: "10.1", 10: "438", 11: "25.3"},
            # Row 9: Partially filled row (some empty cells)
            {1: "1402/08/01", 2: "16:00", 3: "9.8", 4: "450", 5: "25.0", 6: "", 7: "", 8: "", 9: "10.0", 10: "440", 11: "24.5"},
        ]

        # Group fields by (row_index, col_index)
        field_map = {(f["row_index"], f["col_index"]): f for f in page_fields}
        # Find minimum data row_index
        data_rows = sorted({f["row_index"] for f in page_fields})

        for idx, row_num in enumerate(data_rows[:len(sample_rows_data)]):
            row_vals = sample_rows_data[idx]
            for c_idx, val_str in row_vals.items():
                if not val_str:
                    continue
                f_info = field_map.get((row_num, c_idx))
                if not f_info:
                    continue
                fx = int(round(f_info["norm_x"] * REF_W_PX))
                fy = int(round(f_info["norm_y"] * REF_H_PX))
                fw = int(round(f_info["norm_w"] * REF_W_PX))
                fh = int(round(f_info["norm_h"] * REF_H_PX))

                # Center the handwritten text inside the cell with tiny human jitter
                jx = random.randint(-2, 2)
                jy = random.randint(-2, 2)
                tx = fx + max(10, (fw - len(val_str) * 16) // 2) + jx
                ty = fy + max(8, (fh - 30) // 2) + jy
                draw.text((tx, ty), val_str, fill=(20, 35, 110), font=font_hand)

        final_bgr = cv2.cvtColor(np.array(pil_img), cv2.COLOR_RGB2BGR)

        # 5. Optional: Apply subtle realistic camera perspective warp so VisionPipeline's 4-point Homography
        # demonstrates real geometric deskewing!
        if apply_camera_tilt:
            pad = 80
            padded = cv2.copyMakeBorder(final_bgr, pad, pad, pad, pad, cv2.BORDER_CONSTANT, value=(215, 218, 222))
            ph, pw = padded.shape[:2]
            src = np.float32([[0, 0], [pw, 0], [0, ph], [pw, ph]])
            dst = np.float32([
                [25, 18],
                [pw - 15, 32],
                [12, ph - 22],
                [pw - 28, ph - 14]
            ])
            M = cv2.getPerspectiveTransform(src, dst)
            final_bgr = cv2.warpPerspective(padded, M, (pw, ph), borderValue=(215, 218, 222))

        # Encode using imencode + tofile to support Persian paths on Windows
        ext = os.path.splitext(output_img_path)[1] or ".png"
        ok, buf = cv2.imencode(ext, final_bgr)
        if ok:
            buf.tofile(output_img_path)
        return output_img_path
