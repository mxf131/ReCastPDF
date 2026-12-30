"""Shared API runtime dependencies (singleton worker & cloud VLM client)."""

from __future__ import annotations

from app.db.database import SessionLocal
from app.services.cloud_vlm import CloudVLMService
from app.services.project_store import project_store
from app.services.worker import PipelineWorker


worker = PipelineWorker(session_factory=SessionLocal, store=project_store)
cloud_vlm_service = CloudVLMService()
