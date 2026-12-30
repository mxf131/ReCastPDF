"""Projects CRUD, batch PDF upload, metadata editing, and full-document vector PDF export."""

from __future__ import annotations

import asyncio
import io
import json
import zipfile
from pathlib import Path
from typing import Literal, Optional

import pymupdf as fitz
from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse, Response
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.api.deps import cloud_vlm_service, worker
from app.db.database import get_db
from app.db.models import PageRecord, ProjectRecord
from app.exporter.docx_exporter import export_project_docx
from app.exporter.markdown_exporter import export_project_markdown_zip
from app.exporter.sandwich_pdf import export_sandwich_pdf
from app.exporter.typst_bundle import export_typst_source_zip
from app.models.ir import BlockType, FontSlot, PreprocessOptions, StandardMeta, TextStyle
from app.parsers.base import get_parser
from app.pipeline.anomaly import detect_page_anomalies
from app.pipeline.gbt_structurer import normalize_formula, parse_html_table, structure_parsed_page
from app.pipeline.line_analyzer import split_inline_spans
from app.pipeline.math_cleaner import sanitize_latex_for_mitex
from app.pipeline.qa_audit import run_project_qa_audit
from app.pipeline.style_harmonizer import harmonize_document_styles
from app.renderer.compiler import export_full_vector_pdf, render_formula_preview_png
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
        "error_pages": sum(1 for p in proj.pages if p.status == "error"),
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


IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".webp", ".bmp", ".tif", ".tiff"}


@router.post("/from-images")
async def create_project_from_images(
    files: list[UploadFile] = File(...),
    project_name: Optional[str] = Form(default=None),
    preprocess_options_json: Optional[str] = Form(default=None),
    parser_name: Optional[str] = Form(default=None),
    auto_start: bool = Form(default=True),
    db: Session = Depends(get_db),
):
    """Assemble uploaded scanned/photographed image pages into a lossless source.pdf project."""
    if not files:
        raise HTTPException(status_code=400, detail="请至少上传一张图片文件")

    runtime = load_runtime_settings(db)
    opts = parse_json_model(PreprocessOptions, preprocess_options_json)
    chosen_parser = (parser_name or runtime.default_parser).strip().lower()

    pid, _ = project_store.create_project_dir()
    pdf_dest = project_store.source_pdf_path(pid)
    doc = fitz.open()
    first_stem = "scanned_images"

    for idx, f in enumerate(files):
        fname = f.filename or f"page_{idx + 1}.png"
        ext = Path(fname).suffix.lower()
        if ext not in IMAGE_EXTS:
            doc.close()
            project_store.delete_project(pid)
            raise HTTPException(status_code=400, detail=f"不支持的图片格式：{fname}")
        if idx == 0:
            first_stem = Path(fname).stem
        raw_bytes = await f.read()
        img_doc = fitz.open(stream=raw_bytes, filetype=ext.lstrip("."))
        pdf_bytes = img_doc.convert_to_pdf()
        img_doc.close()
        page_pdf = fitz.open("pdf", pdf_bytes)
        doc.insert_pdf(page_pdf)
        page_pdf.close()

    doc.save(str(pdf_dest))
    doc.close()

    final_name = (project_name or f"{first_stem} ({len(files)}张图)").strip()[:200]
    project_store.save_preprocess_options(pid, opts)
    project_store.save_meta(pid, StandardMeta())

    rec = ProjectRecord(
        id=pid,
        name=final_name,
        filename=f"{first_stem}.pdf",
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

    return {"project": _serialize_project(rec)}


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


@router.post("/{project_id}/reharmonize")
def reharmonize_project_layout(project_id: str, db: Session = Depends(get_db)):
    """Re-run document-wide typography harmonization, list-marker alignment, and column-rail snapping."""
    proj = db.get(ProjectRecord, project_id)
    if not proj:
        raise HTTPException(status_code=404, detail="项目不存在")
    pages = project_store.list_page_irs(project_id)
    if not pages:
        raise HTTPException(status_code=400, detail="项目尚无已解析页面")

    harmonize_document_styles(pages, project_dir=project_store.project_dir(project_id))
    meta = parse_json_model(StandardMeta, proj.meta_json)
    for p in pages:
        p.anomalies = detect_page_anomalies(p, meta)
        project_store.save_page_ir(project_id, p)
        project_store.invalidate_preview(project_id, p.page_index)
        rec = (
            db.query(PageRecord)
            .filter(PageRecord.project_id == project_id, PageRecord.page_index == p.page_index)
            .first()
        )
        if rec:
            rec.anomaly_count = len(p.anomalies)
    proj.anomaly_pages = sum(1 for p in pages if len(p.anomalies) > 0)
    db.commit()
    return {"project_id": project_id, "harmonized_pages": len(pages)}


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


ExportFormat = Literal["pdf", "docx", "markdown", "sandwich_pdf", "typst_zip"]


def _resolve_export_artifact(project_id: str, proj: ProjectRecord, fmt: ExportFormat, meta: StandardMeta) -> tuple[Path, str]:
    raw_stem = meta.standard_code.replace("/", "-").replace(" ", "_") or Path(proj.filename).stem
    safe_stem = "".join(c if c.isalnum() or c in "-_ .()（）" else "_" for c in raw_stem).strip() or "document"
    out_dir = project_store.project_dir(project_id) / "output"
    out_dir.mkdir(parents=True, exist_ok=True)
    if fmt == "pdf":
        return out_dir / f"{safe_stem}_vector.pdf", "application/pdf"
    if fmt == "docx":
        return out_dir / f"{safe_stem}.docx", "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
    if fmt == "markdown":
        return out_dir / f"{safe_stem}_markdown.zip", "application/zip"
    if fmt == "sandwich_pdf":
        return out_dir / f"{safe_stem}_searchable.pdf", "application/pdf"
    return out_dir / f"{safe_stem}_typst.zip", "application/zip"


def _run_export_by_format(project_id: str, proj: ProjectRecord, fmt: ExportFormat, db: Session) -> tuple[Path, dict]:
    pages = project_store.list_page_irs(project_id)
    if not pages:
        raise HTTPException(status_code=400, detail="项目尚无可导出的已解析页面")
    meta = parse_json_model(StandardMeta, proj.meta_json)
    slot_mapping = font_manager.load_slot_mapping(db)
    pdir = project_store.project_dir(project_id)
    out_path, _media = _resolve_export_artifact(project_id, proj, fmt, meta)

    if fmt == "pdf":
        res = export_full_vector_pdf(pages, meta, pdir, out_path, slot_mapping=slot_mapping)
        for p in pages:
            project_store.save_page_ir(project_id, p)
        proj.exported_pdf_rel = project_store.relpath(project_id, out_path)
        db.commit()
        return out_path, {
            "expected_pages": res.expected_pages,
            "actual_pages": res.actual_pages,
            "page_lock_verified": res.page_lock_verified,
            "bookmark_count": res.bookmark_count,
            "overflow_pages": res.overflow_pages,
        }
    if fmt == "docx":
        info = export_project_docx(pages, meta, pdir, out_path)
        return out_path, info
    if fmt == "markdown":
        info = export_project_markdown_zip(pages, meta, pdir, out_path)
        return out_path, info
    if fmt == "sandwich_pdf":
        info = export_sandwich_pdf(pages, meta, pdir, out_path)
        return out_path, info
    info = export_typst_source_zip(pages, meta, pdir, out_path, slot_mapping=slot_mapping)
    return out_path, info


@router.post("/{project_id}/export-async")
def export_project_pdf_async(project_id: str, db: Session = Depends(get_db)):
    """Queue asynchronous vector PDF compilation with real-time SSE progress."""
    proj = db.get(ProjectRecord, project_id)
    if not proj:
        raise HTTPException(status_code=404, detail="项目不存在")
    if not project_store.list_page_irs(project_id):
        raise HTTPException(status_code=400, detail="项目尚无可导出的已解析页面")
    proj.status = "exporting"
    proj.error_message = None
    db.commit()
    worker.submit_export(project_id)
    return {"project_id": project_id, "status": "exporting"}


@router.post("/{project_id}/export/{fmt}")
def export_project_format(project_id: str, fmt: ExportFormat, db: Session = Depends(get_db)):
    proj = db.get(ProjectRecord, project_id)
    if not proj:
        raise HTTPException(status_code=404, detail="项目不存在")
    out_path, info = _run_export_by_format(project_id, proj, fmt, db)
    return {
        "project_id": project_id,
        "format": fmt,
        "filename": out_path.name,
        "download_url": f"/api/projects/{project_id}/export/{fmt}/download",
        **info,
    }


@router.get("/{project_id}/export/{fmt}/download")
def download_project_format(project_id: str, fmt: ExportFormat, db: Session = Depends(get_db)):
    proj = db.get(ProjectRecord, project_id)
    if not proj:
        raise HTTPException(status_code=404, detail="项目不存在")
    meta = parse_json_model(StandardMeta, proj.meta_json)
    out_path, media_type = _resolve_export_artifact(project_id, proj, fmt, meta)
    if not out_path.exists():
        raise HTTPException(status_code=404, detail="尚未生成该格式导出文件，请先点击导出")
    return FileResponse(path=str(out_path), media_type=media_type, filename=out_path.name)


class BatchExportRequest(BaseModel):
    project_ids: list[str]
    format: ExportFormat = "pdf"


@router.post("/batch-export")
def batch_export_projects_zip(req: BatchExportRequest, db: Session = Depends(get_db)):
    """Export multiple projects in the chosen format and stream a single combined ZIP archive."""
    if not req.project_ids:
        raise HTTPException(status_code=400, detail="请至少选择一个项目")

    buf = io.BytesIO()
    exported_count = 0
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for pid in req.project_ids:
            proj = db.get(ProjectRecord, pid)
            if not proj or not project_store.list_page_irs(pid):
                continue
            out_path, _info = _run_export_by_format(pid, proj, req.format, db)
            if out_path.exists():
                zf.write(out_path, f"{pid}_{out_path.name}")
                exported_count += 1

    if exported_count == 0:
        raise HTTPException(status_code=400, detail="选中的项目均尚无可导出的已解析页面")

    return Response(
        content=buf.getvalue(),
        media_type="application/zip",
        headers={"Content-Disposition": f'attachment; filename="recastpdf_batch_{req.format}.zip"'},
    )


def _norm_title_key(s: str) -> str:
    return "".join(ch for ch in (s or "").lower() if ch.isalnum() or "\u4e00" <= ch <= "\u9fff")


@router.get("/{project_id}/outline")
def get_project_outline(project_id: str, db: Session = Depends(get_db)):
    """Return document heading outline tree + TOC cross-check warnings."""
    proj = db.get(ProjectRecord, project_id)
    if not proj:
        raise HTTPException(status_code=404, detail="项目不存在")

    pages = project_store.list_page_irs(project_id)
    headings: list[dict] = []
    toc_entries: list[dict] = []
    warnings_count = 0

    prev_level: Optional[int] = None
    heading_lookup: list[tuple[str, str, int, Optional[str]]] = []

    for p in pages:
        for blk in sorted(p.blocks, key=lambda b: b.order):
            if blk.type == BlockType.HEADING:
                lvl = blk.heading_level or 1
                item_warnings: list[str] = []
                if prev_level is not None and lvl > prev_level + 1:
                    item_warnings.append(f"书签层级跳级（L{prev_level} → L{lvl}）")
                    warnings_count += 1
                prev_level = lvl
                headings.append(
                    {
                        "page_index": p.page_index,
                        "display_page_num": p.display_page_num,
                        "block_id": blk.id,
                        "text": blk.text,
                        "level": lvl,
                        "clause_number": blk.clause_number,
                        "warnings": item_warnings,
                    }
                )
                heading_lookup.append((_norm_title_key(blk.text), (blk.clause_number or "").strip(), p.page_index, p.display_page_num))
            elif blk.type == BlockType.TOC_ENTRY:
                toc_entries.append(
                    {
                        "page_index": p.page_index,
                        "block_id": blk.id,
                        "text": blk.text,
                        "toc_page_ref": blk.toc_page_ref,
                        "matched_page_index": None,
                        "actual_page_num": None,
                        "mismatch": False,
                    }
                )

    for entry in toc_entries:
        key = _norm_title_key(entry["text"])
        matched = None
        for h_key, h_clause, h_pidx, h_pnum in heading_lookup:
            if key and (key == h_key or key in h_key or h_key in key):
                matched = (h_pidx, h_pnum)
                break
            if h_clause and entry["text"].strip().startswith(h_clause):
                matched = (h_pidx, h_pnum)
                break
        if matched is not None:
            entry["matched_page_index"] = matched[0]
            entry["actual_page_num"] = matched[1]
            ref = (entry["toc_page_ref"] or "").strip()
            actual = (matched[1] or "").strip()
            if ref and actual and ref.upper() != actual.upper():
                entry["mismatch"] = True
                warnings_count += 1

    return {
        "headings": headings,
        "toc_entries": toc_entries,
        "warnings_count": warnings_count,
    }


class FormulaPreviewRequest(BaseModel):
    latex: str


@router.post("/{project_id}/formula-preview")
def preview_single_formula(project_id: str, req: FormulaPreviewRequest, db: Session = Depends(get_db)):
    proj = db.get(ProjectRecord, project_id)
    if not proj:
        raise HTTPException(status_code=404, detail="项目不存在")
    pdir = project_store.project_dir(project_id)
    try:
        png_bytes = render_formula_preview_png(req.latex, project_dir=pdir)
    except Exception as exc:
        raise HTTPException(status_code=422, detail=f"公式语法渲染失败: {exc}")
    return Response(content=png_bytes, media_type="image/png", headers={"Cache-Control": "no-store"})


@router.post("/{project_id}/qa-audit")
def trigger_project_qa_audit(
    project_id: str,
    compute_missing_scores: bool = True,
    db: Session = Depends(get_db),
):
    proj = db.get(ProjectRecord, project_id)
    if not proj:
        raise HTTPException(status_code=404, detail="项目不存在")
    pages = project_store.list_page_irs(project_id)
    if not pages:
        raise HTTPException(status_code=400, detail="项目尚无已解析页面")
    meta = parse_json_model(StandardMeta, proj.meta_json)
    slot_mapping = font_manager.load_slot_mapping(db)
    report = run_project_qa_audit(
        project_id=project_id,
        pages=pages,
        meta=meta,
        store=project_store,
        slot_mapping=slot_mapping,
        compute_missing_scores=compute_missing_scores,
    )
    return report


@router.get("/{project_id}/qa-audit")
def get_project_qa_audit(project_id: str, db: Session = Depends(get_db)):
    proj = db.get(ProjectRecord, project_id)
    if not proj:
        raise HTTPException(status_code=404, detail="项目不存在")
    report_path = project_store.project_dir(project_id) / "qa_report.json"
    if not report_path.exists():
        pages = project_store.list_page_irs(project_id)
        meta = parse_json_model(StandardMeta, proj.meta_json)
        slot_mapping = font_manager.load_slot_mapping(db)
        return run_project_qa_audit(
            project_id=project_id,
            pages=pages,
            meta=meta,
            store=project_store,
            slot_mapping=slot_mapping,
            compute_missing_scores=False,
        )
    return json.loads(report_path.read_text(encoding="utf-8"))


DEFAULT_REFINE_CODES = [
    "low_confidence",
    "garbled_text",
    "complex_table",
    "formula_compile_fallback",
    "text_layer_mismatch",
]


class BatchRefineRequest(BaseModel):
    engine: Literal["local_xhigh", "cloud_vlm"] = "cloud_vlm"
    target_codes: list[str] = Field(default_factory=lambda: list(DEFAULT_REFINE_CODES))
    max_items: int = Field(default=30, ge=1, le=200)
    dry_run: bool = False


@router.post("/{project_id}/batch-refine")
async def batch_refine_project(project_id: str, req: BatchRefineRequest, db: Session = Depends(get_db)):
    """Batch-refine flagged anomaly blocks (Cloud VLM) or flagged pages (local xhigh) with dry_run estimate."""
    proj = db.get(ProjectRecord, project_id)
    if not proj:
        raise HTTPException(status_code=404, detail="项目不存在")

    pages = project_store.list_page_irs(project_id)
    code_set = set(req.target_codes or DEFAULT_REFINE_CODES)
    meta = parse_json_model(StandardMeta, proj.meta_json)
    opts = parse_json_model(PreprocessOptions, proj.preprocess_options_json)
    pdir = project_store.project_dir(project_id)

    if req.engine == "local_xhigh":
        candidate_pages = [
            p
            for p in pages
            if any(a.code in code_set or a.code == "page_overflow" for a in p.anomalies)
        ][: req.max_items]
        if req.dry_run:
            return {
                "dry_run": True,
                "engine": req.engine,
                "candidate_pages": [p.page_index for p in candidate_pages],
                "candidate_count": len(candidate_pages),
            }

        refined_pages: list[int] = []
        if candidate_pages:
            parser_kwargs = {"backend": "xhigh"} if proj.parser_name == "mineru" else {}
            parser = get_parser(proj.parser_name, **parser_kwargs)
            p_indices = [p.page_index for p in candidate_pages]
            p_imgs = [project_store.page_clean_image_path(project_id, idx) for idx in p_indices]
            work_dir = project_store.work_dir(project_id) / "batch_refine_xhigh"
            raw_pages = parser.parse_pages(p_imgs, work_dir, page_indices=p_indices)
            raw_by_idx = {rp.page_index: rp for rp in raw_pages}
            for orig_page in candidate_pages:
                rp = raw_by_idx.get(orig_page.page_index)
                if rp is None:
                    continue
                new_ir, meta = structure_parsed_page(
                    raw_page=rp,
                    source_pdf_page=orig_page.source_pdf_page,
                    split_side=orig_page.split_side,
                    raw_image_path=project_store.page_raw_image_path(project_id, orig_page.page_index),
                    clean_image_path=project_store.page_clean_image_path(project_id, orig_page.page_index),
                    project_dir=pdir,
                    doc_meta=meta,
                    auto_vectorize_line_art=opts.auto_vectorize_line_art,
                    document_profile=opts.document_profile,
                )
                new_ir.anomalies = detect_page_anomalies(new_ir, meta)
                project_store.save_page_ir(project_id, new_ir)
                project_store.invalidate_preview(project_id, orig_page.page_index)
                rec = (
                    db.query(PageRecord)
                    .filter(PageRecord.project_id == project_id, PageRecord.page_index == orig_page.page_index)
                    .first()
                )
                if rec:
                    rec.anomaly_count = len(new_ir.anomalies)
                refined_pages.append(orig_page.page_index)
            proj.meta_json = meta.model_dump_json()
            proj.anomaly_pages = sum(
                1 for p in project_store.list_page_irs(project_id) if len(p.anomalies) > 0
            )
            db.commit()

        return {
            "dry_run": False,
            "engine": req.engine,
            "refined_pages": refined_pages,
            "refined_count": len(refined_pages),
        }

    # Cloud VLM block-level targeted refinement
    candidates: list[tuple[int, str, str]] = []
    seen_pairs: set[tuple[int, str]] = set()
    for p in pages:
        blk_map = {b.id: b for b in p.blocks}
        for a in p.anomalies:
            if a.code in code_set and a.block_id and a.block_id in blk_map:
                pair = (p.page_index, a.block_id)
                if pair not in seen_pairs:
                    seen_pairs.add(pair)
                    candidates.append((p.page_index, a.block_id, blk_map[a.block_id].type.value))
    candidates = candidates[: req.max_items]

    if req.dry_run:
        return {
            "dry_run": True,
            "engine": req.engine,
            "candidate_count": len(candidates),
            "candidate_pages": sorted({c[0] for c in candidates}),
            "candidates": [{"page_index": p, "block_id": b, "type": t} for p, b, t in candidates],
        }

    runtime = load_runtime_settings(db)
    cfg = runtime.cloud_vlm
    if not cfg.api_key.strip():
        raise HTTPException(status_code=400, detail="未配置云端 API Key，请先在设置页填写有效的 API Key")

    sem = asyncio.Semaphore(3)
    page_cache = {p.page_index: p for p in pages}
    touched_pages: set[int] = set()
    refined_count = 0
    failed_count = 0
    total_tokens = 0
    total_latency_ms = 0

    async def _refine_one(p_idx: int, blk_id: str, t_type: str):
        nonlocal refined_count, failed_count, total_tokens, total_latency_ms
        clean_img = project_store.page_clean_image_path(project_id, p_idx)
        page_obj = page_cache.get(p_idx)
        if not clean_img.exists() or page_obj is None:
            failed_count += 1
            return
        blk = next((b for b in page_obj.blocks if b.id == blk_id), None)
        if blk is None:
            failed_count += 1
            return
        async with sem:
            try:
                res = await cloud_vlm_service.refine_region(clean_img, blk.bbox, t_type, cfg)
                payload = res["result"]
                if t_type == "table":
                    html = str(payload.get("html") or "")
                    cap = str(payload.get("caption") or (blk.table.caption if blk.table else ""))
                    notes = list(payload.get("notes") or [])
                    blk.table = parse_html_table(html, caption=cap, notes=notes)
                elif t_type == "formula":
                    norm, fkind = normalize_formula(str(payload.get("latex") or ""))
                    blk.text = sanitize_latex_for_mitex(norm)
                    blk.formula_kind = payload.get("formula_kind") or fkind  # type: ignore[assignment]
                else:
                    blk.text = str(payload.get("text") or blk.text)
                    if payload.get("font_slot") in [fs.value for fs in FontSlot]:
                        blk.style.font_slot = FontSlot(payload["font_slot"])
                    if blk.lines:
                        if len(blk.lines) == 1:
                            blk.lines[0].text = blk.text
                            blk.lines[0].spans = split_inline_spans(blk.text)
                        else:
                            blk.render_flow = "block_flow"
                blk.confidence = 0.99
                blk.source = "cloud_vlm"
                refined_count += 1
                total_latency_ms += int(res.get("latency_ms", 0))
                usage = res.get("usage") or {}
                total_tokens += int(usage.get("total_tokens", 0) or 0)
                touched_pages.add(p_idx)
            except Exception:
                failed_count += 1

    await asyncio.gather(*(_refine_one(p_idx, blk_id, t_type) for p_idx, blk_id, t_type in candidates))

    for p_idx in sorted(touched_pages):
        p_obj = page_cache[p_idx]
        p_obj.anomalies = detect_page_anomalies(p_obj, meta)
        project_store.save_page_ir(project_id, p_obj)
        project_store.invalidate_preview(project_id, p_idx)
        rec = (
            db.query(PageRecord)
            .filter(PageRecord.project_id == project_id, PageRecord.page_index == p_idx)
            .first()
        )
        if rec:
            rec.anomaly_count = len(p_obj.anomalies)

    proj.anomaly_pages = sum(1 for p in page_cache.values() if len(p.anomalies) > 0)
    db.commit()

    return {
        "dry_run": False,
        "engine": req.engine,
        "refined_count": refined_count,
        "failed_count": failed_count,
        "touched_pages": sorted(touched_pages),
        "total_tokens": total_tokens,
        "total_latency_ms": total_latency_ms,
    }
