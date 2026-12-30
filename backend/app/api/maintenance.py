"""Storage inspection, temporary cache cleanup, and project IR backup/restore APIs."""

from __future__ import annotations

import io
import json
import shutil
import zipfile
from pathlib import Path
from typing import Optional

from fastapi import APIRouter, Depends, File, HTTPException, UploadFile
from fastapi.responses import Response
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.config import settings
from app.db.database import get_db
from app.db.models import PageRecord, ProjectRecord
from app.models.ir import PageIR, PreprocessOptions, StandardMeta
from app.services.project_store import project_store


router = APIRouter(tags=["maintenance"])


def _dir_size_bytes(path: Path) -> int:
    if not path.exists():
        return 0
    total = 0
    for p in path.rglob("*"):
        if p.is_file():
            try:
                total += p.stat().st_size
            except OSError:
                pass
    return total


def _to_mb(size_bytes: int) -> float:
    return round(size_bytes / (1024.0 * 1024.0), 2)


@router.get("/api/maintenance/storage")
def get_storage_stats(db: Session = Depends(get_db)):
    cache_root = settings.cache_root
    cache_breakdown = {}
    cache_total = 0
    if cache_root.exists():
        for child in sorted(cache_root.iterdir()):
            if child.is_dir():
                sz = _dir_size_bytes(child)
                cache_breakdown[child.name] = _to_mb(sz)
                cache_total += sz

    projects_list = []
    projects_total = 0
    reclaimable_work = 0
    for proj in db.query(ProjectRecord).order_by(ProjectRecord.created_at.desc()).all():
        pdir = project_store.project_dir(proj.id)
        work_sz = _dir_size_bytes(pdir / "work")
        pages_sz = _dir_size_bytes(pdir / "pages")
        preview_sz = _dir_size_bytes(pdir / "preview")
        output_sz = _dir_size_bytes(pdir / "output")
        total_sz = _dir_size_bytes(pdir)
        projects_total += total_sz
        if proj.status not in ("queued", "preprocessing", "parsing", "exporting"):
            reclaimable_work += work_sz
        projects_list.append(
            {
                "id": proj.id,
                "name": proj.name,
                "status": proj.status,
                "work_mb": _to_mb(work_sz),
                "pages_mb": _to_mb(pages_sz),
                "preview_mb": _to_mb(preview_sz),
                "output_mb": _to_mb(output_sz),
                "total_mb": _to_mb(total_sz),
            }
        )

    tmp_sz = _dir_size_bytes(cache_root / "tmp")
    return {
        "cache_total_mb": _to_mb(cache_total),
        "cache_breakdown_mb": cache_breakdown,
        "projects_total_mb": _to_mb(projects_total),
        "reclaimable_mb": _to_mb(reclaimable_work + tmp_sz),
        "projects": projects_list,
    }


class CleanupRequest(BaseModel):
    clean_work: bool = True
    clean_previews: bool = False
    clean_tmp_cache: bool = True
    project_id: Optional[str] = None


@router.post("/api/maintenance/cleanup")
def run_storage_cleanup(req: CleanupRequest, db: Session = Depends(get_db)):
    freed = 0
    cleaned_projects = 0

    query = db.query(ProjectRecord)
    if req.project_id:
        query = query.filter(ProjectRecord.id == req.project_id)

    for proj in query.all():
        if proj.status in ("queued", "preprocessing", "parsing", "exporting"):
            continue
        pdir = project_store.project_dir(proj.id)
        touched = False
        if req.clean_work:
            wdir = pdir / "work"
            if wdir.exists():
                sz = _dir_size_bytes(wdir)
                shutil.rmtree(wdir, ignore_errors=True)
                wdir.mkdir(parents=True, exist_ok=True)
                freed += sz
                touched = True
        if req.clean_previews:
            prdir = pdir / "preview"
            if prdir.exists():
                sz = _dir_size_bytes(prdir)
                shutil.rmtree(prdir, ignore_errors=True)
                prdir.mkdir(parents=True, exist_ok=True)
                freed += sz
                touched = True
        if touched:
            cleaned_projects += 1

    if req.clean_tmp_cache:
        tdir = settings.cache_root / "tmp"
        if tdir.exists():
            sz = _dir_size_bytes(tdir)
            for child in list(tdir.iterdir()):
                try:
                    if child.is_dir():
                        shutil.rmtree(child, ignore_errors=True)
                    else:
                        child.unlink(missing_ok=True)
                except OSError:
                    pass
            after_sz = _dir_size_bytes(tdir)
            freed += max(0, sz - after_sz)

    return {
        "freed_mb": _to_mb(freed),
        "cleaned_projects": cleaned_projects,
    }


@router.get("/api/projects/{project_id}/backup")
def download_project_ir_backup(project_id: str, db: Session = Depends(get_db)):
    """Export a compact ZIP snapshot of project metadata & all edited PageIR JSON files."""
    proj = db.get(ProjectRecord, project_id)
    if not proj:
        raise HTTPException(status_code=404, detail="项目不存在")
    pdir = project_store.project_dir(project_id)
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for fname in ("meta.json", "preprocess_options.json", "qa_report.json"):
            fp = pdir / fname
            if fp.exists():
                zf.write(fp, fname)
        ir_dir = pdir / "ir"
        if ir_dir.exists():
            for fp in sorted(ir_dir.glob("page_*.json")):
                zf.write(fp, f"ir/{fp.name}")

    safe_name = "".join(c if c.isalnum() or c in "-_." else "_" for c in proj.name)[:60] or project_id
    return Response(
        content=buf.getvalue(),
        media_type="application/zip",
        headers={"Content-Disposition": f'attachment; filename="{safe_name}_ir_backup.zip"'},
    )


@router.post("/api/projects/{project_id}/restore")
async def restore_project_ir_backup(
    project_id: str,
    file: UploadFile = File(...),
    db: Session = Depends(get_db),
):
    """Restore PageIR & StandardMeta from an exported IR backup ZIP snapshot."""
    proj = db.get(ProjectRecord, project_id)
    if not proj:
        raise HTTPException(status_code=404, detail="项目不存在")

    raw_bytes = await file.read()
    try:
        zf = zipfile.ZipFile(io.BytesIO(raw_bytes), "r")
    except zipfile.BadZipFile:
        raise HTTPException(status_code=400, detail="上传文件不是有效的 ZIP 备份包")

    restored_pages = 0
    with zf:
        if "meta.json" in zf.namelist():
            meta = StandardMeta.model_validate_json(zf.read("meta.json").decode("utf-8"))
            project_store.save_meta(project_id, meta)
            proj.meta_json = meta.model_dump_json()
        if "preprocess_options.json" in zf.namelist():
            opts = PreprocessOptions.model_validate_json(zf.read("preprocess_options.json").decode("utf-8"))
            project_store.save_preprocess_options(project_id, opts)
            proj.preprocess_options_json = opts.model_dump_json()

        for member in sorted(zf.namelist()):
            if not member.startswith("ir/page_") or not member.endswith(".json"):
                continue
            page_ir = PageIR.model_validate_json(zf.read(member).decode("utf-8"))
            project_store.save_page_ir(project_id, page_ir)
            project_store.invalidate_preview(project_id, page_ir.page_index)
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
            restored_pages += 1

    all_pages = db.query(PageRecord).filter(PageRecord.project_id == project_id).all()
    proj.anomaly_pages = sum(1 for p in all_pages if p.anomaly_count > 0 or p.has_overflow > 0)
    db.commit()
    return {"restored_pages": restored_pages, "project_id": project_id}
