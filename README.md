[formocr_github_readme.md](https://github.com/user-attachments/files/36214667/formocr_github_readme.md)
# FormOCR

**FormOCR** is an offline-first desktop application built with **Python**, **PySide6**, **OpenCV**, **NumPy**, and **SQLite** for digitizing structured handwritten paper forms, preserving master Excel layouts, and validating extracted entries through a three-tier operator review workflow.

---

## Key Features

- **Zero-Config Excel Parser**: Automatically detects sheet direction (`RTL` / `LTR`), locates header rows, extracts framed input cell coordinates, preserves merged cell spans, and injects validated results back into a copy of the master Excel workbook without altering original styles or formulas.
- **Printable Vector Form Generator**: Generates clean printable PDFs featuring 4-corner alignment/calibration markers and a metadata-encoded QR code (e.g., `FOCR|T01|1|1|2`), supporting per-sheet page orientation (`Portrait` / `Landscape`).
- **Computer Vision & Homography Pipeline**: Detects corner calibration markers, applies 4-corner perspective homography correction to normalize scanned sheets (e.g., `2100x2970` px), filters blank cells via ink-density analysis, and normalizes Persian (`۰-۹`) and English (`0-9`) numerals.
- **Interactive Grid Calibrator & Template Studio**: Allows visual fine-tuning of cell bounding boxes, independent sheet orientation configuration, and custom validation thresholds (`Min` / `Max` bounds and data types).
- **Three-Tier Validation & Operator Review Workspace**: Renders an Excel-matching review grid with color-coded confidence/validation badges—**Green** (verified), **Yellow** (manual review recommended), and **Red** (out-of-bounds / quality-control alert)—paired with a zoomed handwriting inspector when any cell is selected.
- **Hardware-Accelerated & Offline Execution**: Runs locally on Windows with support for DirectML / CUDA / CPU execution providers and local SQLite persistence.

---

## Project Architecture

```text
FormOCR/
├── main.py                      # Main PySide6 desktop GUI application entry point
├── run_automated_test.py        # End-to-end automated diagnostic and pipeline test suite
├── requirements.txt             # Python package dependencies
├── build_exe.bat                # Windows standalone executable build script (PyInstaller)
├── installer.iss                # Inno Setup installer configuration script
├── formocr/
│   ├── core/
│   │   ├── database.py          # SQLite persistence layer for templates, fields & export logs
│   │   ├── excel_engine.py      # Master Excel parser & safe style-preserving exporter
│   │   ├── pdf_generator.py     # Vector PDF generator with QR code & 4-corner fiducials
│   │   ├── vision_pipeline.py   # QR decoding, 4-corner homography & cell slicing/ink check
│   │   ├── ocr_engine.py        # Handwritten digit recognition & range validation rules
│   │   └── license_manager.py   # Hardware ID & RSA-2048 signature verification
│   ├── ui/
│   │   ├── splash_3d.py         # Startup splash screen & subsystem diagnostics
│   │   ├── template_manager.py  # Template Studio UI & validation rule editor
│   │   └── grid_calibrator.py   # Visual grid overlay & corner calibration tool
│   └── utils/
│       ├── persian_text.py      # Persian/Arabic numeral & text normalization utilities
│       ├── qr_helper.py         # QR payload encoding & decoding helpers
│       └── sample_scan_generator.py # Synthetic handwritten form scan generator for testing
└── data/
    ├── templates/               # Imported master Excel workbooks (.xlsx)
    ├── printable_pdfs/          # Generated printable PDF forms
    ├── sample_scans/            # Sample or synthetic scanned form images
    ├── exports/                 # Timestamped verified Excel output files
    └── formocr.db               # Local SQLite database
```

---

## Installation

1. **Clone the repository**:
   ```bash
   git clone https://github.com/<your-username>/FormOCR.git
   cd FormOCR
   ```

2. **Create and activate a virtual environment** (recommended):
   ```bash
   python -m venv .venv
   # On Windows:
   .venv\Scripts\activate
   # On Linux/macOS:
   source .venv/bin/activate
   ```

3. **Install dependencies**:
   ```bash
   pip install -r requirements.txt
   ```

---

## Quick Start & Usage

### 1. Run the Automated Diagnostic Suite
Verify the end-to-end pipeline (Excel parsing, PDF generation, synthetic scan creation, QR decoding, 4-corner homography, OCR, and Excel export) from the terminal:
```bash
python run_automated_test.py
```

### 2. Launch the Desktop Application
Start the PySide6 GUI workspace:
```bash
python main.py
```

### 3. Typical Workflow
1. **Import a Template**: Open **Template Studio** (or **File → Import Master Excel Template**) to parse a `.xlsx` form and generate its printable PDF with calibration markers and QR code.
2. **Load Scanned Forms**: Click **Load Scans...** (`Ctrl+O`) to import scanned or photographed paper forms, or press `Ctrl+D` (**Tools → Generate & Load Synthetic Demo Scan**) to test with a synthetic scan.
3. **Review & Validate**: Inspect flagged **Yellow** or **Red** cells in the **Operator Workspace** using the zoomed **Cell Handwriting Inspector**, and edit values inline if needed.
4. **Export Verified Excel**: Click **Export Excel** (`Ctrl+S`) to write the verified entries into a clean copy of the master Excel template inside `data/exports/`.

---

## Building a Standalone Windows Executable

To package the application into a standalone Windows executable using PyInstaller:
```bat
build_exe.bat
```

---

## Contributing

Contributions, bug reports, and feature requests are welcome! Feel free to open an issue or submit a pull request with a clear description of your changes.

---

## License

This project is open-source. Please add your preferred license file (`LICENSE`, e.g., MIT or Apache-2.0) to the root of the repository.
