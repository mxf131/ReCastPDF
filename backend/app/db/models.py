"""SQLAlchemy ORM models for projects, pages, checkpoints, and settings."""

from __future__ import annotations

from datetime import datetime, timezone
from sqlalchemy import DateTime, ForeignKey, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.database import Base


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


class ProjectRecord(Base):
    __tablename__ = "projects"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    filename: Mapped[str] = mapped_column(String(255), nullable=False)
    status: Mapped[str] = mapped_column(String(32), default="queued", index=True)
    # queued | preprocessing | parsing | ready | paused | exporting | error
    parser_name: Mapped[str] = mapped_column(String(64), default="mineru")
    total_source_pages: Mapped[int] = mapped_column(Integer, default=0)
    total_logical_pages: Mapped[int] = mapped_column(Integer, default=0)
    completed_pages: Mapped[int] = mapped_column(Integer, default=0)
    anomaly_pages: Mapped[int] = mapped_column(Integer, default=0)
    preprocess_options_json: Mapped[str] = mapped_column(Text, default="{}")
    meta_json: Mapped[str] = mapped_column(Text, default="{}")
    exported_pdf_rel: Mapped[str | None] = mapped_column(String(512), nullable=True)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, onupdate=_utcnow)

    pages: Mapped[list["PageRecord"]] = relationship(
        back_populates="project", cascade="all, delete-orphan", order_by="PageRecord.page_index"
    )


class PageRecord(Base):
    __tablename__ = "pages"
    __table_args__ = (UniqueConstraint("project_id", "page_index", name="uq_project_page_idx"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    project_id: Mapped[str] = mapped_column(String(36), ForeignKey("projects.id", ondelete="CASCADE"), index=True)
    page_index: Mapped[int] = mapped_column(Integer, nullable=False)
    source_pdf_page: Mapped[int] = mapped_column(Integer, default=0)
    split_side: Mapped[str] = mapped_column(String(16), default="full")
    status: Mapped[str] = mapped_column(String(32), default="pending", index=True)
    # pending | preprocessed | parsed | reviewed | error
    display_page_num: Mapped[str | None] = mapped_column(String(32), nullable=True)
    layout_mode: Mapped[str] = mapped_column(String(32), default="gbt_flow")
    anomaly_count: Mapped[int] = mapped_column(Integer, default=0)
    has_overflow: Mapped[int] = mapped_column(Integer, default=0)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, onupdate=_utcnow)

    project: Mapped["ProjectRecord"] = relationship(back_populates="pages")


class AppSettingRecord(Base):
    __tablename__ = "app_settings"

    key: Mapped[str] = mapped_column(String(128), primary_key=True)
    value: Mapped[str] = mapped_column(Text, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, onupdate=_utcnow)
