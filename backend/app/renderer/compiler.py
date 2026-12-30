"""Typst compiler with custom font_paths mounting, 1:1 single-page overflow convergence,
graceful formula fallback, pixel-matched preview.png rendering, and full-document export.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

import cv2
import numpy as np
import pymupdf as fitz
import typst

from app.config import settings
from app.models.ir import AnomalyFlag, BlockType, PageIR, StandardMeta
from app.renderer.typst_generator import (
    CONVERGENCE_LADDER,
    generate_full_document_source,
    generate_single_page_document,
)
from app.services.font_manager import FontSlotMapping, font_manager


@dataclass
class PageCompileResult:
    pdf_bytes: bytes
    page_count: int
    convergence_level: int
    force_fit_scale: Optional[float]
    overflow_warning: bool
    fallback_formula_ids: set[str] = field(default_factory=set)
    inline_math_enabled: bool = True
    typst_source: str = ""


@dataclass
class DocumentExportResult:
    pdf_path: Path
    expected_pages: int
    actual_pages: int
    page_lock_verified: bool
    bookmark_count: int
    overflow_pages: list[int] = field(default_factory=list)


def _count_pdf_pages(pdf_bytes: bytes) -> int:
    with fitz.open(stream=pdf_bytes, filetype="pdf") as doc:
        return len(doc)


def _compile_typst_source(
    source_text: str,
    project_dir: Path,
    temp_name: str = "_render.typ",
    package_cache_path: Optional[Path] = None,
    extra_font_paths: Optional[list[Path]] = None,
) -> bytes:
    cache_dir = package_cache_path or settings.vendor_typst_root
    font_dirs = [str(font_manager.custom_fonts_dir)]
    if extra_font_paths:
        font_dirs.extend(str(p) for p in extra_font_paths)

    work_dir = project_dir / "work"
    work_dir.mkdir(parents=True, exist_ok=True)
    typ_file = work_dir / temp_name
    typ_file.write_text(source_text, encoding="utf-8")
    try:
        return typst.compile(
            str(typ_file),
            root=str(project_dir),
            font_paths=font_dirs,
            ignore_system_fonts=False,
            package_cache_path=str(cache_dir),
        )
    finally:
        typ_file.unlink(missing_ok=True)


def render_pdf_bytes_to_png(pdf_bytes: bytes, target_width: int = 1240) -> bytes:
    """Rasterize page 0 of a compiled single-page vector PDF into a crisp PNG for Overlay Diff."""
    with fitz.open(stream=pdf_bytes, filetype="pdf") as doc:
        page = doc[0]
        scale = target_width / max(1.0, float(page.rect.width))
        pix = page.get_pixmap(matrix=fitz.Matrix(scale, scale), alpha=False)
        return pix.tobytes("png")


def render_formula_preview_png(
    latex_expr: str,
    project_dir: Path,
    package_cache_path: Optional[Path] = None,
) -> bytes:
    """Compile a single LaTeX/chemical formula via offline MiTeX into a compact high-DPI PNG."""
    from app.pipeline.gbt_structurer import normalize_formula
    from app.pipeline.math_cleaner import sanitize_latex_for_mitex
    from app.renderer.typst_generator import escape_typst_string

    norm, _ = normalize_formula(latex_expr)
    clean = sanitize_latex_for_mitex(norm)
    if not clean:
        raise ValueError("公式内容为空")

    src = (
        '#import "@preview/mitex:0.2.7": *\n'
        '#set page(width: auto, height: auto, margin: 6pt, fill: white)\n'
        '#set text(size: 13pt)\n'
        f'#mitex("{escape_typst_string(clean)}")\n'
    )
    pdf_bytes = _compile_typst_source(
        src,
        project_dir=project_dir,
        temp_name="_formula_preview.typ",
        package_cache_path=package_cache_path,
    )
    with fitz.open(stream=pdf_bytes, filetype="pdf") as doc:
        page = doc[0]
        pix = page.get_pixmap(matrix=fitz.Matrix(2.6, 2.6), alpha=False)
        return pix.tobytes("png")


def compute_overlay_alignment_score(clean_scan_bgr: np.ndarray, preview_png_bytes: bytes) -> float:
    """Compute soft ink overlap IoU [0..1] between scanned page ink and reconstructed vector PDF ink."""
    arr = np.frombuffer(preview_png_bytes, dtype=np.uint8)
    vec_bgr = cv2.imdecode(arr, cv2.IMREAD_COLOR)
    if vec_bgr is None or clean_scan_bgr.size == 0:
        return 0.0
    h, w = vec_bgr.shape[:2]
    scan_resized = cv2.resize(clean_scan_bgr, (w, h), interpolation=cv2.INTER_AREA)

    g_scan = cv2.cvtColor(scan_resized, cv2.COLOR_BGR2GRAY)
    g_vec = cv2.cvtColor(vec_bgr, cv2.COLOR_BGR2GRAY)

    # Dilate slightly (5px tolerance ~ 1mm) to measure true layout alignment rather than sub-pixel antialiasing
    kern = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (7, 7))
    ink_scan = cv2.dilate((g_scan < 190).astype(np.uint8), kern, iterations=1) > 0
    ink_vec = cv2.dilate((g_vec < 190).astype(np.uint8), kern, iterations=1) > 0

    union = int((ink_scan | ink_vec).sum())
    if union == 0:
        return 1.0
    inter = int((ink_scan & ink_vec).sum())
    return round(inter / float(union), 3)


def _compile_with_formula_guard(
    page: PageIR,
    meta: StandardMeta,
    project_dir: Path,
    profile_idx: int,
    slot_mapping: Optional[FontSlotMapping] = None,
    force_fit_scale: Optional[float] = None,
    package_cache_path: Optional[Path] = None,
) -> tuple[bytes, set[str], bool, str]:
    profile = CONVERGENCE_LADDER[profile_idx]
    fb_ids: set[str] = set()
    allow_inline = True

    src = generate_single_page_document(
        page=page,
        meta=meta,
        project_dir=project_dir,
        profile=profile,
        slot_mapping=slot_mapping,
        fallback_formula_ids=fb_ids,
        allow_inline_math=allow_inline,
        force_fit_scale=force_fit_scale,
    )
    try:
        pdf = _compile_typst_source(src, project_dir, f"_p{page.page_index:04d}.typ", package_cache_path)
        return pdf, fb_ids, allow_inline, src
    except typst.TypstError:
        formula_blocks = [b for b in page.blocks if b.type == BlockType.FORMULA]
        all_formula_ids = {b.id for b in formula_blocks}
        if all_formula_ids:
            for fb in formula_blocks:
                trial_page = page.model_copy(update={"blocks": [fb], "show_header_footer": False})
                trial_src = generate_single_page_document(
                    page=trial_page,
                    meta=meta,
                    project_dir=project_dir,
                    profile=profile,
                    slot_mapping=slot_mapping,
                    fallback_formula_ids=set(),
                    allow_inline_math=False,
                )
                try:
                    _compile_typst_source(trial_src, project_dir, f"_chk_{fb.id}.typ", package_cache_path)
                except typst.TypstError:
                    fb_ids.add(fb.id)

        src = generate_single_page_document(
            page=page,
            meta=meta,
            project_dir=project_dir,
            profile=profile,
            slot_mapping=slot_mapping,
            fallback_formula_ids=fb_ids,
            allow_inline_math=True,
            force_fit_scale=force_fit_scale,
        )
        try:
            pdf = _compile_typst_source(src, project_dir, f"_p{page.page_index:04d}.typ", package_cache_path)
            return pdf, fb_ids, True, src
        except typst.TypstError:
            allow_inline = False
            src = generate_single_page_document(
                page=page,
                meta=meta,
                project_dir=project_dir,
                profile=profile,
                slot_mapping=slot_mapping,
                fallback_formula_ids=fb_ids | all_formula_ids,
                allow_inline_math=False,
                force_fit_scale=force_fit_scale,
            )
            pdf = _compile_typst_source(src, project_dir, f"_p{page.page_index:04d}.typ", package_cache_path)
            return pdf, (fb_ids | all_formula_ids), allow_inline, src


def compile_single_page_with_convergence(
    page: PageIR,
    meta: StandardMeta,
    project_dir: Path,
    slot_mapping: Optional[FontSlotMapping] = None,
    package_cache_path: Optional[Path] = None,
) -> PageCompileResult:
    last_pdf = b""
    last_fb: set[str] = set()
    last_inline = True
    last_src = ""
    last_count = 1

    for lvl in range(len(CONVERGENCE_LADDER)):
        pdf_bytes, fb_ids, allow_inline, src = _compile_with_formula_guard(
            page=page,
            meta=meta,
            project_dir=project_dir,
            profile_idx=lvl,
            slot_mapping=slot_mapping,
            force_fit_scale=None,
            package_cache_path=package_cache_path,
        )
        cnt = _count_pdf_pages(pdf_bytes)
        last_pdf, last_fb, last_inline, last_src, last_count = pdf_bytes, fb_ids, allow_inline, src, cnt
        if cnt == 1:
            return PageCompileResult(
                pdf_bytes=pdf_bytes,
                page_count=1,
                convergence_level=lvl,
                force_fit_scale=None,
                overflow_warning=False,
                fallback_formula_ids=fb_ids,
                inline_math_enabled=allow_inline,
                typst_source=src,
            )

    chosen_scale: Optional[float] = None
    for scale in (0.90, 0.82, 0.74, 0.66, 0.58, 0.50):
        pdf_bytes, fb_ids, allow_inline, src = _compile_with_formula_guard(
            page=page,
            meta=meta,
            project_dir=project_dir,
            profile_idx=len(CONVERGENCE_LADDER) - 1,
            slot_mapping=slot_mapping,
            force_fit_scale=scale,
            package_cache_path=package_cache_path,
        )
        cnt = _count_pdf_pages(pdf_bytes)
        last_pdf, last_fb, last_inline, last_src, last_count = pdf_bytes, fb_ids, allow_inline, src, cnt
        chosen_scale = scale
        if cnt == 1:
            break

    return PageCompileResult(
        pdf_bytes=last_pdf,
        page_count=last_count,
        convergence_level=len(CONVERGENCE_LADDER) - 1,
        force_fit_scale=chosen_scale,
        overflow_warning=True,
        fallback_formula_ids=last_fb,
        inline_math_enabled=last_inline,
        typst_source=last_src,
    )


def update_page_overflow_anomalies(page: PageIR, compile_res: PageCompileResult) -> PageIR:
    page.convergence_level = compile_res.convergence_level
    page.force_fit_scale = compile_res.force_fit_scale

    kept = [a for a in page.anomalies if a.code not in ("page_overflow", "formula_compile_fallback")]

    if compile_res.overflow_warning:
        kept.append(
            AnomalyFlag(
                code="page_overflow",
                severity="warning",
                message=(
                    f"单页内容超出标准版心，已自动启用防溢出微缩 "
                    f"(scale={compile_res.force_fit_scale:.2f}) 锁定 1:1 页码"
                ),
            )
        )

    for fid in sorted(compile_res.fallback_formula_ids):
        kept.append(
            AnomalyFlag(
                code="formula_compile_fallback",
                severity="warning",
                message="公式 LaTeX 语法存在 OCR 瑕疵，已自动降级为纯文本展示，建议一键云端精修或手工修正",
                block_id=fid,
            )
        )

    page.anomalies = kept
    return page


def export_full_vector_pdf(
    pages: list[PageIR],
    meta: StandardMeta,
    project_dir: Path,
    output_pdf_path: Path,
    slot_mapping: Optional[FontSlotMapping] = None,
    package_cache_path: Optional[Path] = None,
) -> DocumentExportResult:
    sorted_pages = sorted(pages, key=lambda p: p.page_index)
    per_page_fb: dict[int, set[str]] = {}
    per_page_inline: dict[int, bool] = {}
    overflow_pages: list[int] = []

    for p in sorted_pages:
        res = compile_single_page_with_convergence(p, meta, project_dir, slot_mapping, package_cache_path)
        update_page_overflow_anomalies(p, res)
        per_page_fb[p.page_index] = res.fallback_formula_ids
        per_page_inline[p.page_index] = res.inline_math_enabled
        if res.overflow_warning:
            overflow_pages.append(p.page_index)

    full_source = generate_full_document_source(
        pages=sorted_pages,
        meta=meta,
        project_dir=project_dir,
        slot_mapping=slot_mapping,
        per_page_fallback_formulas=per_page_fb,
        per_page_inline_math=per_page_inline,
    )
    pdf_bytes = _compile_typst_source(
        full_source,
        project_dir=project_dir,
        temp_name="_full_export.typ",
        package_cache_path=package_cache_path,
    )

    output_pdf_path.parent.mkdir(parents=True, exist_ok=True)
    output_pdf_path.write_bytes(pdf_bytes)

    with fitz.open(str(output_pdf_path)) as doc:
        actual_pages = len(doc)
        toc = doc.get_toc()
        bookmark_count = len(toc)

    return DocumentExportResult(
        pdf_path=output_pdf_path,
        expected_pages=len(sorted_pages),
        actual_pages=actual_pages,
        page_lock_verified=(actual_pages == len(sorted_pages)),
        bookmark_count=bookmark_count,
        overflow_pages=overflow_pages,
    )
