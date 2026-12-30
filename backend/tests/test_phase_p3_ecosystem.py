"""Phase 4 (P3) ecosystem & engineering tests:
- Multi-format exporters: DOCX, Markdown ZIP, Sandwich Searchable PDF, Typst Source Bundle ZIP
- Image-set upload to lossless PDF project (/api/projects/from-images)
- Document profiles: general_doc & intl_standard
- Async export (export_project_sync) & batch ZIP export (/api/projects/batch-export)
- Storage stats, safe cleanup, and project IR snapshot backup & restore
"""

from __future__ import annotations

import io
import json
import zipfile
from pathlib import Path

import cv2
import numpy as np
import pymupdf as fitz
from docx import Document as DocxDocument
from fastapi.testclient import TestClient
from sqlalchemy.orm import sessionmaker

from app.api import deps as api_deps
from app.api import maintenance as maintenance_api
from app.api import pages as pages_api
from app.api import projects as projects_api
from app.db.database import get_db, init_db, make_engine
from app.main import app
from app.models.ir import BBox, PageLayoutMode, StandardMeta
from app.parsers.base import RawBlock, RawParsedPage
from app.pipeline.gbt_structurer import structure_parsed_page
from app.services.project_store import ProjectStore
from app.services.worker import PipelineWorker


def _make_png_bytes(text: str = "Page") -> bytes:
    img = np.full((600, 420, 3), 255, dtype=np.uint8)
    cv2.putText(img, text, (40, 120), cv2.FONT_HERSHEY_SIMPLEX, 1.2, (20, 20, 20), 2)
    ok, buf = cv2.imencode(".png", img)
    assert ok
    return buf.tobytes()


def test_document_profiles_general_and_intl(tmp_path: Path):
    img_path = tmp_path / "p0.png"
    img_path.write_bytes(_make_png_bytes("ISO"))

    # general_doc must NOT force GB cover layout or running header/footer
    raw_gen = RawParsedPage(
        page_index=0,
        width=420,
        height=600,
        blocks=[
            RawBlock(kind="title", bbox=BBox(x0=0.1, y0=0.1, x1=0.8, y1=0.16), text="中华人民共和国国家标准"),
            RawBlock(kind="text", bbox=BBox(x0=0.1, y0=0.2, x1=0.8, y1=0.3), text="普通书籍扫描正文内容"),
        ],
    )
    gen_page, _ = structure_parsed_page(
        raw_page=raw_gen,
        source_pdf_page=0,
        split_side="full",
        raw_image_path=img_path,
        clean_image_path=img_path,
        project_dir=tmp_path,
        doc_meta=StandardMeta(),
        auto_vectorize_line_art=False,
        document_profile="general_doc",
    )
    assert gen_page.layout_mode == PageLayoutMode.FACSIMILE
    assert gen_page.show_header_footer is False

    # intl_standard extracts ISO/IEC code while preserving facsimile cover layout
    raw_intl = RawParsedPage(
        page_index=0,
        width=420,
        height=600,
        blocks=[
            RawBlock(kind="title", bbox=BBox(x0=0.1, y0=0.1, x1=0.8, y1=0.16), text="INTERNATIONAL STANDARD ISO/IEC 27001:2022"),
            RawBlock(kind="text", bbox=BBox(x0=0.1, y0=0.28, x1=0.85, y1=0.36), text="Information security management systems — Requirements"),
        ],
    )
    intl_page, intl_meta = structure_parsed_page(
        raw_page=raw_intl,
        source_pdf_page=0,
        split_side="full",
        raw_image_path=img_path,
        clean_image_path=img_path,
        project_dir=tmp_path,
        doc_meta=StandardMeta(),
        auto_vectorize_line_art=False,
        document_profile="intl_standard",
    )
    assert intl_page.layout_mode == PageLayoutMode.FACSIMILE
    assert "ISO/IEC 27001:2022" in intl_meta.standard_code


def test_multiformat_exporters_image_import_batch_export_and_maintenance(tmp_path: Path, monkeypatch):
    store = ProjectStore(root=tmp_path / "projects")
    eng = make_engine(tmp_path / "p3.db")
    init_db(eng)
    TestSession = sessionmaker(bind=eng, autoflush=False, autocommit=False, expire_on_commit=False)
    test_worker = PipelineWorker(session_factory=TestSession, store=store, batch_pages=2)

    def _override_db():
        db = TestSession()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = _override_db
    monkeypatch.setattr(projects_api, "project_store", store)
    monkeypatch.setattr(pages_api, "project_store", store)
    monkeypatch.setattr(maintenance_api, "project_store", store)
    monkeypatch.setattr(projects_api, "worker", test_worker)
    monkeypatch.setattr(api_deps, "worker", test_worker)

    try:
        with TestClient(app) as client:
            # 1. Create project directly from 3 scanned PNG images
            r_img = client.post(
                "/api/projects/from-images",
                files=[
                    ("files", ("scan_01.png", io.BytesIO(_make_png_bytes("Cover")), "image/png")),
                    ("files", ("scan_02.png", io.BytesIO(_make_png_bytes("TOC")), "image/png")),
                    ("files", ("scan_03.png", io.BytesIO(_make_png_bytes("Body")), "image/png")),
                ],
                data={
                    "project_name": "PhotoScan Standard",
                    "preprocess_options_json": json.dumps({"dpi": 100, "auto_split_double_page": False}),
                    "parser_name": "mock",
                    "auto_start": "false",
                },
            )
            assert r_img.status_code == 200
            pid = r_img.json()["project"]["id"]
            test_worker.process_project_sync(pid)

            # 2. Export DOCX and verify content via python-docx
            r_docx = client.post(f"/api/projects/{pid}/export/docx")
            assert r_docx.status_code == 200
            dl_docx = client.get(r_docx.json()["download_url"])
            assert dl_docx.status_code == 200
            wdoc = DocxDocument(io.BytesIO(dl_docx.content))
            full_docx_text = "\n".join(p.text for p in wdoc.paragraphs)
            assert "GB/T 1.1" in full_docx_text or "技术要求" in full_docx_text
            assert len(wdoc.tables) >= 1

            # 3. Export Markdown ZIP and verify document.md + assets/
            r_md = client.post(f"/api/projects/{pid}/export/markdown")
            assert r_md.status_code == 200
            dl_md = client.get(r_md.json()["download_url"])
            assert dl_md.status_code == 200
            with zipfile.ZipFile(io.BytesIO(dl_md.content), "r") as zf:
                assert "document.md" in zf.namelist()
                md_text = zf.read("document.md").decode("utf-8")
                assert "standard_code:" in md_text
                assert "$$" in md_text
                assert any(name.startswith("assets/") for name in zf.namelist())

            # 4. Export Sandwich Searchable PDF and verify 3 pages + embedded images + extractable text + bookmarks
            r_sw = client.post(f"/api/projects/{pid}/export/sandwich_pdf")
            assert r_sw.status_code == 200
            dl_sw = client.get(r_sw.json()["download_url"])
            assert dl_sw.status_code == 200
            with fitz.open(stream=dl_sw.content, filetype="pdf") as sdoc:
                assert len(sdoc) == 3
                assert len(sdoc[2].get_images()) >= 1
                assert "技术要求" in sdoc[2].get_text() or "通用技术要求" in sdoc[2].get_text()
                assert len(sdoc.get_toc()) >= 1

            # 5. Export Typst Source Bundle ZIP
            r_typ = client.post(f"/api/projects/{pid}/export/typst_zip")
            assert r_typ.status_code == 200
            dl_typ = client.get(r_typ.json()["download_url"])
            assert dl_typ.status_code == 200
            with zipfile.ZipFile(io.BytesIO(dl_typ.content), "r") as zf:
                assert "main.typ" in zf.namelist()
                assert "README.txt" in zf.namelist()

            # 6. Async export sync execution & batch ZIP export
            test_worker.export_project_sync(pid)
            r_proj = client.get(f"/api/projects/{pid}").json()
            assert r_proj["status"] == "ready"
            assert r_proj["exported_pdf_rel"]

            r_batch = client.post("/api/projects/batch-export", json={"project_ids": [pid], "format": "docx"})
            assert r_batch.status_code == 200
            with zipfile.ZipFile(io.BytesIO(r_batch.content), "r") as zf:
                assert any(name.endswith(".docx") for name in zf.namelist())

            # 7. Storage stats + work cleanup
            dummy_work = store.work_dir(pid) / "dummy_temp.bin"
            dummy_work.write_bytes(b"0" * 1024 * 64)
            r_st = client.get("/api/maintenance/storage")
            assert r_st.status_code == 200
            assert len(r_st.json()["projects"]) == 1

            r_cl = client.post(
                "/api/maintenance/cleanup",
                json={"clean_work": True, "clean_previews": False, "clean_tmp_cache": False, "project_id": pid},
            )
            assert r_cl.status_code == 200
            assert not dummy_work.exists()

            # 8. IR Backup & Restore round-trip
            r_bak = client.get(f"/api/projects/{pid}/backup")
            assert r_bak.status_code == 200
            backup_bytes = r_bak.content

            # Mutate page 2 IR then restore from backup
            ir2 = store.load_page_ir(pid, 2)
            assert ir2 is not None
            orig_first_text = ir2.blocks[0].text
            ir2.blocks[0].text = "CORRUPTED_TEXT"
            store.save_page_ir(pid, ir2)

            r_res = client.post(
                f"/api/projects/{pid}/restore",
                files={"file": ("backup.zip", io.BytesIO(backup_bytes), "application/zip")},
            )
            assert r_res.status_code == 200
            assert r_res.json()["restored_pages"] == 3
            ir2_restored = store.load_page_ir(pid, 2)
            assert ir2_restored is not None
            assert ir2_restored.blocks[0].text == orig_first_text
    finally:
        app.dependency_overrides.clear()
        test_worker.shutdown()
        eng.dispose()
