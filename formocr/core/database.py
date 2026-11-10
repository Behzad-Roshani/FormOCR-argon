# -*- coding: utf-8 -*-
"""
SQLite Database Layer for FormOCR Industrial Edition.
Follows DATA_SCHEMAS.md specification plus JSON structure metadata for exact Excel grid reconstruction.
"""
import os
import json
import sqlite3
from typing import List, Dict, Any, Optional


class DatabaseManager:
    def __init__(self, db_path: str = "data/formocr.db"):
        os.makedirs(os.path.dirname(os.path.abspath(db_path)), exist_ok=True)
        self.db_path = db_path
        self.init_db()

    def _get_conn(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON;")
        return conn

    def init_db(self):
        with self._get_conn() as conn:
            conn.executescript("""
            CREATE TABLE IF NOT EXISTS templates (
                id TEXT PRIMARY KEY,
                name TEXT NOT NULL,
                version INTEGER DEFAULT 1,
                excel_filename TEXT NOT NULL,
                master_file_path TEXT NOT NULL,
                printable_pdf_path TEXT,
                total_pages INTEGER DEFAULT 1,
                is_active INTEGER DEFAULT 1,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            );

            CREATE TABLE IF NOT EXISTS template_pages (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                template_id TEXT NOT NULL,
                page_index INTEGER NOT NULL,
                sheet_name TEXT NOT NULL,
                orientation TEXT DEFAULT 'portrait',
                page_width_mm REAL DEFAULT 210.0,
                page_height_mm REAL DEFAULT 297.0,
                is_rtl INTEGER DEFAULT 1,
                max_row INTEGER DEFAULT 28,
                max_col INTEGER DEFAULT 11,
                layout_json TEXT DEFAULT '{}',
                FOREIGN KEY (template_id) REFERENCES templates(id) ON DELETE CASCADE,
                UNIQUE(template_id, page_index)
            );

            CREATE TABLE IF NOT EXISTS template_fields (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                template_id TEXT NOT NULL,
                page_index INTEGER NOT NULL,
                cell_coordinate TEXT NOT NULL,
                column_name TEXT,
                row_index INTEGER NOT NULL,
                col_index INTEGER NOT NULL,
                norm_x REAL NOT NULL,
                norm_y REAL NOT NULL,
                norm_w REAL NOT NULL,
                norm_h REAL NOT NULL,
                expected_type TEXT DEFAULT 'float',
                min_val REAL,
                max_val REAL,
                is_required INTEGER DEFAULT 0,
                FOREIGN KEY (template_id) REFERENCES templates(id) ON DELETE CASCADE
            );

            CREATE TABLE IF NOT EXISTS export_history (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                template_id TEXT NOT NULL,
                exported_filepath TEXT NOT NULL,
                total_cells INTEGER,
                high_confidence_count INTEGER,
                reviewed_count INTEGER,
                export_timestamp TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                FOREIGN KEY (template_id) REFERENCES templates(id) ON DELETE CASCADE
            );
            """)

    def next_template_id(self) -> str:
        with self._get_conn() as conn:
            rows = conn.execute("SELECT id FROM templates").fetchall()
            nums = []
            for r in rows:
                tid = r["id"]
                if tid.startswith("T") and tid[1:].isdigit():
                    nums.append(int(tid[1:]))
            nxt = (max(nums) + 1) if nums else 1
            return f"T{nxt:02d}"

    def save_template(
        self,
        template_id: str,
        name: str,
        excel_filename: str,
        master_file_path: str,
        printable_pdf_path: str,
        pages: List[Dict[str, Any]],
        fields: List[Dict[str, Any]],
        version: int = 1
    ):
        with self._get_conn() as conn:
            conn.execute("DELETE FROM templates WHERE id = ?", (template_id,))
            conn.execute("""
                INSERT INTO templates (id, name, version, excel_filename, master_file_path, printable_pdf_path, total_pages, is_active)
                VALUES (?, ?, ?, ?, ?, ?, ?, 1)
            """, (template_id, name, version, excel_filename, master_file_path, printable_pdf_path, len(pages)))

            for p in pages:
                conn.execute("""
                    INSERT INTO template_pages (
                        template_id, page_index, sheet_name, orientation, page_width_mm, page_height_mm,
                        is_rtl, max_row, max_col, layout_json
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """, (
                    template_id,
                    p["page_index"],
                    p["sheet_name"],
                    p.get("orientation", "portrait"),
                    p.get("page_width_mm", 210.0),
                    p.get("page_height_mm", 297.0),
                    1 if p.get("is_rtl", True) else 0,
                    p.get("max_row", 28),
                    p.get("max_col", 11),
                    json.dumps(p.get("layout_meta", {}), ensure_ascii=False)
                ))

            for f in fields:
                conn.execute("""
                    INSERT INTO template_fields (
                        template_id, page_index, cell_coordinate, column_name,
                        row_index, col_index, norm_x, norm_y, norm_w, norm_h,
                        expected_type, min_val, max_val, is_required
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """, (
                    template_id,
                    f["page_index"],
                    f["cell_coordinate"],
                    f.get("column_name", ""),
                    f["row_index"],
                    f["col_index"],
                    f["norm_x"],
                    f["norm_y"],
                    f["norm_w"],
                    f["norm_h"],
                    f.get("expected_type", "float"),
                    f.get("min_val"),
                    f.get("max_val"),
                    1 if f.get("is_required", False) else 0
                ))

    def update_template_fields_rules(self, template_id: str, page_index: int, updated_rules: List[Dict[str, Any]]):
        """Update validation rules (expected_type, min_val, max_val, column_name) for a template page."""
        with self._get_conn() as conn:
            for r in updated_rules:
                conn.execute("""
                    UPDATE template_fields
                    SET expected_type = ?, min_val = ?, max_val = ?, column_name = ?
                    WHERE template_id = ? AND page_index = ? AND cell_coordinate = ?
                """, (
                    r.get("expected_type", "float"),
                    r.get("min_val"),
                    r.get("max_val"),
                    r.get("column_name", ""),
                    template_id,
                    page_index,
                    r["cell_coordinate"]
                ))

    def list_templates(self) -> List[Dict[str, Any]]:
        with self._get_conn() as conn:
            rows = conn.execute("SELECT * FROM templates WHERE is_active = 1 ORDER BY id ASC").fetchall()
            return [dict(r) for r in rows]

    def get_template(self, template_id: str) -> Optional[Dict[str, Any]]:
        with self._get_conn() as conn:
            row = conn.execute("SELECT * FROM templates WHERE id = ?", (template_id,)).fetchone()
            if not row:
                return None
            tpl = dict(row)
            pages = conn.execute(
                "SELECT * FROM template_pages WHERE template_id = ? ORDER BY page_index ASC",
                (template_id,)
            ).fetchall()
            tpl["pages"] = []
            for p in pages:
                pd = dict(p)
                try:
                    pd["layout_meta"] = json.loads(pd.get("layout_json") or "{}")
                except Exception:
                    pd["layout_meta"] = {}
                tpl["pages"].append(pd)

            fields = conn.execute(
                "SELECT * FROM template_fields WHERE template_id = ? ORDER BY page_index ASC, row_index ASC, col_index ASC",
                (template_id,)
            ).fetchall()
            tpl["fields"] = [dict(f) for f in fields]
            return tpl

    def delete_template(self, template_id: str):
        with self._get_conn() as conn:
            conn.execute("DELETE FROM templates WHERE id = ?", (template_id,))

    def log_export(self, template_id: str, exported_filepath: str, total_cells: int, high_conf: int, reviewed: int):
        with self._get_conn() as conn:
            conn.execute("""
                INSERT INTO export_history (template_id, exported_filepath, total_cells, high_confidence_count, reviewed_count)
                VALUES (?, ?, ?, ?, ?)
            """, (template_id, exported_filepath, total_cells, high_conf, reviewed))

    def get_export_history(self) -> List[Dict[str, Any]]:
        with self._get_conn() as conn:
            rows = conn.execute("""
                SELECT h.*, t.name as template_name
                FROM export_history h
                LEFT JOIN templates t ON h.template_id = t.id
                ORDER BY h.id DESC LIMIT 200
            """).fetchall()
            return [dict(r) for r in rows]
