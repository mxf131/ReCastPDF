"""Persistent application settings helper backed by SQLite app_settings table."""

from __future__ import annotations

import json
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.config import settings
from app.db.models import AppSettingRecord
from app.services.cloud_vlm import CloudVLMConfig


class AppRuntimeSettings(BaseModel):
    default_parser: str = settings.default_parser
    mineru_backend: str = settings.mineru_backend
    mineru_batch_pages: int = settings.mineru_batch_pages
    cloud_vlm: CloudVLMConfig = CloudVLMConfig(
        api_base=settings.cloud_api_base,
        api_key=settings.cloud_api_key,
        model=settings.cloud_model,
        timeout_sec=settings.cloud_timeout_sec,
    )


SETTINGS_ROW_KEY = "runtime_settings_v1"


def load_runtime_settings(db: Session) -> AppRuntimeSettings:
    rec = db.get(AppSettingRecord, SETTINGS_ROW_KEY)
    if not rec:
        return AppRuntimeSettings()
    try:
        return AppRuntimeSettings.model_validate(json.loads(rec.value))
    except Exception:
        return AppRuntimeSettings()


def save_runtime_settings(db: Session, new_settings: AppRuntimeSettings) -> AppRuntimeSettings:
    payload = new_settings.model_dump_json()
    rec = db.get(AppSettingRecord, SETTINGS_ROW_KEY)
    if rec:
        rec.value = payload
    else:
        db.add(AppSettingRecord(key=SETTINGS_ROW_KEY, value=payload))
    db.commit()
    return new_settings
