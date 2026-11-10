# -*- coding: utf-8 -*-
"""
Offline Handwritten Numeric OCR Engine & Hardware Provider Selector (v2.2).
- Dynamic hardware selection: DirectML -> CUDA -> CPU.
- Supports custom ONNX models (`models/handwritten_ocr.onnx`).
- Enhanced Structural + Multi-Font Glyph Ensemble Matcher with Column-Context Awareness:
  * Date columns (`تاریخ`): Recognizes bottom commas/slashes `,` or `/` as date separators `/`.
  * Time columns (`ساعت`): Merges vertically stacked dots into colon `:`.
  * Numeric columns (`PH`, `دما`, `حجم`, `غلظت`): Recognizes digits (Persian & English), decimal point `.`, and minus `-`.
"""
import os
from typing import Dict, Any, Tuple, List, Optional
import numpy as np
import cv2
from PIL import Image, ImageDraw, ImageFont

from formocr.utils.persian_text import normalize_numeric_string


class HardwareAccelerator:
    @staticmethod
    def detect_best_provider() -> Tuple[str, List[str]]:
        try:
            import onnxruntime as ort
            available = ort.get_available_providers()
            if "DmlExecutionProvider" in available:
                return ("DirectML GPU (DmlExecutionProvider)", ["DmlExecutionProvider", "CPUExecutionProvider"])
            if "CUDAExecutionProvider" in available:
                return ("NVIDIA CUDA GPU (CUDAExecutionProvider)", ["CUDAExecutionProvider", "CPUExecutionProvider"])
            return ("Multi-Core CPU (CPUExecutionProvider)", ["CPUExecutionProvider"])
        except Exception:
            return ("Multi-Core CPU (Native OpenCV/NumPy Engine)", ["CPUExecutionProvider"])


class HandwrittenOCREngine:
    def __init__(self, onnx_model_path: str = "models/handwritten_ocr.onnx"):
        self.onnx_model_path = onnx_model_path
        self.provider_label, self.providers = HardwareAccelerator.detect_best_provider()
        self.ort_session = None
        self.charset = "0123456789۰۱۲۳۴۵۶۷۸۹.-/:"
        self._load_onnx_if_available()
        self.glyph_bank = self._build_reference_glyph_bank()

    def _load_onnx_if_available(self):
        if os.path.exists(self.onnx_model_path):
            try:
                import onnxruntime as ort
                self.ort_session = ort.InferenceSession(self.onnx_model_path, providers=self.providers)
            except Exception:
                self.ort_session = None

    def _build_reference_glyph_bank(self) -> Dict[str, List[np.ndarray]]:
        bank: Dict[str, List[np.ndarray]] = {}
        chars = list("0123456789۰۱۲۳۴۵۶۷۸۹")
        font_paths = [
            "C:/Windows/Fonts/tahoma.ttf",
            "C:/Windows/Fonts/arial.ttf",
            "C:/Windows/Fonts/segoeui.ttf",
            "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
            "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
            "/usr/share/fonts/truetype/freefont/FreeSans.ttf",
        ]
        valid_fonts = [p for p in font_paths if os.path.exists(p)]

        for ch in chars:
            bank[ch] = []
            for fp in valid_fonts[:3]:
                for sz in [26, 30]:
                    try:
                        fnt = ImageFont.truetype(fp, sz)
                        img = Image.new("L", (48, 48), 0)
                        drw = ImageDraw.Draw(img)
                        drw.text((8, 4), ch, fill=255, font=fnt)
                        arr = np.array(img, dtype=np.uint8)
                        norm = self._normalize_char_patch(arr)
                        if norm is not None:
                            bank[ch].append(norm)
                            dil = cv2.dilate(norm, np.ones((2, 2), np.uint8), iterations=1)
                            bank[ch].append(dil)
                    except Exception:
                        continue
            if ch.isascii() and ch.isdigit():
                for font_face in [cv2.FONT_HERSHEY_SIMPLEX, cv2.FONT_HERSHEY_DUPLEX, cv2.FONT_HERSHEY_PLAIN]:
                    for thickness in [1, 2, 3]:
                        canvas_img = np.zeros((48, 48), dtype=np.uint8)
                        scale = 1.8 if font_face == cv2.FONT_HERSHEY_PLAIN else 1.0
                        cv2.putText(canvas_img, ch, (8, 36), font_face, scale, 255, thickness, cv2.LINE_AA)
                        norm = self._normalize_char_patch(canvas_img)
                        if norm is not None:
                            bank[ch].append(norm)
        return bank

    @staticmethod
    def _normalize_char_patch(binary_img: np.ndarray) -> Optional[np.ndarray]:
        coords = cv2.findNonZero(binary_img)
        if coords is None:
            return None
        x, y, w, h = cv2.boundingRect(coords)
        if w < 1 or h < 2:
            return None
        crop = binary_img[y:y + h, x:x + w]
        target = 28
        scale = min((target - 4) / float(max(w, 1)), (target - 4) / float(max(h, 1)))
        nw = max(2, int(round(w * scale)))
        nh = max(2, int(round(h * scale)))
        resized = cv2.resize(crop, (nw, nh), interpolation=cv2.INTER_AREA)
        out = np.zeros((target, target), dtype=np.uint8)
        ox = (target - nw) // 2
        oy = (target - nh) // 2
        out[oy:oy + nh, ox:ox + nw] = resized
        _, out = cv2.threshold(out, 64, 255, cv2.THRESH_BINARY)
        return out

    def recognize_cell(
        self,
        inner_binary: np.ndarray,
        crop_bgr: Optional[np.ndarray] = None,
        column_name: str = ""
    ) -> Tuple[str, float]:
        if self.ort_session is not None:
            try:
                inp_name = self.ort_session.get_inputs()[0].name
                resized = cv2.resize(inner_binary, (128, 32), interpolation=cv2.INTER_LINEAR)
                tensor = (resized.astype(np.float32) / 255.0)[np.newaxis, np.newaxis, :, :]
                preds = self.ort_session.run(None, {inp_name: tensor})[0]
                text_out, conf = self._decode_ctc(preds)
                if text_out:
                    return normalize_numeric_string(text_out), float(conf)
            except Exception:
                pass

        col_upper = (column_name or "").upper()
        is_date_col = ("تاریخ" in col_upper) or ("DATE" in col_upper)
        is_time_col = ("ساعت" in col_upper) or ("زمان" in col_upper) or ("TIME" in col_upper)

        h, w = inner_binary.shape[:2]
        num_labels, labels, stats, _ = cv2.connectedComponentsWithStats(inner_binary, connectivity=8)

        raw_boxes = []
        for i in range(1, num_labels):
            x, y, bw, bh, area = stats[i]
            if area < 6:
                continue
            if bw > w * 0.96 and bh > h * 0.96:
                continue
            raw_boxes.append([x, y, bw, bh, area])

        if not raw_boxes:
            return ("", 1.0)

        raw_boxes.sort(key=lambda b: b[0])

        # Split wide touching multi-digit components (if width > 1.35 * height)
        split_boxes = []
        for bx, by, bw, bh, barea in raw_boxes:
            if bh >= 16 and bw > bh * 1.42 and not (bh < h * 0.30):
                sub = inner_binary[by:by + bh, bx:bx + bw]
                col_proj = np.sum(sub > 0, axis=0)
                mid_start = int(bw * 0.28)
                mid_end = int(bw * 0.72)
                if mid_end > mid_start:
                    split_x = mid_start + int(np.argmin(col_proj[mid_start:mid_end]))
                    if col_proj[split_x] <= max(3, int(bh * 0.18)):
                        split_boxes.append([bx, by, split_x, bh, int(barea * 0.5)])
                        split_boxes.append([bx + split_x, by, bw - split_x, bh, int(barea * 0.5)])
                        continue
            split_boxes.append([bx, by, bw, bh, barea])

        # Merge vertically stacked components (e.g. colon ':' or broken vertical strokes)
        merged_boxes = []
        for b in split_boxes:
            if not merged_boxes:
                merged_boxes.append(b + [False])  # 6th element: is_colon
            else:
                prev = merged_boxes[-1]
                px, py, pw, ph, parea, p_colon = prev
                bx, by, bw, bh, barea = b
                p_cx = px + pw / 2.0
                b_cx = bx + bw / 2.0
                horiz_dist = abs(p_cx - b_cx)
                overlap_x = min(px + pw, bx + bw) - max(px, bx)
                # Check if two small dots are vertically stacked (colon ':')
                if (
                    pw < h * 0.32 and ph < h * 0.32 and
                    bw < h * 0.32 and bh < h * 0.32 and
                    horiz_dist < h * 0.25 and abs(py - by) > 4
                ):
                    nx = min(px, bx)
                    ny = min(py, by)
                    nw = max(px + pw, bx + bw) - nx
                    nh = max(py + ph, by + bh) - ny
                    merged_boxes[-1] = [nx, ny, nw, nh, parea + barea, True]
                elif overlap_x > min(pw, bw) * 0.42:
                    nx = min(px, bx)
                    ny = min(py, by)
                    nw = max(px + pw, bx + bw) - nx
                    nh = max(py + ph, by + bh) - ny
                    merged_boxes[-1] = [nx, ny, nw, nh, parea + barea, False]
                else:
                    merged_boxes.append(b + [False])

        # Compute median digit height among main tall components
        tall_heights = [b[3] for b in merged_boxes if b[3] >= h * 0.32]
        ref_digit_h = float(np.median(tall_heights)) if tall_heights else float(h * 0.60)

        recognized_chars = []
        confidences = []

        for bx, by, bw, bh, barea, is_colon in merged_boxes:
            aspect = float(bw) / max(float(bh), 1.0)
            rel_h = float(bh) / max(ref_digit_h, 1.0)
            bottom_y = (by + bh) / float(h)

            if is_colon:
                recognized_chars.append(":" if is_time_col else ".")
                confidences.append(0.95)
                continue

            # Small low-sitting mark: Date separator '/' in Date columns, or decimal '.' in numeric columns
            if rel_h < 0.52 and bh < h * 0.35 and bottom_y > 0.58:
                if is_date_col:
                    recognized_chars.append("/")
                elif is_time_col:
                    recognized_chars.append(":")
                else:
                    recognized_chars.append(".")
                confidences.append(0.93)
                continue

            # Minus sign heuristic
            if aspect > 2.3 and rel_h < 0.35 and len(recognized_chars) == 0:
                recognized_chars.append("-")
                confidences.append(0.91)
                continue

            # Tall very narrow vertical stroke -> '1'
            if aspect <= 0.36 and rel_h >= 0.62:
                recognized_chars.append("1")
                confidences.append(0.94)
                continue

            sub_patch = inner_binary[by:by + bh, bx:bx + bw]
            norm_patch = self._normalize_char_patch(sub_patch)
            if norm_patch is None:
                continue

            best_ch = "0"
            best_score = -1.0
            p_float = norm_patch.astype(np.float32) / 255.0
            p_norm = np.linalg.norm(p_float) + 1e-6

            for ch, tmpl_list in self.glyph_bank.items():
                for tmpl in tmpl_list:
                    t_float = tmpl.astype(np.float32) / 255.0
                    score = float(np.sum(p_float * t_float)) / (p_norm * (np.linalg.norm(t_float) + 1e-6))
                    if score > best_score:
                        best_score = score
                        best_ch = ch

            recognized_chars.append(best_ch)
            cal_conf = min(0.99, max(0.60, 0.48 + best_score * 0.62))
            confidences.append(cal_conf)

        raw_seq = "".join(recognized_chars)
        if is_time_col and ":" not in raw_seq and "." in raw_seq:
            raw_seq = raw_seq.replace(".", ":")
        norm_seq = normalize_numeric_string(raw_seq)
        avg_conf = float(np.mean(confidences)) if confidences else 0.0
        return (norm_seq, round(avg_conf, 3))

    def _decode_ctc(self, preds: np.ndarray) -> Tuple[str, float]:
        probs = np.exp(preds) / np.sum(np.exp(preds), axis=-1, keepdims=True)
        indices = np.argmax(probs, axis=-1).squeeze()
        max_probs = np.max(probs, axis=-1).squeeze()
        chars, confs = [], []
        prev = -1
        for idx, p in zip(indices, max_probs):
            if idx != 0 and idx != prev and (idx - 1) < len(self.charset):
                chars.append(self.charset[idx - 1])
                confs.append(float(p))
            prev = idx
        return ("".join(chars), float(np.mean(confs)) if confs else 0.0)


def validate_cell_value(
    norm_value: str,
    confidence: float,
    expected_type: str = "float",
    min_val: Optional[float] = None,
    max_val: Optional[float] = None,
    conf_threshold: float = 0.80
) -> Tuple[str, str]:
    if norm_value is None or str(norm_value).strip() == "":
        return ("EMPTY", "Empty cell (preserved as blank in Excel)")

    s = str(norm_value).strip()
    if expected_type in ("float", "int"):
        try:
            val_f = float(s)
            if expected_type == "int" and not s.lstrip("-").isdigit():
                return ("RED", f"Format Error: Value '{s}' must be an integer")
            if min_val is not None and val_f < min_val:
                return ("RED", f"Out of Bounds: {val_f} is below minimum ({min_val})")
            if max_val is not None and val_f > max_val:
                return ("RED", f"Out of Bounds: {val_f} exceeds maximum ({max_val})")
        except ValueError:
            return ("RED", f"Numeric Error: '{s}' is not a valid number")

    if confidence < conf_threshold:
        return ("YELLOW", f"Low Confidence: Requires visual check ({int(confidence * 100)}%)")

    return ("GREEN", f"Verified ({int(confidence * 100)}% confidence)")
