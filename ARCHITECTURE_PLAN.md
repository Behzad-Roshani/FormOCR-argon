# FormOCR — Industrial Desktop Software Architecture & Implementation Plan
Version: 1.0 (Production Master Plan)
Target Platform: Windows 10 & 11 (64-bit)
Execution Mode: 100% Offline (No internet connectivity required)

---

## 1. Executive Summary & Core Objectives
FormOCR is an industrial-grade, commercial offline Windows desktop application designed to eliminate manual data entry in factory quality control and operational logging. It reads handwritten numbers from physical photos/scans of printed Excel report sheets and populates verified values into exact digital copies of the corresponding Excel templates.

### Key Performance Indicators (KPIs)
- **Recognition Accuracy**: ≥ 99.2% on real-world factory handwriting (Persian and English numerals, decimals, and negative signs).
- **Execution Speed**: ≤ 0.8 seconds total processing time per sheet on standard office quad-core CPUs (Core i5/i7) with automatic GPU acceleration when available.
- **Data Integrity**: 100% preservation of master Excel template structure, formulas, and formatting; output is saved strictly to timestamped copies.
- **Reliability**: Zero dependence on internet access, cloud APIs, or external servers.

---

## 2. Technical Stack & Architecture

| Component | Technology | Rationale |
| :--- | :--- | :--- |
| **Programming Language** | Python 3.11+ | Optimal ecosystem for computer vision, scientific computing, and native GUI bindings. |
| **Desktop UI Framework** | PySide6 (Qt 6.6+) | Native C++ backing, high DPI support, dockable multi-window layouts, zero visual lag. |
| **Computer Vision** | OpenCV 4.9+ | Sub-pixel corner detection, perspective transformation, and fast image pre-processing. |
| **Inference Engine** | ONNX Runtime | Low latency, cross-vendor GPU acceleration (DirectML/CUDA) with optimized CPU fallback (AVX2). |
| **OCR Architecture** | Attention-CRNN (BiLSTM + CTC) | High capacity for cursive/connected handwriting, multi-digit numbers, and decimal points. |
| **Excel Manipulation** | openpyxl | Native `.xlsx` parsing, style preservation, and Data Validation extraction. |
| **Printable Output** | ReportLab | Pixel-perfect, millimeter-exact vector PDF generation for standard A4/A3 printers. |
| **Local Database** | SQLite 3 | Zero-configuration, serverless, self-contained ACID relational storage. |
| **Cryptographic Licensing** | RSA 2048-bit + SHA-256 | Asymmetric hardware-locked offline license verification with expiration dates. |
| **Binary Packaging** | PyInstaller | Standalone self-contained Windows executable bundle. |
| **Setup Distribution** | Inno Setup 6 | Professional Windows installer (`.exe`) with wizard, shortcuts, and uninstaller. |

---

## 3. End-to-End Pipeline & Workflows

### 3.1 Template Lifecycle (Admin Workflow)
1. **Excel Ingestion**: Admin uploads master factory `.xlsx` file.
2. **Automated Structure Parsing**:
   - Extraction of sheet dimensions, merged cells, header labels, and border-defined data grids.
   - Automated ingestion of Excel Data Validation rules (ranges, integers, decimals).
3. **Interactive Validation Grid**: Admin verifies/edits detected fields, setting min/max thresholds.
4. **Printable Document Generation**:
   - Single Template ID QR code embedded at top header margin.
   - 4 solid geometric fiducial targets (6x6mm) placed in fixed page margins (independent of cell widths/heights).
   - Export to print-ready vector PDF ensuring identical millimeter scale across all physical printers.
5. **Database Storage**: Template geometry, cell matrix, and validation rules saved to local SQLite.

### 3.2 Daily Operator Workflow
1. **Batch Ingestion**: Drag-and-drop or batch file selection of 1–50+ photos (JPG, PNG).
2. **Auto-Orientation & EXIF Correction**: Automatic image deskew and rotation based on camera orientation tags.
3. **Template Auto-Identification**:
   - Detection and decoding of top header QR code in < 10ms.
   - Zero-overhead conditional fallback to header title OCR if QR is obscured.
   - Interactive manual template selector if needed.
4. **Sub-Pixel Geometric Calibration**:
   - 4-corner fiducial localization with sub-pixel contour refinement.
   - Perspective Homography transform mapping photo pixels to exact template millimeters.
5. **Cell Slicing & Pre-Processing**:
   - Empty-cell determination via adaptive thresholding and contour density (blank cells bypass neural inference).
   - Noise removal, deskewing, and normalization of handwritten contents.
6. **Neural OCR & Confidence Scoring**:
   - High-capacity ONNX model inference producing character sequences and Softmax confidence probabilities.
   - Normalization of Persian numerals (`۰۱۲۳۴۵۶۷۸۹`) to standard numerals (`0123456789`).
7. **Three-Tier Visual Verification Grid**:
   - **Green**: Confidence ≥ 80% and within valid Excel data range (auto-approved).
   - **Yellow**: Confidence < 80% (flagged for quick visual scan).
   - **Red**: Value exceeds validation bounds or non-numeric error.
   - **Interactive Crop-on-Click**: Clicking any cell instantly displays a high-resolution zoomed crop of the physical handwritten cell.
8. **Safe Excel Export**:
   - Duplication of master Excel template to output path.
   - Injection of verified numbers into corresponding cells without touching layout or formulas.
   - Empty cells remain completely blank.
   - Output naming: `[TemplateName]_[YYYY-MM-DD]_[HH-MM-SS].xlsx`.

---

## 4. Hardware Adaptation & Offline Security

### 4.1 Hardware Dynamic Selection (Auto-Detect)
On application launch, the hardware subsystem evaluates available compute providers in order of priority:
1. `DmlExecutionProvider` (Windows DirectML - works across NVIDIA, AMD, and Intel GPUs).
2. `CUDAExecutionProvider` (NVIDIA dedicated acceleration).
3. `CPUExecutionProvider` (Multi-threaded AVX2 optimized CPU inference).

### 4.2 Hardware-Locked Time-Limited Licensing
- **Machine ID Generation**: Cryptographic hash of motherboard UUID, CPU processor ID, and primary disk serial number.
- **License File (`license.key`)**: Signed payload containing `machine_id`, `client_name`, `issue_date`, `expiry_date`, and `max_templates`.
- **Validation**: Verified against public RSA key embedded in software binary with system clock rollback protection.
