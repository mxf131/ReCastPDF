"""Per-page workbench APIs: scan images, block-level IR editing, live Typst preview, and Cloud VLM refine."""

from __future__ import annotations

import uuid
from typing import Literal, Optional

import cv2
from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import FileResponse, Response
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.api.deps import cloud_vlm_service
from app.db.database import get_db
from app.db.models import PageRecord, ProjectRecord
from app.models.ir import (
    BBox,
    BlockIR,
    BlockType,
    FontSlot,
    PageIR,
    PreprocessOptions,
    StandardMeta,
)
from app.parsers.base import RawParsedPage
from app.pipeline.anomaly import detect_page_anomalies
from app.pipeline.figures import extract_figure_assets
from app.pipeline.gbt_structurer import normalize_formula, parse_html_table, structure_parsed_page
from app.pipeline.line_analyzer import split_inline_spans
from app.renderer.compiler import (
    compile_single_page_with_convergence,
    compute_overlay_alignment_score,
    render_pdf_bytes_to_png,
    update_page_overflow_anomalies,
)
from app.services.font_manager import font_manager
from app.services.project_store import parse_json_model, project_store
from app.services.settings_service import load_runtime_settings


router = APIRouter(prefix="/api/projects/{project_id}/pages", tags=["pages"])


def _sync_page_record(db: Session, project_id: str, page_ir: PageIR) -> None:
    rec = (
        db.query(PageRecord)
        .filter(PageRecord.project_id == project_id, PageRecord.page_index == page_ir.page_index)
        .first()
    )
    if rec:
        rec.status = page_ir.status
        rec.display_page_num = page_ir.display_page_num
        rec.layout_mode = page_ir.layout_mode.value
        rec.anomaly_count = len(page_ir.anomalies)
        rec.has_overflow = 1 if any(a.code == "page_overflow" for a in page_ir.anomalies) else 0
    proj = db.get(ProjectRecord, project_id)
    if proj:
        all_pages = db.query(PageRecord).filter(PageRecord.project_id == project_id).all()
        proj.anomaly_pages = sum(1 for p in all_pages if p.anomaly_count > 0 or p.has_overflow > 0)
    db.commit()


@router.get("/{page_index}/image")
def get_page_image(
    project_id: str,
    page_index: int,
    variant: Literal["clean", "raw"] = Query(default="clean"),
):
    path = (
        project_store.page_clean_image_path(project_id, page_index)
        if variant == "clean"
        else project_store.page_raw_image_path(project_id, page_index)
    )
    if not path.exists():
        raise HTTPException(status_code=404, detail="页面图像不存在")
    return FileResponse(str(path), media_type="image/png")


@router.get("/{page_index}/ir")
def get_page_ir(project_id: str, page_index: int):
    ir = project_store.load_page_ir(project_id, page_index)
    if not ir:
        raise HTTPException(status_code=404, detail="页面结构化 IR 不存在")
    return ir.model_dump()


@router.put("/{page_index}/ir")
def update_page_ir(
    project_id: str,
    page_index: int,
    updated: PageIR,
    db: Session = Depends(get_db),
):
    proj = db.get(ProjectRecord, project_id)
    if not proj:
        raise HTTPException(status_code=404, detail="项目不存在")
    updated.page_index = page_index

    # Re-parse table HTML if user edited HTML directly
    for blk in updated.blocks:
        if blk.type == BlockType.TABLE and blk.table and blk.table.html and not blk.table.rows:
            blk.table = parse_html_table(blk.table.html, caption=blk.table.caption, notes=blk.table.notes)
        elif blk.type == BlockType.FORMULA and blk.text:
            norm, fkind = normalize_formula(blk.text)
            blk.text = norm
            blk.formula_kind = fkind  # type: ignore[arg-type]

    meta = parse_json_model(StandardMeta, proj.meta_json)
    updated.anomalies = detect_page_anomalies(updated, meta)
    if updated.status == "parsed":
        updated.status = "reviewed"

    project_store.save_page_ir(project_id, updated)
    project_store.invalidate_preview(project_id, page_index)
    _sync_page_record(db, project_id, updated)
    return updated.model_dump()


@router.get("/{page_index}/preview.pdf")
def get_page_preview_pdf(
    project_id: str,
    page_index: int,
    refresh: bool = Query(default=False),
    db: Session = Depends(get_db),
):
    proj = db.get(ProjectRecord, project_id)
    if not proj:
        raise HTTPException(status_code=404, detail="项目不存在")
    page_ir = project_store.load_page_ir(project_id, page_index)
    if not page_ir:
        raise HTTPException(status_code=404, detail="页面 IR 不存在")

    preview_path = project_store.page_preview_pdf_path(project_id, page_index)
    if preview_path.exists() and not refresh:
        return Response(
            content=preview_path.read_bytes(),
            media_type="application/pdf",
            headers={
                "X-PDF2R-Convergence-Level": str(page_ir.convergence_level),
                "X-PDF2R-Overflow-Warning": "1" if any(a.code == "page_overflow" for a in page_ir.anomalies) else "0",
                "Cache-Control": "no-store",
            },
        )

    meta = parse_json_model(StandardMeta, proj.meta_json)
    slot_mapping = font_manager.load_slot_mapping(db)
    pdir = project_store.project_dir(project_id)
    res = compile_single_page_with_convergence(page_ir, meta, pdir, slot_mapping=slot_mapping)
    update_page_overflow_anomalies(page_ir, res)
    project_store.save_page_ir(project_id, page_ir)
    _sync_page_record(db, project_id, page_ir)

    preview_path.parent.mkdir(parents=True, exist_ok=True)
    preview_path.write_bytes(res.pdf_bytes)

    return Response(
        content=res.pdf_bytes,
        media_type="application/pdf",
        headers={
            "X-PDF2R-Convergence-Level": str(res.convergence_level),
            "X-PDF2R-Overflow-Warning": "1" if res.overflow_warning else "0",
            "X-PDF2R-Force-Scale": f"{res.force_fit_scale:.2f}" if res.force_fit_scale else "",
            "Cache-Control": "no-store",
        },
    )


@router.get("/{page_index}/preview.png")
def get_page_preview_png(
    project_id: str,
    page_index: int,
    refresh: bool = Query(default=False),
    width: int = Query(default=1240, ge=400, le=2480),
    db: Session = Depends(get_db),
):
    """Render compiled single-page vector PDF to pixel-matched PNG for Overlay Diff inspection."""
    proj = db.get(ProjectRecord, project_id)
    if not proj:
        raise HTTPException(status_code=404, detail="项目不存在")
    page_ir = project_store.load_page_ir(project_id, page_index)
    if not page_ir:
        raise HTTPException(status_code=404, detail="页面 IR 不存在")

    preview_pdf_path = project_store.page_preview_pdf_path(project_id, page_index)
    if not preview_pdf_path.exists() or refresh:
        meta = parse_json_model(StandardMeta, proj.meta_json)
        slot_mapping = font_manager.load_slot_mapping(db)
        pdir = project_store.project_dir(project_id)
        res = compile_single_page_with_convergence(page_ir, meta, pdir, slot_mapping=slot_mapping)
        update_page_overflow_anomalies(page_ir, res)
        project_store.save_page_ir(project_id, page_ir)
        _sync_page_record(db, project_id, page_ir)
        preview_pdf_path.parent.mkdir(parents=True, exist_ok=True)
        preview_pdf_path.write_bytes(res.pdf_bytes)

    pdf_bytes = preview_pdf_path.read_bytes()
    png_bytes = render_pdf_bytes_to_png(pdf_bytes, target_width=width)

    align_score = ""
    clean_img_path = project_store.page_clean_image_path(project_id, page_index)
    if clean_img_path.exists():
        clean_bgr = cv2.imread(str(clean_img_path))
        if clean_bgr is not None:
            align_score = f"{compute_overlay_alignment_score(clean_bgr, png_bytes):.3f}"

    return Response(
        content=png_bytes,
        media_type="image/png",
        headers={
            "X-PDF2R-Alignment-Score": align_score,
            "Cache-Control": "no-store",
        },
    )


class RefineRequest(BaseModel):
    mode: Literal["region", "full_page"] = "region"
    block_id: Optional[str] = None
    bbox: Optional[BBox] = None
    target_type: str = "paragraph"


@router.post("/{page_index}/refine")
async def refine_page_with_cloud_vlm(
    project_id: str,
    page_index: int,
    req: RefineRequest,
    db: Session = Depends(get_db),
):
    proj = db.get(ProjectRecord, project_id)
    if not proj:
        raise HTTPException(status_code=404, detail="项目不存在")
    page_ir = project_store.load_page_ir(project_id, page_index)
    if not page_ir:
        raise HTTPException(status_code=404, detail="页面 IR 不存在")

    runtime = load_runtime_settings(db)
    cfg = runtime.cloud_vlm
    clean_img = project_store.page_clean_image_path(project_id, page_index)
    raw_img = project_store.page_raw_image_path(project_id, page_index)
    if not clean_img.exists():
        raise HTTPException(status_code=404, detail="页面清洗图像不存在")

    meta = parse_json_model(StandardMeta, proj.meta_json)
    opts = parse_json_model(PreprocessOptions, proj.preprocess_options_json)
    pdir = project_store.project_dir(project_id)

    try:
        if req.mode == "full_page":
            raw_blocks, info = await cloud_vlm_service.refine_full_page(clean_img, cfg)
            rp = RawParsedPage(
                page_index=page_index,
                width=float(page_ir.width_px),
                height=float(page_ir.height_px),
                blocks=raw_blocks,
            )
            new_ir, updated_meta = structure_parsed_page(
                raw_page=rp,
                source_pdf_page=page_ir.source_pdf_page,
                split_side=page_ir.split_side,
                raw_image_path=raw_img,
                clean_image_path=clean_img,
                project_dir=pdir,
                doc_meta=meta,
                auto_vectorize_line_art=opts.auto_vectorize_line_art,
            )
            for b in new_ir.blocks:
                b.source = "cloud_vlm"
            new_ir.anomalies = detect_page_anomalies(new_ir, updated_meta)
            project_store.save_page_ir(project_id, new_ir)
            project_store.save_meta(project_id, updated_meta)
            project_store.invalidate_preview(project_id, page_index)
            proj.meta_json = updated_meta.model_dump_json()
            _sync_page_record(db, project_id, new_ir)
            return {"page": new_ir.model_dump(), "meta": updated_meta.model_dump(), "info": info}

        # Region refinement (existing block or newly drawn bbox)
        target_block = next((b for b in page_ir.blocks if req.block_id and b.id == req.block_id), None)
        bbox = req.bbox or (target_block.bbox if target_block else None)
        if bbox is None:
            raise HTTPException(status_code=400, detail="局部精修需要提供 block_id 或 bbox")

        t_type = req.target_type or (target_block.type.value if target_block else "paragraph")
        if t_type == "cover":
            res = await cloud_vlm_service.refine_region(clean_img, bbox, "cover", cfg)
            merged_meta = meta.model_copy(update={k: v for k, v in res["result"].items() if v})
            project_store.save_meta(project_id, merged_meta)
            proj.meta_json = merged_meta.model_dump_json()
            page_ir.anomalies = detect_page_anomalies(page_ir, merged_meta)
            project_store.save_page_ir(project_id, page_ir)
            project_store.invalidate_preview(project_id, page_index)
            _sync_page_record(db, project_id, page_ir)
            return {"page": page_ir.model_dump(), "meta": merged_meta.model_dump(), "info": res}

        res = await cloud_vlm_service.refine_region(clean_img, bbox, t_type, cfg)
        payload = res["result"]

        if target_block is None:
            btype = BlockType(t_type) if t_type in [e.value for e in BlockType] else BlockType.PARAGRAPH
            target_block = BlockIR(
                id=f"p{page_index:04d}_c{uuid.uuid4().hex[:6]}",
                type=btype,
                bbox=bbox,
                order=len(page_ir.blocks),
                source="cloud_vlm",
            )
            page_ir.blocks.append(target_block)

        if t_type == "table":
            target_block.type = BlockType.TABLE
            html = str(payload.get("html") or "")
            caption = str(payload.get("caption") or (target_block.table.caption if target_block.table else ""))
            notes = list(payload.get("notes") or [])
            target_block.table = parse_html_table(html, caption=caption, notes=notes)
        elif t_type == "formula":
            target_block.type = BlockType.FORMULA
            raw_latex = str(payload.get("latex") or "")
            norm, fkind = normalize_formula(raw_latex)
            target_block.text = norm
            target_block.formula_kind = payload.get("formula_kind") or fkind  # type: ignore[assignment]
            target_block.formula_number = payload.get("formula_number") or target_block.formula_number
        else:
            target_block.text = str(payload.get("text") or "")
            # Apply optional cloud VLM style hints if returned
            if payload.get("font_slot") in [fs.value for fs in FontSlot]:
                target_block.style.font_slot = FontSlot(payload["font_slot"])
            if isinstance(payload.get("bold"), bool):
                target_block.style.bold = payload["bold"]
            if isinstance(payload.get("italic"), bool):
                target_block.style.italic = payload["italic"]
            if payload.get("align") in ("left", "center", "right", "justify"):
                target_block.style.align = payload["align"]
            if target_block.lines:
                # Update spans cleanly if single-line block or switch to block_flow if text changed substantially
                if len(target_block.lines) == 1:
                    target_block.lines[0].text = target_block.text
                    target_block.lines[0].spans = split_inline_spans(target_block.text)
                    target_block.lines[0].style = target_block.style.model_copy(deep=True)
                else:
                    target_block.render_flow = "block_flow"

        target_block.confidence = 0.99
        target_block.source = "cloud_vlm"
        page_ir.anomalies = detect_page_anomalies(page_ir, meta)
        project_store.save_page_ir(project_id, page_ir)
        project_store.invalidate_preview(project_id, page_index)
        _sync_page_record(db, project_id, page_ir)
        return {"page": page_ir.model_dump(), "block": target_block.model_dump(), "info": res}

    except ValueError as ve:
        raise HTTPException(status_code=400, detail=str(ve))
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"云端 VLM 精修失败: {exc}")


class ReextractFigureRequest(BaseModel):
    block_id: str
    auto_vectorize: bool = True


@router.post("/{page_index}/reextract-figure")
def reextract_figure_asset(
    project_id: str,
    page_index: int,
    req: ReextractFigureRequest,
    db: Session = Depends(get_db),
):
    page_ir = project_store.load_page_ir(project_id, page_index)
    if not page_ir:
        raise HTTPException(status_code=404, detail="页面 IR 不存在")
    blk = next((b for b in page_ir.blocks if b.id == req.block_id), None)
    if not blk:
        raise HTTPException(status_code=404, detail="块不存在")

    raw_bgr = cv2.imread(str(project_store.page_raw_image_path(project_id, page_index)))
    clean_bgr = cv2.imread(str(project_store.page_clean_image_path(project_id, page_index)))
    if clean_bgr is None:
        raise HTTPException(status_code=404, detail="页面图像不存在")
    if raw_bgr is None:
        raw_bgr = clean_bgr

    pdir = project_store.project_dir(project_id)
    caption = blk.figure.caption if blk.figure else blk.text
    blk.type = BlockType.FIGURE
    blk.figure = extract_figure_assets(
        raw_page_bgr=raw_bgr,
        clean_page_bgr=clean_bgr,
        bbox=blk.bbox,
        figures_dir=project_store.figures_dir(project_id),
        project_dir=pdir,
        fig_id=f"p{page_index:04d}_{blk.id}",
        caption=caption,
        auto_vectorize=req.auto_vectorize,
    )
    project_store.save_page_ir(project_id, page_ir)
    project_store.invalidate_preview(project_id, page_index)
    _sync_page_record(db, project_id, page_ir)
    return {"page": page_ir.model_dump(), "block": blk.model_dump()}
