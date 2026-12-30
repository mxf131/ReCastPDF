"""Phase 3 (P2) accuracy & QA tests:
- Multi-column XY-Cut reading order sorting
- Hybrid PDF native text layer extraction & numeric discrepancy cross-check
- Photo shadow removal + 90-degree rotation + single-page repreprocess & local reparse
- Full-document QA audit (clause/figure/page sequence gaps + alignment scores)
- Batch refine dry_run & execution (both local_xhigh and cloud_vlm)
"""

from __future__ import annotations

import io
import json
from pathlib import Path

import cv2
import httpx
import numpy as np
import pymupdf as fitz
from fastapi.testclient import TestClient
from sqlalchemy.orm import sessionmaker

from app.api import deps as api_deps
from app.api import pages as pages_api
from app.api import projects as projects_api
from app.db.database import get_db, init_db, make_engine
from app.main import app
from app.models.ir import AnomalyFlag, BBox, BlockIR, BlockType, PageIR, StandardMeta
from app.parsers.base import RawBlock
from app.pipeline.hybrid_pdf import cross_check_page_with_native_text, extract_native_text_blocks
from app.pipeline.preprocess import remove_page_shadow, rotate_image_90
from app.pipeline.qa_audit import run_project_qa_audit
from app.pipeline.reading_order import sort_blocks_reading_order
from app.services.cloud_vlm import CloudVLMService
from app.services.project_store import ProjectStore
from app.services.worker import PipelineWorker


def test_xy_cut_two_column_reading_order():
    # Full-width banner heading -> two parallel columns (left 1,2,3; right 4,5,6) -> full-width footer
    blocks = [
        RawBlock(kind="title", bbox=BBox(x0=0.10, y0=0.08, x1=0.90, y1=0.14), text="TOP_BANNER"),
        RawBlock(kind="text", bbox=BBox(x0=0.54, y0=0.18, x1=0.92, y1=0.25), text="R1"),
        RawBlock(kind="text", bbox=BBox(x0=0.08, y0=0.20, x1=0.46, y1=0.28), text="L1"),
        RawBlock(kind="text", bbox=BBox(x0=0.54, y0=0.30, x1=0.92, y1=0.38), text="R2"),
        RawBlock(kind="text", bbox=BBox(x0=0.08, y0=0.31, x1=0.46, y1=0.39), text="L2"),
        RawBlock(kind="text", bbox=BBox(x0=0.08, y0=0.42, x1=0.46, y1=0.50), text="L3"),
        RawBlock(kind="text", bbox=BBox(x0=0.54, y0=0.44, x1=0.92, y1=0.52), text="R3"),
        RawBlock(kind="text", bbox=BBox(x0=0.10, y0=0.60, x1=0.90, y1=0.68), text="BOTTOM_SPAN"),
    ]
    ordered = sort_blocks_reading_order(blocks)
    texts = [b.text for b in ordered]
    assert texts == ["TOP_BANNER", "L1", "L2", "L3", "R1", "R2", "R3", "BOTTOM_SPAN"]


def test_hybrid_pdf_native_text_cross_check(tmp_path: Path):
    pdf_path = tmp_path / "hybrid.pdf"
    doc = fitz.open()
    pg = doc.new_page(width=595, height=842)
    pg.insert_text((72, 140), "Test pressure shall be 50.5 kPa at 45.0 C for 10 min.", fontsize=12)
    doc.save(str(pdf_path))
    doc.close()

    native = extract_native_text_blocks(pdf_path, 0, split_side="full")
    assert len(native) >= 1
    nb = native[0]["bbox"]

    # Simulate an OCR block with a wrong decimal (505 kPa instead of 50.5 kPa)
    page = PageIR(
        page_index=0,
        source_pdf_page=0,
        blocks=[
            BlockIR(
                id="b1",
                type=BlockType.PARAGRAPH,
                bbox=BBox(x0=nb[0], y0=nb[1], x1=nb[2], y1=nb[3]),
                text="Test pressure shall be 505 kPa at 45.0 C for 10 min.",
            )
        ],
    )
    flags = cross_check_page_with_native_text(page, native)
    assert len(flags) == 1
    assert flags[0].code == "text_layer_mismatch"
    assert flags[0].block_id == "b1"


def test_shadow_removal_and_rotation():
    # Create an uneven shaded document image (darker on left, bright on right) with crisp black text stripe
    h, w = 300, 400
    grad = np.linspace(145, 250, w, dtype=np.float32)[None, :].repeat(h, axis=0)
    img = np.stack([grad, grad, grad], axis=-1).astype(np.uint8)
    cv2.rectangle(img, (40, 120), (360, 140), (15, 15, 15), -1)

    flat = remove_page_shadow(img)
    # Background on left should be significantly brightened while dark stripe stays dark
    assert float(flat[40, 40].mean()) > 210.0
    assert float(flat[130, 100].mean()) < 60.0

    rot = rotate_image_90(img, 90)
    assert rot.shape[:2] == (w, h)


def test_qa_audit_repreprocess_reparse_and_batch_refine_api(tmp_path: Path, monkeypatch):
    store = ProjectStore(root=tmp_path / "projects")
    eng = make_engine(tmp_path / "p2.db")
    init_db(eng)
    TestSession = sessionmaker(bind=eng, autoflush=False, autocommit=False, expire_on_commit=False)
    test_worker = PipelineWorker(session_factory=TestSession, store=store, batch_pages=2)

    def _override_db():
        db = TestSession()
        try:
            yield db
        finally:
            db.close()

    def _mock_vlm(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "choices": [
                    {
                        "message": {
                            "content": json.dumps({"text": "批量云端精修校正后的准确条文。"}, ensure_ascii=False)
                        }
                    }
                ],
                "usage": {"total_tokens": 120},
            },
        )

    mock_vlm = CloudVLMService(transport=httpx.MockTransport(_mock_vlm))

    app.dependency_overrides[get_db] = _override_db
    monkeypatch.setattr(projects_api, "project_store", store)
    monkeypatch.setattr(pages_api, "project_store", store)
    monkeypatch.setattr(projects_api, "worker", test_worker)
    monkeypatch.setattr(api_deps, "worker", test_worker)
    monkeypatch.setattr(projects_api, "cloud_vlm_service", mock_vlm)
    monkeypatch.setattr(pages_api, "cloud_vlm_service", mock_vlm)

    try:
        with TestClient(app) as client:
            client.put(
                "/api/settings",
                json={
                    "default_parser": "mock",
                    "mineru_backend": "high",
                    "mineru_batch_pages": 4,
                    "cloud_vlm": {
                        "api_base": "https://mock.vlm/v1",
                        "api_key": "sk-batch-test",
                        "model": "qwen-vl-max",
                        "timeout_sec": 30.0,
                    },
                },
            )

            doc = fitz.open()
            for i in range(4):
                pg = doc.new_page(width=595, height=842)
                pg.insert_text((72, 100), f"GB/T 1.1-2020 Page {i + 1}", fontsize=14)
            pdf_bytes = doc.tobytes()
            doc.close()

            r_up = client.post(
                "/api/projects/batch",
                files=[("files", ("p2_qa.pdf", io.BytesIO(pdf_bytes), "application/pdf"))],
                data={
                    "preprocess_options_json": json.dumps({"dpi": 100, "auto_split_double_page": False}),
                    "parser_name": "mock",
                    "auto_start": "false",
                },
            )
            pid = r_up.json()["projects"][0]["id"]
            test_worker.process_project_sync(pid)

            # Inject a clause gap (1 -> 3) & low_confidence anomaly to exercise QA + batch refine
            ir3 = store.load_page_ir(pid, 3)
            assert ir3 is not None
            for b in ir3.blocks:
                if b.type == BlockType.HEADING:
                    b.clause_number = "3"
                    b.text = "3 跳号测试章节"
                if b.type == BlockType.PARAGRAPH:
                    b.confidence = 0.55
            ir3.anomalies.append(
                AnomalyFlag(
                    code="low_confidence",
                    severity="warning",
                    message="测试低置信度块",
                    block_id=next(b.id for b in ir3.blocks if b.type == BlockType.PARAGRAPH),
                )
            )
            store.save_page_ir(pid, ir3)

            # 1. QA Audit detects clause gap and computes alignment scores
            r_qa = client.post(f"/api/projects/{pid}/qa-audit?compute_missing_scores=true")
            assert r_qa.status_code == 200
            qa = r_qa.json()
            assert qa["total_pages"] == 4
            assert 0 <= qa["health_score"] <= 100
            assert any("跳号" in g["message"] for g in qa["global_issues"])

            # 2. Batch refine dry_run + real execution (Cloud VLM)
            r_dry = client.post(
                f"/api/projects/{pid}/batch-refine",
                json={"engine": "cloud_vlm", "dry_run": True},
            )
            assert r_dry.status_code == 200
            assert r_dry.json()["candidate_count"] >= 1

            r_run = client.post(
                f"/api/projects/{pid}/batch-refine",
                json={"engine": "cloud_vlm", "target_codes": ["low_confidence"], "dry_run": False},
            )
            assert r_run.status_code == 200
            assert r_run.json()["refined_count"] == 1
            assert r_run.json()["total_tokens"] == 120

            # 3. Single-page repreprocess with rotation + local reparse
            r_rep = client.post(
                f"/api/projects/{pid}/pages/2/repreprocess",
                json={"photo_enhance": True, "rotate_deg": 90, "auto_reparse": False},
            )
            assert r_rep.status_code == 200
            assert r_rep.json()["page"]["width_px"] > r_rep.json()["page"]["height_px"]

            r_reparse = client.post(f"/api/projects/{pid}/pages/2/reparse", json={"effort": "xhigh"})
            assert r_reparse.status_code == 200
            assert r_reparse.json()["effort"] == "xhigh"
    finally:
        app.dependency_overrides.clear()
        test_worker.shutdown()
        eng.dispose()
