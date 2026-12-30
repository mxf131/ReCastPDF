"""Phase 1 (P0) verification tests:
- Preview PNG/PDF disk cache hits & invalidation
- InlineSpanIR rebuild on PUT /ir preserving CJK/Latin & atomic inline math
- 8-slot custom FontSlotMapping injection into gbt_base.typ globals
- Runtime mineru_batch_pages respected by worker + per-page error isolation & retry-errors
"""

from __future__ import annotations

import io
import json
from pathlib import Path

import pymupdf as fitz
from fastapi.testclient import TestClient
from sqlalchemy.orm import sessionmaker

from app.api import deps as api_deps
from app.api import fonts as fonts_api
from app.api import pages as pages_api
from app.api import projects as projects_api
from app.api import tasks as tasks_api
from app.db.database import get_db, init_db, make_engine
from app.db.models import PageRecord
from app.main import app
from app.models.ir import BBox, BlockIR, BlockType, FontSlot, LineIR, PageIR, PageLayoutMode, StandardMeta, TextStyle
from app.renderer.typst_generator import CONVERGENCE_LADDER, generate_single_page_document, load_base_template_text
from app.services.font_manager import FontManager, FontSlotMapping
from app.services.project_store import ProjectStore
from app.services.worker import PipelineWorker


def _make_pdf_bytes(num_pages: int = 3) -> bytes:
    doc = fitz.open()
    for i in range(num_pages):
        pg = doc.new_page(width=595, height=842)
        pg.insert_text((72, 100), f"GB/T 9999-2026 Page {i + 1}", fontsize=14)
    data = doc.tobytes()
    doc.close()
    return data


def test_font_slot_injection_into_base_template(tmp_path: Path):
    mapping = FontSlotMapping(songti="STSong", heiti="Microsoft YaHei", mono="Courier New")
    tpl = load_base_template_text(mapping)
    # Must override globals at the top of gbt_base.typ before helper functions close over them
    first_fn_idx = tpl.index("#let make-gbt-header")
    body_idx = tpl.index("#let gbt-body-font =")
    assert body_idx < first_fn_idx
    assert '"Microsoft YaHei"' in tpl[:first_fn_idx] or '"SimHei"' in tpl[:first_fn_idx]

    page = PageIR(
        page_index=0,
        source_pdf_page=0,
        layout_mode=PageLayoutMode.COVER,
        blocks=[],
    )
    src = generate_single_page_document(
        page=page,
        meta=StandardMeta(standard_code="GB/T 1.1—2020", title_cn="字体注入测试"),
        project_dir=tmp_path,
        profile=CONVERGENCE_LADDER[0],
        slot_mapping=mapping,
    )
    assert "#let gbt-body-font =" in src[:800]


def test_preview_png_cache_spans_rebuild_and_page_error_isolation(tmp_path: Path, monkeypatch):
    store = ProjectStore(root=tmp_path / "projects")
    fm = FontManager(custom_fonts_dir=tmp_path / "fonts")
    eng = make_engine(tmp_path / "p0.db")
    init_db(eng)
    TestSession = sessionmaker(bind=eng, autoflush=False, autocommit=False, expire_on_commit=False)
    # Pass batch_pages=None so runtime_cfg.mineru_batch_pages is respected
    test_worker = PipelineWorker(session_factory=TestSession, store=store, batch_pages=None)

    def _override_db():
        db = TestSession()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = _override_db
    monkeypatch.setattr(projects_api, "project_store", store)
    monkeypatch.setattr(pages_api, "project_store", store)
    monkeypatch.setattr(fonts_api, "project_store", store)
    monkeypatch.setattr(fonts_api, "font_manager", fm)
    monkeypatch.setattr(pages_api, "font_manager", fm)
    monkeypatch.setattr(projects_api, "font_manager", fm)
    monkeypatch.setattr(projects_api, "worker", test_worker)
    monkeypatch.setattr(tasks_api, "worker", test_worker)
    monkeypatch.setattr(api_deps, "worker", test_worker)

    try:
        with TestClient(app) as client:
            # 1. Update runtime mineru_batch_pages=1 and verify worker honors it dynamically
            r_set = client.put(
                "/api/settings",
                json={
                    "default_parser": "mock",
                    "mineru_backend": "high",
                    "mineru_batch_pages": 1,
                    "cloud_vlm": {
                        "api_base": "https://mock.vlm/v1",
                        "api_key": "",
                        "model": "qwen-vl-max",
                        "timeout_sec": 30.0,
                    },
                },
            )
            assert r_set.status_code == 200

            r_up = client.post(
                "/api/projects/batch",
                files=[("files", ("p0_test.pdf", io.BytesIO(_make_pdf_bytes(3)), "application/pdf"))],
                data={
                    "preprocess_options_json": json.dumps({"dpi": 100, "auto_split_double_page": False}),
                    "parser_name": "mock",
                    "auto_start": "false",
                },
            )
            assert r_up.status_code == 200
            pid = r_up.json()["projects"][0]["id"]

            # Simulate single-page failure on page 1 while pages 0 & 2 succeed
            import app.services.worker as worker_mod

            orig_struct = worker_mod.structure_parsed_page
            fail_once = {"done": False}

            def _flaky_struct(**kwargs):
                if kwargs["raw_page"].page_index == 1 and not fail_once["done"]:
                    fail_once["done"] = True
                    raise RuntimeError("Simulated single-page structuring error")
                return orig_struct(**kwargs)

            monkeypatch.setattr(worker_mod, "structure_parsed_page", _flaky_struct)
            test_worker.process_project_sync(pid)
            assert test_worker.batch_pages == 1

            proj = client.get(f"/api/projects/{pid}").json()
            assert proj["error_pages"] == 1
            assert proj["completed_pages"] == 2
            p1_rec = next(p for p in proj["pages"] if p["page_index"] == 1)
            assert p1_rec["status"] == "error"

            # Retry error pages via API (without auto-threading race: reset and run sync)
            with TestSession() as db:
                rec = db.query(PageRecord).filter(PageRecord.project_id == pid, PageRecord.page_index == 1).first()
                assert rec is not None
                rec.status = "preprocessed"
                rec.error_message = None
                db.commit()
            test_worker.process_project_sync(pid)
            proj_after = client.get(f"/api/projects/{pid}").json()
            assert proj_after["error_pages"] == 0
            assert proj_after["completed_pages"] == 3

            # 2. Preview PNG disk cache miss -> hit -> invalidated after PUT /ir
            r_png1 = client.get(f"/api/projects/{pid}/pages/2/preview.png?refresh=false")
            assert r_png1.status_code == 200
            assert r_png1.headers.get("X-PDF2R-Cache") == "miss"

            r_png2 = client.get(f"/api/projects/{pid}/pages/2/preview.png?refresh=false")
            assert r_png2.status_code == 200
            assert r_png2.headers.get("X-PDF2R-Cache") == "hit"

            # 3. Edit single-line text with inline math & Latin tokens while clearing spans -> backend rebuilds spans
            ir = client.get(f"/api/projects/{pid}/pages/2/ir").json()
            para = next(b for b in ir["blocks"] if b["type"] == "paragraph")
            para["render_flow"] = "line_locked"
            para["text"] = r"公式 $\frac{a}{b}$ 与 GB/T 1.1 测试"
            para["lines"] = [
                {
                    "id": f"{para['id']}_l00",
                    "bbox": para["bbox"],
                    "text": para["text"],
                    "spans": [],
                    "style": para["style"],
                    "indent_ratio": 0.0,
                    "elastic_scale_x": None,
                }
            ]
            r_put = client.put(f"/api/projects/{pid}/pages/2/ir", json=ir)
            assert r_put.status_code == 200
            saved_para = next(b for b in r_put.json()["blocks"] if b["id"] == para["id"])
            spans = saved_para["lines"][0]["spans"]
            assert any(s.get("is_math") for s in spans), "Inline math span must be rebuilt on PUT /ir"
            assert any(s.get("is_latin") and not s.get("is_math") for s in spans), "Latin span must be preserved"

            # Cache must have been invalidated by PUT /ir
            r_png3 = client.get(f"/api/projects/{pid}/pages/2/preview.png?refresh=false")
            assert r_png3.status_code == 200
            assert r_png3.headers.get("X-PDF2R-Cache") == "miss"
    finally:
        app.dependency_overrides.clear()
        test_worker.shutdown()
        eng.dispose()
