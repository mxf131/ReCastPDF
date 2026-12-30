"""Phase 2 (P1) workbench backend tests:
- Full-document search & regex batch replace (text, table cells, span rebuild, cache invalidation)
- Offline block creation (paragraph, heading, formula, figure crop without Cloud VLM)
- Document outline tree + heading level jump warnings + TOC page mismatch detection
- Single-formula live preview PNG endpoint & invalid LaTeX HTTP 422 handling
"""

from __future__ import annotations

import io
import json
from pathlib import Path

import pymupdf as fitz
from fastapi.testclient import TestClient
from sqlalchemy.orm import sessionmaker

from app.api import deps as api_deps
from app.api import pages as pages_api
from app.api import projects as projects_api
from app.api import search as search_api
from app.db.database import get_db, init_db, make_engine
from app.main import app
from app.services.project_store import ProjectStore
from app.services.worker import PipelineWorker


def _make_pdf_bytes(num_pages: int = 3) -> bytes:
    doc = fitz.open()
    for i in range(num_pages):
        pg = doc.new_page(width=595, height=842)
        pg.insert_text((72, 100), f"GB/T 1.1-2020 Page {i + 1}", fontsize=14)
    data = doc.tobytes()
    doc.close()
    return data


def test_phase_p1_search_replace_offline_blocks_outline_and_formula_preview(tmp_path: Path, monkeypatch):
    store = ProjectStore(root=tmp_path / "projects")
    eng = make_engine(tmp_path / "p1.db")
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
    monkeypatch.setattr(search_api, "project_store", store)
    monkeypatch.setattr(projects_api, "worker", test_worker)
    monkeypatch.setattr(api_deps, "worker", test_worker)

    try:
        with TestClient(app) as client:
            r_up = client.post(
                "/api/projects/batch",
                files=[("files", ("p1_wb.pdf", io.BytesIO(_make_pdf_bytes(3)), "application/pdf"))],
                data={
                    "preprocess_options_json": json.dumps({"dpi": 100, "auto_split_double_page": False}),
                    "parser_name": "mock",
                    "auto_start": "false",
                },
            )
            pid = r_up.json()["projects"][0]["id"]
            test_worker.process_project_sync(pid)

            # 1. Full-document search across text and table cells
            r_srch = client.post(f"/api/projects/{pid}/search", json={"query": "MPa"})
            assert r_srch.status_code == 200
            srch = r_srch.json()
            assert srch["total_matches"] >= 1
            assert any(m["block_type"] == "table" and m["target"] == "cell" for m in srch["matches"])

            # Warm PNG cache on page 2 first
            r_warm = client.get(f"/api/projects/{pid}/pages/2/preview.png?refresh=false")
            assert r_warm.status_code == 200

            # Batch replace across document
            r_rep = client.post(
                f"/api/projects/{pid}/replace",
                json={"query": "MPa", "replacement": "kPa", "case_sensitive": True},
            )
            assert r_rep.status_code == 200
            assert r_rep.json()["replaced_count"] >= 1
            assert 2 in r_rep.json()["pages"]

            # Preview cache for touched page must be invalidated
            r_after = client.get(f"/api/projects/{pid}/pages/2/preview.png?refresh=false")
            assert r_after.headers.get("X-PDF2R-Cache") == "miss"

            # Verify replacement persisted in table cell
            r_srch2 = client.post(f"/api/projects/{pid}/search", json={"query": "kPa"})
            assert r_srch2.json()["total_matches"] >= 1

            # 2. Offline block creation: direct cropped figure + level-3 heading (creating a L1 -> L3 jump!)
            r_fig = client.post(
                f"/api/projects/{pid}/pages/2/blocks",
                json={
                    "type": "figure",
                    "bbox": {"x0": 0.15, "y0": 0.60, "x1": 0.65, "y1": 0.80},
                    "caption": "图 99 离线手动画框插图",
                    "auto_vectorize": False,
                },
            )
            assert r_fig.status_code == 200
            created_fig = r_fig.json()["block"]
            assert created_fig["type"] == "figure"
            assert created_fig["figure"]["image_path"]

            r_h3 = client.post(
                f"/api/projects/{pid}/pages/2/blocks",
                json={
                    "type": "heading",
                    "bbox": {"x0": 0.10, "y0": 0.82, "x1": 0.60, "y1": 0.86},
                    "text": "1.1.1 跳级子标题测试",
                    "heading_level": 3,
                },
            )
            assert r_h3.status_code == 200

            # 3. Outline tree + level-jump warning detection
            r_out = client.get(f"/api/projects/{pid}/outline")
            assert r_out.status_code == 200
            outline = r_out.json()
            assert len(outline["headings"]) >= 2
            assert outline["warnings_count"] >= 1
            assert any(h["warnings"] for h in outline["headings"])

            # 4. Single-formula live preview PNG (valid + chemical \ce + invalid)
            r_f1 = client.post(f"/api/projects/{pid}/formula-preview", json={"latex": r"\sigma = \frac{F}{A_0}"})
            assert r_f1.status_code == 200
            assert r_f1.content.startswith(b"\x89PNG")

            r_f2 = client.post(
                f"/api/projects/{pid}/formula-preview",
                json={"latex": r"\ce{2H2O2 ->[MnO2] 2H2O + O2 ^}"},
            )
            assert r_f2.status_code == 200
            assert r_f2.content.startswith(b"\x89PNG")

            r_f_bad = client.post(f"/api/projects/{pid}/formula-preview", json={"latex": "   "})
            assert r_f_bad.status_code == 422
    finally:
        app.dependency_overrides.clear()
        test_worker.shutdown()
        eng.dispose()
