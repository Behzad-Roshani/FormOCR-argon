# -*- coding: utf-8 -*-
"""
Automated End-to-End Subsystem Diagnostic Runner for FormOCR Industrial Edition v1.0.
Verifies SQLite Database, Excel Auto-Parser, Printable Vector PDF Generator,
QR Auto-Identification, 4-Corner Sub-Pixel Homography, OCR Engine, and Safe Excel Export.
"""
import os
import sys

from formocr.core.database import DatabaseManager
from formocr.core.excel_engine import ExcelTemplateEngine
from formocr.core.pdf_generator import PrintableFormGenerator
from formocr.core.vision_pipeline import VisionPipeline, load_image_unicode
from formocr.core.ocr_engine import HandwrittenOCREngine, validate_cell_value
from formocr.core.license_manager import LicenseManager
from formocr.utils.sample_scan_generator import SampleScanGenerator


def run_diagnostics():
    print("=" * 70)
    print("  FormOCR Industrial Edition v1.0 - End-to-End Diagnostic Suite")
    print("=" * 70)

    lic_ok, lic_msg, _ = LicenseManager.verify_license_file("license.key")
    print(f"[1] Hardware Machine ID : {LicenseManager.get_machine_id()}")
    print(f"    RSA-2048 License    : {lic_msg}")

    db = DatabaseManager("data/formocr.db")
    excel_path = os.path.join("data", "templates", "فرم ثبت ستون های سیانوری.xlsx")
    pages, fields = ExcelTemplateEngine.parse_workbook(excel_path, "T01")
    print(f"[2] Master Excel Parsed : {len(pages)} sheets | {len(fields)} input data cells")

    pdf_out = os.path.join("data", "printable_pdfs", "T01_Cyanide_Columns_Report.pdf")
    PrintableFormGenerator.generate_pdf(pdf_out, "T01", "فرم ثبت ستون های سیانوری", 1, pages)
    db.save_template("T01", "فرم ثبت ستون های سیانوری", "فرم ثبت ستون های سیانوری.xlsx", excel_path, pdf_out, pages, fields, 1)
    print(f"[3] Printable PDF Built : {pdf_out}")

    scan_p1 = os.path.join("data", "sample_scans", "Sample_Scan_T01_Page_1.png")
    p1_fields = [f for f in fields if f["page_index"] == 1]
    SampleScanGenerator.generate_synthetic_scan(scan_p1, "T01", 1, pages[0], p1_fields, len(pages), True)
    print(f"[4] Synthetic Scan Built: {scan_p1}")

    img = load_image_unicode(scan_p1)
    qr_info = VisionPipeline.detect_qr_payload(img)
    warped, is_cal = VisionPipeline.calibrate_and_warp(img)
    print(f"[5] QR Code Decoded     : {qr_info}")
    print(f"    4-Corner Homography : {is_cal}")

    ocr = HandwrittenOCREngine()
    print(f"[6] Compute Provider    : {ocr.provider_label}")

    page_values = {1: {}}
    filled_cnt = 0
    red_alerts = 0
    for f in p1_fields:
        sl = VisionPipeline.slice_and_evaluate_cell(warped, f["norm_x"], f["norm_y"], f["norm_w"], f["norm_h"])
        if not sl["is_empty"]:
            val, conf = ocr.recognize_cell(sl["inner_binary"], sl["crop_bgr"])
            st, msg = validate_cell_value(val, conf, f["expected_type"], f["min_val"], f["max_val"])
            page_values[1][f["cell_coordinate"]] = val
            filled_cnt += 1
            if st == "RED":
                red_alerts += 1

    print(f"[7] OCR & Validation    : {filled_cnt} filled cells | {len(p1_fields) - filled_cnt} blank cells | {red_alerts} RED out-of-bounds alerts")

    out_xlsx = ExcelTemplateEngine.safe_export_to_excel(excel_path, "data/exports", "Cyanide_Columns_Report", page_values)
    print(f"[8] Safe Excel Exported : {out_xlsx}")
    print("=" * 70)


if __name__ == "__main__":
    run_diagnostics()
