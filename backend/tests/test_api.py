"""FastAPI end-to-end integration tests: batch upload, worker run, IR edit, live preview, VLM refine, and PDF export."""

import io
import json
from pathlib import Path
import httpx
import pymupdf as fitz
from fastapi.testclient import TestClient
from sqlalchemy.orm import sessionmaker

from app.api import deps as api_deps
from app.api import pages as pages_api
from app.api import projects as projects_api
from app.db.database import get_db, init_db, make_engine
from app.main import app
from app.services.cloud_vlm import CloudVLMService
from app.services.project_store import ProjectStore
from app.services.worker import PipelineWorker


def _make_sample_pdf_bytes(num_pages: int = 3) -> bytes:
    doc = fitz.open()
    for i in range(num_pages):
        p = doc.new_page(width=595, height=842)
        p.insert_text((72, 100), f"GB/T 1.1-2020 Sample Page {i + 1}", fontsize=14)
    buf = doc.tobytes()
    doc.close()
    return buf


def test_full_api_workflow(tmp_path: Path, monkeypatch):
    # Isolate DB & project storage inside tmp_path
    store = ProjectStore(root=tmp_path / "projects")
    eng = make_engine(tmp_path / "api_test.db")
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
    monkeypatch.setattr(projects_api, "worker", test_worker)
    monkeypatch.setattr(api_deps, "worker", test_worker)

    # Mock Cloud VLM service
    def _mock_vlm_handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "choices": [
                    {
                        "message": {
                            "content": json.dumps({"text": "经云端多模态精修校对后的精确国标条文内容。"}, ensure_ascii=False)
                        }
                    }
                ],
                "usage": {"total_tokens": 99},
            },
        )

    mock_vlm = CloudVLMService(transport=httpx.MockTransport(_mock_vlm_handler))
    monkeypatch.setattr(pages_api, "cloud_vlm_service", mock_vlm)

    try:
        with TestClient(app) as client:
            # 1. Health check
            r_health = client.get("/api/health")
            assert r_health.status_code == 200
            assert r_health.json()["status"] == "ok"

            # 2. Configure Cloud VLM settings
            r_set = client.put(
                "/api/settings",
                json={
                    "default_parser": "mock",
                    "mineru_backend": "high",
                    "mineru_batch_pages": 4,
                    "cloud_vlm": {
                        "api_base": "https://mock.vlm/v1",
                        "api_key": "sk-test",
                        "model": "qwen-vl-max",
                        "timeout_sec": 30.0,
                    },
                },
            )
            assert r_set.status_code == 200

            # 3. Upload a PDF (auto_start=False so we can drive worker synchronously in test)
            pdf_bytes = _make_sample_pdf_bytes(3)
            r_up = client.post(
                "/api/projects/batch",
                files=[("files", ("GB_T_1_1_2020.pdf", io.BytesIO(pdf_bytes), "application/pdf"))],
                data={
                    "preprocess_options_json": json.dumps({"dpi": 100, "auto_split_double_page": False}),
                    "parser_name": "mock",
                    "auto_start": "false",
                },
            )
            assert r_up.status_code == 200
            pid = r_up.json()["projects"][0]["id"]

            # 4. Run pipeline synchronously
            test_worker.process_project_sync(pid)

            r_proj = client.get(f"/api/projects/{pid}")
            assert r_proj.status_code == 200
            proj_data = r_proj.json()
            assert proj_data["status"] == "ready"
            assert proj_data["total_logical_pages"] == 3
            assert len(proj_data["pages"]) == 3

            # 5. Fetch page 2 IR & live Typst preview PDF
            r_ir = client.get(f"/api/projects/{pid}/pages/2/ir")
            assert r_ir.status_code == 200
            page_ir = r_ir.json()
            assert len(page_ir["blocks"]) >= 4

            r_prev = client.get(f"/api/projects/{pid}/pages/2/preview.pdf?refresh=true")
            assert r_prev.status_code == 200
            assert r_prev.content.startswith(b"%PDF-")

            # 6. Edit a paragraph block and save
            para = next(b for b in page_ir["blocks"] if b["type"] == "paragraph")
            para["text"] = "人工修订后的国标条文内容。"
            r_put = client.put(f"/api/projects/{pid}/pages/2/ir", json=page_ir)
            assert r_put.status_code == 200
            assert r_put.json()["status"] == "reviewed"

            # 7. Cloud VLM region refine on that block
            r_ref = client.post(
                f"/api/projects/{pid}/pages/2/refine",
                json={"mode": "region", "block_id": para["id"], "target_type": "paragraph"},
            )
            assert r_ref.status_code == 200
            assert "云端多模态精修" in r_ref.json()["block"]["text"]

            # 8. Export full vector PDF & verify 1:1 page lock + download
            r_exp = client.post(f"/api/projects/{pid}/export")
            assert r_exp.status_code == 200
            exp = r_exp.json()
            assert exp["page_lock_verified"] is True
            assert exp["expected_pages"] == 3
            assert exp["actual_pages"] == 3

            r_dl = client.get(f"/api/projects/{pid}/export/download")
            assert r_dl.status_code == 200
            assert r_dl.content.startswith(b"%PDF-")
            with fitz.open(stream=r_dl.content, filetype="pdf") as out_doc:
                assert len(out_doc) == 3
                assert "云端多模态精修" in out_doc[2].get_text()
    finally:
        app.dependency_overrides.clear()
        test_worker.shutdown()
        eng.dispose()
