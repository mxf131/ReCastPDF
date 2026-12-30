"""Task queue control (pause/resume/retry) and Server-Sent Events (SSE) progress streaming."""

from __future__ import annotations

import asyncio
import json
from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import StreamingResponse
from sqlalchemy.orm import Session

from app.api.deps import worker
from app.db.database import get_db
from app.db.models import PageRecord, ProjectRecord


router = APIRouter(prefix="/api/tasks", tags=["tasks"])


@router.post("/{project_id}/pause")
def pause_task(project_id: str, db: Session = Depends(get_db)):
    proj = db.get(ProjectRecord, project_id)
    if not proj:
        raise HTTPException(status_code=404, detail="项目不存在")
    worker.request_pause(project_id)
    if proj.status in ("queued", "preprocessing", "parsing"):
        proj.status = "paused"
        db.commit()
    return {"project_id": project_id, "status": proj.status}


@router.post("/{project_id}/resume")
def resume_task(project_id: str, db: Session = Depends(get_db)):
    proj = db.get(ProjectRecord, project_id)
    if not proj:
        raise HTTPException(status_code=404, detail="项目不存在")
    proj.status = "queued"
    proj.error_message = None
    db.commit()
    worker.submit(project_id)
    return {"project_id": project_id, "status": "queued"}


@router.post("/{project_id}/retry-errors")
def retry_error_pages(project_id: str, db: Session = Depends(get_db)):
    proj = db.get(ProjectRecord, project_id)
    if not proj:
        raise HTTPException(status_code=404, detail="项目不存在")
    err_pages = (
        db.query(PageRecord)
        .filter(PageRecord.project_id == project_id, PageRecord.status == "error")
        .all()
    )
    for p in err_pages:
        p.status = "preprocessed"
        p.error_message = None
    proj.status = "queued"
    proj.error_message = None
    db.commit()
    worker.submit(project_id)
    return {"project_id": project_id, "retried_pages": len(err_pages), "status": "queued"}


@router.get("/{project_id}/events")
async def stream_task_events(project_id: str):
    q = worker.events.subscribe(project_id)

    async def event_gen():
        try:
            yield f"data: {json.dumps({'event': 'connected', 'project_id': project_id})}\n\n"
            while True:
                try:
                    msg = await asyncio.wait_for(q.get(), timeout=15.0)
                    yield f"data: {json.dumps(msg, ensure_ascii=False)}\n\n"
                except asyncio.TimeoutError:
                    yield ": keepalive\n\n"
        finally:
            worker.events.unsubscribe(project_id, q)

    return StreamingResponse(event_gen(), media_type="text/event-stream")
