"""Application settings and Cloud VLM connection testing APIs."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from app.api.deps import cloud_vlm_service
from app.db.database import get_db
from app.services.cloud_vlm import CLOUD_PROVIDER_PRESETS, CloudVLMConfig
from app.services.settings_service import AppRuntimeSettings, load_runtime_settings, save_runtime_settings


router = APIRouter(prefix="/api/settings", tags=["settings"])


@router.get("")
def get_settings(db: Session = Depends(get_db)):
    rt = load_runtime_settings(db)
    return {
        "settings": rt.model_dump(),
        "presets": CLOUD_PROVIDER_PRESETS,
    }


@router.put("")
def update_settings(payload: AppRuntimeSettings, db: Session = Depends(get_db)):
    saved = save_runtime_settings(db, payload)
    return {"settings": saved.model_dump()}


@router.post("/test-cloud")
async def test_cloud_connection(cfg: CloudVLMConfig):
    try:
        res = await cloud_vlm_service.test_connection(cfg)
        return res
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc))
