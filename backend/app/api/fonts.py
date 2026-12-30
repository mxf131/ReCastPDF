"""Custom fonts upload/listing, 8-slot print typography mapping, and RTX 5070 classifier retraining APIs."""

from __future__ import annotations

import threading
from fastapi import APIRouter, Depends, File, HTTPException, UploadFile
from sqlalchemy.orm import Session

from app.db.database import get_db
from app.db.models import ProjectRecord
from app.services.font_manager import FontSlotMapping, SLOT_LABELS_CN, font_manager
from app.services.project_store import project_store
from app.vision.font_classifier import font_classifier
from app.vision.train_font_classifier import train_font_classifier


router = APIRouter(prefix="/api/fonts", tags=["fonts"])

_retrain_lock = threading.Lock()
_retrain_state: dict = {
    "running": False,
    "epoch": 0,
    "total_epochs": 0,
    "current_metrics": {},
    "last_result": None,
    "last_error": None,
}


@router.get("")
def get_fonts_info(db: Session = Depends(get_db)):
    mapping = font_manager.load_slot_mapping(db)
    return {
        "slot_mapping": mapping.model_dump(),
        "slot_labels": {k.value: v for k, v in SLOT_LABELS_CN.items()},
        "custom_fonts": font_manager.list_custom_font_files(),
        "available_families": font_manager.list_available_families(),
        "classifier": {
            **font_classifier.get_status(),
            "retraining": _retrain_state["running"],
            "epoch": _retrain_state["epoch"],
            "total_epochs": _retrain_state["total_epochs"],
            "current_metrics": _retrain_state["current_metrics"],
            "last_error": _retrain_state["last_error"],
        },
    }


@router.post("/upload")
async def upload_custom_font(file: UploadFile = File(...)):
    try:
        content = await file.read()
        saved = font_manager.save_uploaded_font(file.filename or "font.ttf", content)
        return {
            "uploaded": saved,
            "available_families": font_manager.list_available_families(refresh=True),
        }
    except ValueError as ve:
        raise HTTPException(status_code=400, detail=str(ve))


@router.delete("/{filename}")
def delete_custom_font(filename: str):
    try:
        ok = font_manager.delete_custom_font(filename)
        if not ok:
            raise HTTPException(status_code=404, detail="字体文件不存在")
        return {"deleted": True, "filename": filename}
    except ValueError as ve:
        raise HTTPException(status_code=400, detail=str(ve))


@router.put("/slots")
def update_font_slots(mapping: FontSlotMapping, db: Session = Depends(get_db)):
    saved = font_manager.save_slot_mapping(db, mapping)
    # Invalidate cached page previews so updated typography takes effect immediately
    for proj in db.query(ProjectRecord).all():
        for p in proj.pages:
            project_store.invalidate_preview(proj.id, p.page_index)
    return {"slot_mapping": saved.model_dump()}


@router.post("/retrain")
def trigger_classifier_retrain(epochs: int = 16, samples_per_class: int = 1600):
    with _retrain_lock:
        if _retrain_state["running"]:
            return {"started": False, "message": "字体分类器正在训练中"}
        _retrain_state["running"] = True
        _retrain_state["epoch"] = 0
        _retrain_state["total_epochs"] = epochs
        _retrain_state["current_metrics"] = {}
        _retrain_state["last_error"] = None

    def _on_progress(epoch: int, total: int, metrics: dict) -> None:
        _retrain_state["epoch"] = epoch
        _retrain_state["total_epochs"] = total
        _retrain_state["current_metrics"] = metrics

    def _run():
        try:
            res = train_font_classifier(
                epochs=epochs,
                samples_per_class=samples_per_class,
                progress_cb=_on_progress,
            )
            _retrain_state["last_result"] = res
        except Exception as exc:
            _retrain_state["last_error"] = str(exc)
        finally:
            _retrain_state["running"] = False

    threading.Thread(target=_run, daemon=True, name="pdf2r-font-train").start()
    return {"started": True, "message": "已启动后台 GPU 字体分类器微调任务"}
