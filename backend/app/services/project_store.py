"""Filesystem project storage and per-page IR checkpoint management."""

from __future__ import annotations

import json
import shutil
import uuid
from pathlib import Path
from typing import Optional

from app.config import settings
from app.models.ir import PageIR, PreprocessOptions, StandardMeta


class ProjectStore:
    """Manages persistent directory layout and atomic per-page checkpoints for projects."""

    def __init__(self, root: Path | None = None):
        self.root = (root or settings.projects_root).resolve()
        self.root.mkdir(parents=True, exist_ok=True)

    def project_dir(self, project_id: str) -> Path:
        return self.root / project_id

    def create_project_dir(self, project_id: str | None = None) -> tuple[str, Path]:
        pid = project_id or uuid.uuid4().hex[:12]
        pdir = self.project_dir(pid)
        for sub in ("pages", "figures", "ir", "preview", "work", "output"):
            (pdir / sub).mkdir(parents=True, exist_ok=True)
        return pid, pdir

    def source_pdf_path(self, project_id: str) -> Path:
        return self.project_dir(project_id) / "source.pdf"

    def page_raw_image_path(self, project_id: str, page_index: int) -> Path:
        return self.project_dir(project_id) / "pages" / f"page_{page_index:04d}_raw.png"

    def page_clean_image_path(self, project_id: str, page_index: int) -> Path:
        return self.project_dir(project_id) / "pages" / f"page_{page_index:04d}_clean.png"

    def page_ir_path(self, project_id: str, page_index: int) -> Path:
        return self.project_dir(project_id) / "ir" / f"page_{page_index:04d}.json"

    def page_preview_pdf_path(self, project_id: str, page_index: int) -> Path:
        return self.project_dir(project_id) / "preview" / f"page_{page_index:04d}.pdf"

    def page_preview_png_path(self, project_id: str, page_index: int, width: int = 1240) -> Path:
        return self.project_dir(project_id) / "preview" / f"page_{page_index:04d}_w{width}.png"

    def page_preview_score_path(self, project_id: str, page_index: int) -> Path:
        return self.project_dir(project_id) / "preview" / f"page_{page_index:04d}_score.txt"

    def figures_dir(self, project_id: str) -> Path:
        d = self.project_dir(project_id) / "figures"
        d.mkdir(parents=True, exist_ok=True)
        return d

    def work_dir(self, project_id: str) -> Path:
        d = self.project_dir(project_id) / "work"
        d.mkdir(parents=True, exist_ok=True)
        return d

    def output_pdf_path(self, project_id: str, stem: str = "document") -> Path:
        safe_stem = "".join(c if c.isalnum() or c in "-_ .()（）" else "_" for c in stem).strip() or "document"
        return self.project_dir(project_id) / "output" / f"{safe_stem}_vector.pdf"

    def relpath(self, project_id: str, path: Path) -> str:
        return path.resolve().relative_to(self.project_dir(project_id).resolve()).as_posix()

    def resolve_rel(self, project_id: str, rel: str) -> Path:
        base = self.project_dir(project_id).resolve()
        resolved = (base / rel).resolve()
        if not str(resolved).startswith(str(base)):
            raise ValueError("Path escapes project directory")
        return resolved

    def save_page_ir(self, project_id: str, page_ir: PageIR) -> Path:
        path = self.page_ir_path(project_id, page_ir.page_index)
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".json.tmp")
        tmp.write_text(page_ir.model_dump_json(indent=2), encoding="utf-8")
        tmp.replace(path)
        return path

    def load_page_ir(self, project_id: str, page_index: int) -> Optional[PageIR]:
        path = self.page_ir_path(project_id, page_index)
        if not path.exists():
            return None
        return PageIR.model_validate_json(path.read_text(encoding="utf-8"))

    def list_page_irs(self, project_id: str) -> list[PageIR]:
        ir_dir = self.project_dir(project_id) / "ir"
        if not ir_dir.exists():
            return []
        pages = []
        for path in sorted(ir_dir.glob("page_*.json")):
            pages.append(PageIR.model_validate_json(path.read_text(encoding="utf-8")))
        pages.sort(key=lambda p: p.page_index)
        return pages

    def save_meta(self, project_id: str, meta: StandardMeta) -> None:
        path = self.project_dir(project_id) / "meta.json"
        tmp = path.with_suffix(".json.tmp")
        tmp.write_text(meta.model_dump_json(indent=2), encoding="utf-8")
        tmp.replace(path)

    def load_meta(self, project_id: str) -> StandardMeta:
        path = self.project_dir(project_id) / "meta.json"
        if not path.exists():
            return StandardMeta()
        return StandardMeta.model_validate_json(path.read_text(encoding="utf-8"))

    def save_preprocess_options(self, project_id: str, opts: PreprocessOptions) -> None:
        path = self.project_dir(project_id) / "preprocess_options.json"
        path.write_text(opts.model_dump_json(indent=2), encoding="utf-8")

    def load_preprocess_options(self, project_id: str) -> PreprocessOptions:
        path = self.project_dir(project_id) / "preprocess_options.json"
        if not path.exists():
            return PreprocessOptions()
        return PreprocessOptions.model_validate_json(path.read_text(encoding="utf-8"))

    def delete_project(self, project_id: str) -> None:
        pdir = self.project_dir(project_id)
        if pdir.exists():
            shutil.rmtree(pdir, ignore_errors=True)

    def invalidate_preview(self, project_id: str, page_index: int) -> None:
        preview_dir = self.project_dir(project_id) / "preview"
        if not preview_dir.exists():
            return
        prefix = f"page_{page_index:04d}"
        for pattern in (f"{prefix}.pdf", f"{prefix}_w*.png", f"{prefix}_score.txt"):
            for p in preview_dir.glob(pattern):
                p.unlink(missing_ok=True)


def parse_json_model(model_cls, raw: str | None):
    if not raw:
        return model_cls()
    try:
        return model_cls.model_validate(json.loads(raw))
    except Exception:
        return model_cls()


project_store = ProjectStore()
