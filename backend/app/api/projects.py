"""Projects CRUD, batch PDF upload, metadata editing, and full-document vector PDF export."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Optional

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.api.deps import worker
from app.db.database import get_db
from app.db.models import PageRecord, ProjectRecord
from app.models.ir import BlockType, PreprocessOptions, StandardMeta, TextStyle
from app.renderer.compiler import export_full_vector_pdf
from app.services.font_manager import font_manager
from app.services.project_store import parse_json_model, project_store
from app.services.settings_service import load_runtime_settings


router = APIRouter(prefix="/api/projects", tags=["projects"])


def _serialize_project(proj: ProjectRecord, include_pages: bool = False) -> dict:
    data = {
        "id": proj.id,
        "name": proj.name,
        "filename": proj.filename,
        "status": proj.status,
        "parser_name": proj.parser_name,
        "total_source_pages": proj.total_source_pages,
        "total_logical_pages": proj.total_logical_pages,
        "completed_pages": proj.completed_pages,
        "anomaly_pages": proj.anomaly_pages,
        "preprocess_options": parse_json_model(PreprocessOptions, proj.preprocess_options_json).model_dump(),
        "meta": parse_json_model(StandardMeta, proj.meta_json).model_dump(),
        "exported_pdf_rel": proj.exported_pdf_rel,
        "error_message": proj.error_message,
        "created_at": proj.created_at.isoformat() if proj.created_at else None,
        "updated_at": proj.updated_at.isoformat() if proj.updated_at else None,
    }
    if include_pages:
        data["pages"] = [
            {
                "page_index": p.page_index,
                "source_pdf_page": p.source_pdf_page,
                "split_side": p.split_side,
                "status": p.status,
                "display_page_num": p.display_page_num,
                "layout_mode": p.layout_mode,
                "anomaly_count": p.anomaly_count,
                "has_overflow": bool(p.has_overflow),
                "error_message": p.error_message,
            }
            for p in proj.pages
        ]
    return data


@router.get("")
def list_projects(db: Session = Depends(get_db)):
    rows = db.query(ProjectRecord).order_by(ProjectRecord.created_at.desc()).all()
    return {"projects": [_serialize_project(r, include_pages=False) for r in rows]}


@router.post("/batch")
async def create_projects_batch(
    files: list[UploadFile] = File(...),
    preprocess_options_json: Optional[str] = Form(default=None),
    parser_name: Optional[str] = Form(default=None),
    auto_start: bool = Form(default=True),
    db: Session = Depends(get_db),
):
    if not files:
        raise HTTPException(status_code=400, detail="请至少上传一个 PDF 文件")

    runtime = load_runtime_settings(db)
    opts = parse_json_model(PreprocessOptions, preprocess_options_json)
    chosen_parser = (parser_name or runtime.default_parser).strip().lower()

    created: list[dict] = []
    for f in files:
        fname = f.filename or "document.pdf"
        if not fname.lower().endswith(".pdf"):
            raise HTTPException(status_code=400, detail=f"仅支持 PDF 文件：{fname}")
        pid, _ = project_store.create_project_dir()
        pdf_dest = project_store.source_pdf_path(pid)
        content = await f.read()
        pdf_dest.write_bytes(content)
        project_store.save_preprocess_options(pid, opts)
        project_store.save_meta(pid, StandardMeta())

        rec = ProjectRecord(
            id=pid,
            name=Path(fname).stem,
            filename=fname,
            status="queued" if auto_start else "paused",
            parser_name=chosen_parser,
            preprocess_options_json=opts.model_dump_json(),
            meta_json=StandardMeta().model_dump_json(),
        )
        db.add(rec)
        db.commit()
        db.refresh(rec)

        if auto_start:
            worker.submit(pid)
        created.append(_serialize_project(rec))

    return {"projects": created}


@router.get("/{project_id}")
def get_project(project_id: str, db: Session = Depends(get_db)):
    proj = db.get(ProjectRecord, project_id)
    if not proj:
        raise HTTPException(status_code=404, detail="项目不存在")
    return _serialize_project(proj, include_pages=True)


@router.put("/{project_id}/meta")
def update_project_meta(project_id: str, meta: StandardMeta, db: Session = Depends(get_db)):
    proj = db.get(ProjectRecord, project_id)
    if not proj:
        raise HTTPException(status_code=404, detail="项目不存在")
    project_store.save_meta(project_id, meta)
    proj.meta_json = meta.model_dump_json()
    if meta.standard_code:
        proj.name = f"{meta.standard_code} {meta.title_cn}".strip()[:200]
    db.commit()
    # Invalidate previews because headers/cover depend on project metadata
    for p in proj.pages:
        project_store.invalidate_preview(project_id, p.page_index)
    return {"meta": meta.model_dump()}


@router.delete("/{project_id}")
def delete_project(project_id: str, db: Session = Depends(get_db)):
    proj = db.get(ProjectRecord, project_id)
    if not proj:
        raise HTTPException(status_code=404, detail="项目不存在")
    worker.request_pause(project_id)
    db.delete(proj)
    db.commit()
    project_store.delete_project(project_id)
    return {"deleted": True, "project_id": project_id}


@router.post("/{project_id}/export")
def export_project_pdf(project_id: str, db: Session = Depends(get_db)):
    proj = db.get(ProjectRecord, project_id)
    if not proj:
        raise HTTPException(status_code=404, detail="项目不存在")

    pages = project_store.list_page_irs(project_id)
    if not pages:
        raise HTTPException(status_code=400, detail="项目尚无可导出的已解析页面")

    meta = parse_json_model(StandardMeta, proj.meta_json)
    slot_mapping = font_manager.load_slot_mapping(db)
    pdir = project_store.project_dir(project_id)
    stem = meta.standard_code.replace("/", "-").replace(" ", "_") or Path(proj.filename).stem
    out_path = project_store.output_pdf_path(project_id, stem=stem)

    res = export_full_vector_pdf(pages, meta, pdir, out_path, slot_mapping=slot_mapping)

    # Persist updated convergence/overflow flags back to disk & SQLite
    for p in pages:
        project_store.save_page_ir(project_id, p)
        rec = (
            db.query(PageRecord)
            .filter(PageRecord.project_id == project_id, PageRecord.page_index == p.page_index)
            .first()
        )
        if rec:
            rec.anomaly_count = len(p.anomalies)
            rec.has_overflow = 1 if any(a.code == "page_overflow" for a in p.anomalies) else 0

    proj.exported_pdf_rel = project_store.relpath(project_id, out_path)
    proj.anomaly_pages = sum(1 for p in pages if len(p.anomalies) > 0)
    db.commit()

    return {
        "project_id": project_id,
        "download_url": f"/api/projects/{project_id}/export/download",
        "expected_pages": res.expected_pages,
        "actual_pages": res.actual_pages,
        "page_lock_verified": res.page_lock_verified,
        "bookmark_count": res.bookmark_count,
        "overflow_pages": res.overflow_pages,
    }


class StyleBrushRequest(BaseModel):
    scope: str = "page"  # "page" | "document"
    page_index: Optional[int] = None
    target_block_type: BlockType
    heading_level: Optional[int] = None
    style: TextStyle


@router.post("/{project_id}/apply-style-brush")
def apply_style_brush(project_id: str, req: StyleBrushRequest, db: Session = Depends(get_db)):
    """Batch-apply a chosen TextStyle to matching blocks on current page or entire document."""
    proj = db.get(ProjectRecord, project_id)
    if not proj:
        raise HTTPException(status_code=404, detail="项目不存在")

    if req.scope == "page" and req.page_index is not None:
        ir = project_store.load_page_ir(project_id, req.page_index)
        target_pages = [ir] if ir is not None else []
    else:
        target_pages = project_store.list_page_irs(project_id)

    updated_blocks = 0
    touched_pages = 0
    for page in target_pages:
        changed = False
        for blk in page.blocks:
            if blk.type != req.target_block_type:
                continue
            if req.target_block_type == BlockType.HEADING and req.heading_level is not None:
                if blk.heading_level != req.heading_level:
                    continue
            blk.style = req.style.model_copy(deep=True)
            for ln in blk.lines:
                ln.style = req.style.model_copy(deep=True)
            updated_blocks += 1
            changed = True
        if changed:
            project_store.save_page_ir(project_id, page)
            project_store.invalidate_preview(project_id, page.page_index)
            touched_pages += 1

    return {"updated_blocks": updated_blocks, "touched_pages": touched_pages}


@router.get("/{project_id}/export/download")
def download_exported_pdf(project_id: str, db: Session = Depends(get_db)):
    proj = db.get(ProjectRecord, project_id)
    if not proj or not proj.exported_pdf_rel:
        raise HTTPException(status_code=404, detail="尚未生成导出 PDF，请先点击导出")
    pdf_path = project_store.resolve_rel(project_id, proj.exported_pdf_rel)
    if not pdf_path.exists():
        raise HTTPException(status_code=404, detail="导出文件不存在，请重新导出")
    return FileResponse(
        path=str(pdf_path),
        media_type="application/pdf",
        filename=pdf_path.name,
    )
