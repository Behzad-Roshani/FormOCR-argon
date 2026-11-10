# -*- coding: utf-8 -*-
"""
Automated Excel Structure Parser & Safe Exporter (openpyxl).
Supports both Portrait (210x297mm) and Landscape (297x210mm) A4 orientations.
"""
import os
import shutil
import datetime
from typing import Dict, Any, List, Tuple, Optional
import openpyxl
from openpyxl.utils import get_column_letter


def get_page_geometry(orientation: str = "portrait") -> Tuple[float, float, List[float]]:
    """Returns (page_w_mm, page_h_mm, [table_left, table_top, table_right, table_bottom])."""
    if str(orientation).lower().startswith("land"):
        w_mm, h_mm = 297.0, 210.0
        box = [16.0, 36.0, 281.0, 194.0]
    else:
        w_mm, h_mm = 210.0, 297.0
        box = [16.0, 38.0, 194.0, 277.0]
    return w_mm, h_mm, box


def infer_column_validation(header_text: str) -> Tuple[str, Optional[float], Optional[float]]:
    if not header_text:
        return ("float", None, None)
    h = header_text.strip().upper()
    if "PH" in h:
        return ("float", 0.0, 14.0)
    if "دما" in h or "TEMP" in h:
        return ("float", -20.0, 150.0)
    if "تاریخ" in h or "DATE" in h:
        return ("any", None, None)
    if "ساعت" in h or "زمان" in h or "TIME" in h:
        return ("any", None, None)
    if "حجم" in h or "غلظت" in h or "VOL" in h or "CONC" in h:
        return ("float", 0.0, 100000.0)
    return ("float", None, None)


class ExcelTemplateEngine:
    @staticmethod
    def parse_workbook(
        excel_path: str,
        template_id: str,
        orientation: str = "portrait"
    ) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
        wb = openpyxl.load_workbook(excel_path, data_only=False)
        pages: List[Dict[str, Any]] = []
        all_fields: List[Dict[str, Any]] = []

        page_w_mm, page_h_mm, table_box = get_page_geometry(orientation)
        t_left, t_top, t_right, t_bottom = table_box

        for page_idx, sheet_name in enumerate(wb.sheetnames, start=1):
            ws = wb[sheet_name]
            is_rtl = bool(ws.sheet_view.rightToLeft) if ws.sheet_view.rightToLeft is not None else True

            max_r, max_c = 1, 1
            for r in range(1, ws.max_row + 1):
                for c in range(1, ws.max_column + 1):
                    cell = ws.cell(r, c)
                    b = cell.border
                    has_border = bool(b and (b.left.style or b.right.style or b.top.style or b.bottom.style))
                    if cell.value is not None or has_border:
                        max_r = max(max_r, r)
                        max_c = max(max_c, c)

            merged_ranges = []
            merged_lookup = {}
            for rng in ws.merged_cells.ranges:
                if rng.min_row <= max_r and rng.min_col <= max_c:
                    merged_ranges.append({
                        "min_row": rng.min_row,
                        "min_col": rng.min_col,
                        "max_row": rng.max_row,
                        "max_col": rng.max_col,
                        "coord": str(rng)
                    })
                    for mr in range(rng.min_row, rng.max_row + 1):
                        for mc in range(rng.min_col, rng.max_col + 1):
                            merged_lookup[(mr, mc)] = (rng.min_row, rng.min_col, rng.max_row, rng.max_col)

            dv_map: Dict[str, Tuple[str, Optional[float], Optional[float]]] = {}
            for dv in ws.data_validations.dataValidation:
                dtype = "int" if dv.type == "whole" else ("float" if dv.type == "decimal" else "any")
                f1, f2 = None, None
                try:
                    if dv.formula1 is not None:
                        f1 = float(str(dv.formula1).replace("=", ""))
                    if dv.formula2 is not None:
                        f2 = float(str(dv.formula2).replace("=", ""))
                except Exception:
                    pass
                for cell_range in dv.sqref.ranges:
                    for mr in range(cell_range.min_row, cell_range.max_row + 1):
                        for mc in range(cell_range.min_col, cell_range.max_col + 1):
                            coord = f"{get_column_letter(mc)}{mr}"
                            dv_map[coord] = (dtype, f1, f2)

            col_weights = []
            for c in range(1, max_c + 1):
                col_letter = get_column_letter(c)
                cd = ws.column_dimensions.get(col_letter)
                w = cd.width if (cd and cd.width) else 10.0
                col_weights.append(max(float(w), 5.0))
            total_col_w = sum(col_weights)

            row_weights = []
            for r in range(1, max_r + 1):
                rd = ws.row_dimensions.get(r)
                h = rd.height if (rd and rd.height) else 20.0
                row_weights.append(max(float(h), 14.0))
            total_row_h = sum(row_weights)

            table_w_mm = t_right - t_left
            table_h_mm = t_bottom - t_top

            col_mm_bounds: Dict[int, Tuple[float, float]] = {}
            curr_x = 0.0
            for c_idx in range(1, max_c + 1):
                w_mm = (col_weights[c_idx - 1] / total_col_w) * table_w_mm
                if is_rtl:
                    x_left_mm = t_right - curr_x - w_mm
                else:
                    x_left_mm = t_left + curr_x
                col_mm_bounds[c_idx] = (x_left_mm, w_mm)
                curr_x += w_mm

            row_mm_bounds: Dict[int, Tuple[float, float]] = {}
            curr_y = 0.0
            for r_idx in range(1, max_r + 1):
                h_mm = (row_weights[r_idx - 1] / total_row_h) * table_h_mm
                y_top_mm = t_top + curr_y
                row_mm_bounds[r_idx] = (y_top_mm, h_mm)
                curr_y += h_mm

            col_headers: Dict[int, str] = {}
            static_cells: List[Dict[str, Any]] = []

            for r in range(1, max_r + 1):
                for c in range(1, max_c + 1):
                    m_info = merged_lookup.get((r, c))
                    if m_info and (r != m_info[0] or c != m_info[1]):
                        continue
                    val = ws.cell(r, c).value
                    if val is not None and str(val).strip() != "":
                        text_val = str(val).strip()
                        end_r = m_info[2] if m_info else r
                        end_c = m_info[3] if m_info else c
                        static_cells.append({
                            "row": r,
                            "col": c,
                            "end_row": end_r,
                            "end_col": end_c,
                            "text": text_val
                        })
                        if r > 1:
                            for span_c in range(c, end_c + 1):
                                prev = col_headers.get(span_c, "")
                                if prev and text_val not in prev:
                                    col_headers[span_c] = f"{prev} - {text_val}"
                                else:
                                    col_headers[span_c] = text_val

            header_bottom_row = 0
            for r in range(1, min(10, max_r + 1)):
                non_empty_in_row = sum(
                    1 for c in range(1, max_c + 1)
                    if ws.cell(r, c).value is not None and str(ws.cell(r, c).value).strip() != ""
                )
                if non_empty_in_row >= max(2, int(max_c * 0.4)):
                    header_bottom_row = r

            page_fields: List[Dict[str, Any]] = []
            for r in range(header_bottom_row + 1, max_r + 1):
                for c in range(1, max_c + 1):
                    m_info = merged_lookup.get((r, c))
                    if m_info and (r != m_info[0] or c != m_info[1]):
                        continue
                    cell = ws.cell(r, c)
                    val = cell.value
                    b = cell.border
                    has_border = bool(b and (b.left.style or b.right.style or b.top.style or b.bottom.style))
                    if (val is None or str(val).strip() == "") and has_border:
                        end_r = m_info[2] if m_info else r
                        end_c = m_info[3] if m_info else c

                        xs = [col_mm_bounds[sc][0] for sc in range(c, end_c + 1)]
                        ws_mm = sum(col_mm_bounds[sc][1] for sc in range(c, end_c + 1))
                        x_mm = min(xs)

                        ys = [row_mm_bounds[sr][0] for sr in range(r, end_r + 1)]
                        hs_mm = sum(row_mm_bounds[sr][1] for sr in range(r, end_r + 1))
                        y_mm = min(ys)

                        coord = f"{get_column_letter(c)}{r}"
                        col_name = col_headers.get(c, f"Col {get_column_letter(c)}")

                        if coord in dv_map:
                            exp_type, min_v, max_v = dv_map[coord]
                        else:
                            exp_type, min_v, max_v = infer_column_validation(col_name)

                        field_rec = {
                            "template_id": template_id,
                            "page_index": page_idx,
                            "cell_coordinate": coord,
                            "column_name": col_name,
                            "row_index": r,
                            "col_index": c,
                            "norm_x": round(x_mm / page_w_mm, 6),
                            "norm_y": round(y_mm / page_h_mm, 6),
                            "norm_w": round(ws_mm / page_w_mm, 6),
                            "norm_h": round(hs_mm / page_h_mm, 6),
                            "expected_type": exp_type,
                            "min_val": min_v,
                            "max_val": max_v,
                            "is_required": 0
                        }
                        page_fields.append(field_rec)
                        all_fields.append(field_rec)

            layout_meta = {
                "sheet_name": sheet_name,
                "orientation": orientation,
                "is_rtl": is_rtl,
                "max_row": max_r,
                "max_col": max_c,
                "col_weights": col_weights,
                "row_weights": row_weights,
                "merged_ranges": merged_ranges,
                "static_cells": static_cells,
                "col_headers": {str(k): v for k, v in col_headers.items()},
                "table_box_mm": table_box
            }

            pages.append({
                "page_index": page_idx,
                "sheet_name": sheet_name,
                "orientation": orientation,
                "page_width_mm": page_w_mm,
                "page_height_mm": page_h_mm,
                "is_rtl": is_rtl,
                "max_row": max_r,
                "max_col": max_c,
                "layout_meta": layout_meta
            })

        return pages, all_fields

    @staticmethod
    def safe_export_to_excel(
        master_excel_path: str,
        output_dir: str,
        template_name: str,
        page_cell_values: Dict[int, Dict[str, Any]],
        custom_output_filepath: Optional[str] = None
    ) -> str:
        if custom_output_filepath:
            out_path = custom_output_filepath
            os.makedirs(os.path.dirname(os.path.abspath(out_path)), exist_ok=True)
        else:
            os.makedirs(output_dir, exist_ok=True)
            now_str = datetime.datetime.now().strftime("%Y-%m-%d_%H-%M-%S")
            safe_name = "".join(ch if (ch.isalnum() or ch in " _-") else "_" for ch in template_name).strip().replace(" ", "_")
            out_filename = f"{safe_name}_{now_str}.xlsx"
            out_path = os.path.join(output_dir, out_filename)

        resolved_src = os.path.normpath(master_excel_path)
        if not os.path.exists(resolved_src):
            if "data" in resolved_src:
                idx = resolved_src.find("data")
                alt1 = os.path.normpath(resolved_src[idx:])
                if os.path.exists(alt1):
                    resolved_src = alt1
            if not os.path.exists(resolved_src):
                alt2 = os.path.join("data", "templates", os.path.basename(master_excel_path))
                if os.path.exists(alt2):
                    resolved_src = alt2

        shutil.copy2(resolved_src, out_path)
        wb = openpyxl.load_workbook(out_path)

        for page_idx, cell_dict in page_cell_values.items():
            if 1 <= page_idx <= len(wb.sheetnames):
                ws = wb[wb.sheetnames[page_idx - 1]]
                for coord, raw_val in cell_dict.items():
                    if raw_val is None or str(raw_val).strip() == "":
                        ws[coord].value = None
                        continue
                    s_val = str(raw_val).strip()
                    try:
                        if "." in s_val and s_val.replace(".", "", 1).lstrip("-").isdigit():
                            ws[coord].value = float(s_val)
                        elif s_val.lstrip("-").isdigit():
                            ws[coord].value = int(s_val)
                        else:
                            ws[coord].value = s_val
                    except Exception:
                        ws[coord].value = s_val

        wb.save(out_path)
        return out_path
