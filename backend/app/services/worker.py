"""Resumable background task worker with per-page checkpointing and SSE progress broadcasting."""

from __future__ import annotations

import asyncio
import json
import threading
import traceback
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any, Callable, Optional

import cv2
import pymupdf as fitz
from sqlalchemy.orm import Session, sessionmaker

from app.config import settings
from app.db.models import PageRecord, ProjectRecord
from app.models.ir import PageIR, PreprocessOptions, StandardMeta
from app.parsers.base import get_parser
from app.pipeline.anomaly import detect_page_anomalies
from app.pipeline.gbt_structurer import structure_parsed_page
from app.pipeline.preprocess import detect_and_split_double_page, preprocess_single_image, rasterize_pdf_page
from app.pipeline.style_harmonizer import harmonize_document_styles
from app.services.project_store import ProjectStore, parse_json_model, project_store


class TaskEventBus:
    """In-process pub/sub bus for SSE real-time progress notifications."""

    def __init__(self) -> None:
        self._subscribers: dict[str, set[asyncio.Queue]] = {}
        self._lock = threading.Lock()
        self._loop: Optional[asyncio.AbstractEventLoop] = None

    def bind_loop(self, loop: asyncio.AbstractEventLoop) -> None:
        self._loop = loop

    def subscribe(self, project_id: str) -> asyncio.Queue:
        q: asyncio.Queue = asyncio.Queue(maxsize=200)
        with self._lock:
            self._subscribers.setdefault(project_id, set()).add(q)
        return q

    def unsubscribe(self, project_id: str, q: asyncio.Queue) -> None:
        with self._lock:
            if project_id in self._subscribers:
                self._subscribers[project_id].discard(q)

    def publish(self, project_id: str, payload: dict[str, Any]) -> None:
        with self._lock:
            queues = list(self._subscribers.get(project_id, ()))
        if not queues:
            return
        for q in queues:
            if self._loop and self._loop.is_running():
                self._loop.call_soon_threadsafe(self._safe_put, q, payload)
            else:
                self._safe_put(q, payload)

    @staticmethod
    def _safe_put(q: asyncio.Queue, payload: dict[str, Any]) -> None:
        try:
            q.put_nowait(payload)
        except asyncio.QueueFull:
            pass


class PipelineWorker:
    """Single-GPU sequential job runner with pause/resume and crash-safe per-page checkpointing."""

    def __init__(
        self,
        session_factory: sessionmaker,
        store: ProjectStore | None = None,
        batch_pages: int | None = None,
    ) -> None:
        self.session_factory = session_factory
        self.store = store or project_store
        self.batch_pages = batch_pages or settings.mineru_batch_pages
        self.events = TaskEventBus()
        self._executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="pdf2r-gpu-worker")
        self._pause_flags: dict[str, threading.Event] = {}
        self._active_lock = threading.Lock()
        self._queued_ids: set[str] = set()

    def submit(self, project_id: str) -> None:
        with self._active_lock:
            if project_id in self._queued_ids:
                return
            self._queued_ids.add(project_id)
            flag = self._pause_flags.setdefault(project_id, threading.Event())
            flag.clear()
        self._executor.submit(self._run_project_wrapper, project_id)

    def request_pause(self, project_id: str) -> None:
        with self._active_lock:
            flag = self._pause_flags.setdefault(project_id, threading.Event())
            flag.set()

    def is_paused(self, project_id: str) -> bool:
        flag = self._pause_flags.get(project_id)
        return bool(flag and flag.is_set())

    def shutdown(self) -> None:
        for flag in self._pause_flags.values():
            flag.set()
        self._executor.shutdown(wait=False)

    def _run_project_wrapper(self, project_id: str) -> None:
        try:
            self.process_project_sync(project_id)
        finally:
            with self._active_lock:
                self._queued_ids.discard(project_id)

    def process_project_sync(
        self,
        project_id: str,
        stop_after_parsed_count: Optional[int] = None,
    ) -> None:
        """Execute preprocessing + batched parsing with per-page checkpointing.

        `stop_after_parsed_count` is an optional testing hook to simulate mid-run interruption.
        """
        db: Session = self.session_factory()
        try:
            proj = db.get(ProjectRecord, project_id)
            if not proj:
                return

            opts = parse_json_model(PreprocessOptions, proj.preprocess_options_json)
            meta = parse_json_model(StandardMeta, proj.meta_json)
            source_pdf = self.store.source_pdf_path(project_id)
            if not source_pdf.exists():
                proj.status = "error"
                proj.error_message = f"Source PDF missing: {source_pdf}"
                db.commit()
                return

            # ---------- Stage 1: Preprocess (skip already preprocessed pages) ----------
            existing_pages = (
                db.query(PageRecord)
                .filter(PageRecord.project_id == project_id)
                .order_by(PageRecord.page_index.asc())
                .all()
            )
            if not existing_pages:
                proj.status = "preprocessing"
                proj.error_message = None
                db.commit()
                self._emit(project_id, "preprocessing", proj)

                logical_idx = 0
                with fitz.open(source_pdf) as doc:
                    proj.total_source_pages = len(doc)
                    db.commit()
                    for src_idx in range(len(doc)):
                        if self.is_paused(project_id):
                            proj.status = "paused"
                            db.commit()
                            self._emit(project_id, "paused", proj)
                            return

                        raw_full = rasterize_pdf_page(doc, src_idx, dpi=opts.dpi)
                        halves = detect_and_split_double_page(raw_full, enabled=opts.auto_split_double_page)
                        for side, raw_half in halves:
                            clean_half, _skew = preprocess_single_image(raw_half, opts)
                            raw_path = self.store.page_raw_image_path(project_id, logical_idx)
                            clean_path = self.store.page_clean_image_path(project_id, logical_idx)
                            cv2.imwrite(str(raw_path), raw_half)
                            cv2.imwrite(str(clean_path), clean_half)

                            h_px, w_px = clean_half.shape[:2]
                            pdir = self.store.project_dir(project_id)
                            stub_ir = PageIR(
                                page_index=logical_idx,
                                source_pdf_page=src_idx,
                                split_side=side,
                                width_px=w_px,
                                height_px=h_px,
                                raw_image_rel=raw_path.resolve().relative_to(pdir.resolve()).as_posix(),
                                clean_image_rel=clean_path.resolve().relative_to(pdir.resolve()).as_posix(),
                                status="preprocessed",
                            )
                            self.store.save_page_ir(project_id, stub_ir)

                            db.add(
                                PageRecord(
                                    project_id=project_id,
                                    page_index=logical_idx,
                                    source_pdf_page=src_idx,
                                    split_side=side,
                                    status="preprocessed",
                                )
                            )
                            logical_idx += 1

                        proj.total_logical_pages = logical_idx
                        db.commit()
                        self._emit(
                            project_id,
                            "preprocessing",
                            proj,
                            extra={"source_page": src_idx + 1, "total_source_pages": proj.total_source_pages},
                        )

            # ---------- Stage 2: Batched Parsing + Structuring + Checkpointing ----------
            proj.status = "parsing"
            proj.error_message = None
            db.commit()
            self._emit(project_id, "parsing", proj)

            pending_records = (
                db.query(PageRecord)
                .filter(
                    PageRecord.project_id == project_id,
                    PageRecord.status.in_(["pending", "preprocessed", "error"]),
                )
                .order_by(PageRecord.page_index.asc())
                .all()
            )

            from app.services.settings_service import load_runtime_settings

            runtime_cfg = load_runtime_settings(db)
            parser_kwargs = {"backend": runtime_cfg.mineru_backend} if proj.parser_name == "mineru" else {}
            parser = get_parser(proj.parser_name, **parser_kwargs)
            pdir = self.store.project_dir(project_id)
            parsed_this_run = 0

            for start in range(0, len(pending_records), self.batch_pages):
                if self.is_paused(project_id):
                    proj.status = "paused"
                    db.commit()
                    self._emit(project_id, "paused", proj)
                    return

                batch = pending_records[start : start + self.batch_pages]
                if stop_after_parsed_count is not None:
                    remaining_allowed = stop_after_parsed_count - parsed_this_run
                    if remaining_allowed <= 0:
                        proj.status = "paused"
                        db.commit()
                        return
                    batch = batch[:remaining_allowed]

                batch_indices = [rec.page_index for rec in batch]
                batch_imgs = [self.store.page_clean_image_path(project_id, idx) for idx in batch_indices]
                batch_work = self.store.work_dir(project_id) / f"batch_{batch_indices[0]:04d}_{batch_indices[-1]:04d}"

                raw_pages = parser.parse_pages(batch_imgs, batch_work, page_indices=batch_indices)
                raw_by_idx = {rp.page_index: rp for rp in raw_pages}

                for rec in batch:
                    rp = raw_by_idx.get(rec.page_index)
                    if rp is None:
                        continue
                    page_ir, meta = structure_parsed_page(
                        raw_page=rp,
                        source_pdf_page=rec.source_pdf_page,
                        split_side=rec.split_side,
                        raw_image_path=self.store.page_raw_image_path(project_id, rec.page_index),
                        clean_image_path=self.store.page_clean_image_path(project_id, rec.page_index),
                        project_dir=pdir,
                        doc_meta=meta,
                        auto_vectorize_line_art=opts.auto_vectorize_line_art,
                    )
                    page_ir.anomalies = detect_page_anomalies(page_ir, meta)
                    self.store.save_page_ir(project_id, page_ir)
                    self.store.invalidate_preview(project_id, rec.page_index)

                    rec.status = "parsed"
                    rec.display_page_num = page_ir.display_page_num
                    rec.layout_mode = page_ir.layout_mode.value
                    rec.anomaly_count = len(page_ir.anomalies)
                    rec.error_message = None
                    parsed_this_run += 1

                # Persist updated project metadata & counters atomically after each batch
                self.store.save_meta(project_id, meta)
                proj.meta_json = meta.model_dump_json()
                self._refresh_project_counts(db, proj)
                db.commit()
                self._emit(project_id, "parsing", proj)

            # Final document-wide typography harmonization pass (eliminates cross-page/block font flickering)
            self._refresh_project_counts(db, proj)
            if stop_after_parsed_count is not None and proj.completed_pages < proj.total_logical_pages:
                proj.status = "paused"
            else:
                all_irs = self.store.list_page_irs(project_id)
                if all_irs:
                    harmonize_document_styles(all_irs)
                    for pir in all_irs:
                        self.store.save_page_ir(project_id, pir)
                        self.store.invalidate_preview(project_id, pir.page_index)
                proj.status = "ready"
            db.commit()
            self._emit(project_id, proj.status, proj)

        except Exception as exc:
            db.rollback()
            proj = db.get(ProjectRecord, project_id)
            if proj:
                proj.status = "error"
                proj.error_message = f"{type(exc).__name__}: {exc}\n{traceback.format_exc()[-1000:]}"
                db.commit()
                self._emit(project_id, "error", proj)
        finally:
            db.close()

    @staticmethod
    def _refresh_project_counts(db: Session, proj: ProjectRecord) -> None:
        all_pages = db.query(PageRecord).filter(PageRecord.project_id == proj.id).all()
        proj.total_logical_pages = len(all_pages)
        proj.completed_pages = sum(1 for p in all_pages if p.status in ("parsed", "reviewed"))
        proj.anomaly_pages = sum(1 for p in all_pages if p.anomaly_count > 0 or p.has_overflow > 0)

    def _emit(self, project_id: str, event: str, proj: ProjectRecord, extra: Optional[dict] = None) -> None:
        payload: dict[str, Any] = {
            "event": event,
            "project_id": project_id,
            "status": proj.status,
            "total_source_pages": proj.total_source_pages,
            "total_logical_pages": proj.total_logical_pages,
            "completed_pages": proj.completed_pages,
            "anomaly_pages": proj.anomaly_pages,
            "error_message": proj.error_message,
        }
        if extra:
            payload.update(extra)
        self.events.publish(project_id, payload)
