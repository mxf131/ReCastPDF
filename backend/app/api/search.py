"""Full-document search and batch find-and-replace across PageIR blocks, lines, and tables."""

from __future__ import annotations

import re
from typing import Literal, Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.api.pages import _sync_page_record
from app.db.database import get_db
from app.db.models import ProjectRecord
from app.models.ir import BlockType, StandardMeta
from app.pipeline.anomaly import detect_page_anomalies
from app.pipeline.gbt_structurer import normalize_formula
from app.pipeline.line_analyzer import split_inline_spans
from app.pipeline.math_cleaner import sanitize_latex_for_mitex
from app.services.project_store import parse_json_model, project_store


router = APIRouter(prefix="/api/projects/{project_id}", tags=["search"])


class SearchRequest(BaseModel):
    query: str
    regex: bool = False
    case_sensitive: bool = False
    block_types: Optional[list[BlockType]] = None


class ReplaceRequest(BaseModel):
    query: str
    replacement: str = ""
    regex: bool = False
    case_sensitive: bool = False
    block_types: Optional[list[BlockType]] = None
    page_index: Optional[int] = None
    block_id: Optional[str] = None


def _compile_pattern(query: str, is_regex: bool, case_sensitive: bool) -> re.Pattern[str]:
    if not query:
        raise HTTPException(status_code=400, detail="搜索关键词不能为空")
    flags = 0 if case_sensitive else re.IGNORECASE
    try:
        return re.compile(query if is_regex else re.escape(query), flags)
    except re.error as exc:
        raise HTTPException(status_code=400, detail=f"正则表达式语法错误: {exc}")


def _make_snippet(text: str, match: re.Match[str], radius: int = 24) -> str:
    s = max(0, match.start() - radius)
    e = min(len(text), match.end() + radius)
    prefix = "…" if s > 0 else ""
    suffix = "…" if e < len(text) else ""
    return f"{prefix}{text[s:e].replace(chr(10), ' ')}{suffix}"


@router.post("/search")
def search_project(project_id: str, req: SearchRequest, db: Session = Depends(get_db)):
    proj = db.get(ProjectRecord, project_id)
    if not proj:
        raise HTTPException(status_code=404, detail="项目不存在")

    pattern = _compile_pattern(req.query, req.regex, req.case_sensitive)
    allowed = set(req.block_types) if req.block_types else None
    pages = project_store.list_page_irs(project_id)

    matches: list[dict] = []
    matched_pages: set[int] = set()
    total_hits = 0

    for page in pages:
        for blk in page.blocks:
            if blk.type == BlockType.HEADER_FOOTER:
                continue
            if allowed is not None and blk.type not in allowed:
                continue

            if blk.type == BlockType.TABLE and blk.table:
                if blk.table.caption:
                    found = list(pattern.finditer(blk.table.caption))
                    if found:
                        total_hits += len(found)
                        matched_pages.add(page.page_index)
                        matches.append(
                            {
                                "page_index": page.page_index,
                                "display_page_num": page.display_page_num,
                                "block_id": blk.id,
                                "block_type": blk.type.value,
                                "target": "caption",
                                "row": None,
                                "col": None,
                                "note_index": None,
                                "snippet": _make_snippet(blk.table.caption, found[0]),
                                "match_count": len(found),
                            }
                        )
                for r_idx, row in enumerate(blk.table.rows):
                    for c_idx, cell in enumerate(row):
                        found = list(pattern.finditer(cell.text))
                        if found:
                            total_hits += len(found)
                            matched_pages.add(page.page_index)
                            matches.append(
                                {
                                    "page_index": page.page_index,
                                    "display_page_num": page.display_page_num,
                                    "block_id": blk.id,
                                    "block_type": blk.type.value,
                                    "target": "cell",
                                    "row": r_idx,
                                    "col": c_idx,
                                    "note_index": None,
                                    "snippet": _make_snippet(cell.text, found[0]),
                                    "match_count": len(found),
                                }
                            )
                for n_idx, note in enumerate(blk.table.notes):
                    found = list(pattern.finditer(note))
                    if found:
                        total_hits += len(found)
                        matched_pages.add(page.page_index)
                        matches.append(
                            {
                                "page_index": page.page_index,
                                "display_page_num": page.display_page_num,
                                "block_id": blk.id,
                                "block_type": blk.type.value,
                                "target": "note",
                                "row": None,
                                "col": None,
                                "note_index": n_idx,
                                "snippet": _make_snippet(note, found[0]),
                                "match_count": len(found),
                            }
                        )
            elif blk.type == BlockType.FIGURE and blk.figure:
                cap = blk.figure.caption or blk.text
                if cap:
                    found = list(pattern.finditer(cap))
                    if found:
                        total_hits += len(found)
                        matched_pages.add(page.page_index)
                        matches.append(
                            {
                                "page_index": page.page_index,
                                "display_page_num": page.display_page_num,
                                "block_id": blk.id,
                                "block_type": blk.type.value,
                                "target": "caption",
                                "row": None,
                                "col": None,
                                "note_index": None,
                                "snippet": _make_snippet(cap, found[0]),
                                "match_count": len(found),
                            }
                        )
            elif blk.text:
                found = list(pattern.finditer(blk.text))
                if found:
                    total_hits += len(found)
                    matched_pages.add(page.page_index)
                    matches.append(
                        {
                            "page_index": page.page_index,
                            "display_page_num": page.display_page_num,
                            "block_id": blk.id,
                            "block_type": blk.type.value,
                            "target": "text",
                            "row": None,
                            "col": None,
                            "note_index": None,
                            "snippet": _make_snippet(blk.text, found[0]),
                            "match_count": len(found),
                        }
                    )

    return {
        "total_matches": total_hits,
        "matched_pages": len(matched_pages),
        "matches": matches,
    }


@router.post("/replace")
def replace_project(project_id: str, req: ReplaceRequest, db: Session = Depends(get_db)):
    proj = db.get(ProjectRecord, project_id)
    if not proj:
        raise HTTPException(status_code=404, detail="项目不存在")

    pattern = _compile_pattern(req.query, req.regex, req.case_sensitive)
    allowed = set(req.block_types) if req.block_types else None
    meta = parse_json_model(StandardMeta, proj.meta_json)

    if req.page_index is not None:
        ir = project_store.load_page_ir(project_id, req.page_index)
        target_pages = [ir] if ir is not None else []
    else:
        target_pages = project_store.list_page_irs(project_id)

    replaced_count = 0
    touched_blocks = 0
    touched_pages: list[int] = []

    for page in target_pages:
        page_changed = False
        for blk in page.blocks:
            if blk.type == BlockType.HEADER_FOOTER:
                continue
            if allowed is not None and blk.type not in allowed:
                continue
            if req.block_id is not None and blk.id != req.block_id:
                continue

            blk_hits = 0
            if blk.type == BlockType.TABLE and blk.table:
                if blk.table.caption:
                    new_cap, n = pattern.subn(req.replacement, blk.table.caption)
                    if n:
                        blk.table.caption = new_cap
                        blk_hits += n
                for row in blk.table.rows:
                    for cell in row:
                        new_ct, n = pattern.subn(req.replacement, cell.text)
                        if n:
                            cell.text = new_ct
                            blk_hits += n
                for i, note in enumerate(blk.table.notes):
                    new_nt, n = pattern.subn(req.replacement, note)
                    if n:
                        blk.table.notes[i] = new_nt
                        blk_hits += n
            elif blk.type == BlockType.FIGURE and blk.figure:
                if blk.figure.caption:
                    new_cap, n = pattern.subn(req.replacement, blk.figure.caption)
                    if n:
                        blk.figure.caption = new_cap
                        blk.text = new_cap
                        blk_hits += n
            elif blk.type == BlockType.FORMULA and blk.text:
                new_txt, n = pattern.subn(req.replacement, blk.text)
                if n:
                    norm, fkind = normalize_formula(new_txt)
                    blk.text = sanitize_latex_for_mitex(norm)
                    blk.formula_kind = fkind  # type: ignore[arg-type]
                    blk_hits += n
            elif blk.text:
                new_txt, n = pattern.subn(req.replacement, blk.text)
                if n:
                    blk.text = new_txt
                    blk_hits += n
                    if blk.lines:
                        line_hits = 0
                        for ln in blk.lines:
                            new_ltxt, ln_n = pattern.subn(req.replacement, ln.text)
                            if ln_n:
                                ln.text = new_ltxt
                                base_col = None if ln.style.color_hex == "#000000" else ln.style.color_hex
                                ln.spans = split_inline_spans(ln.text, base_color=base_col)
                                line_hits += ln_n
                        # If replacement spanned across line breaks (not matched within individual lines), switch to block_flow
                        if line_hits < n:
                            blk.render_flow = "block_flow"

            if blk_hits > 0:
                blk.source = "manual"
                replaced_count += blk_hits
                touched_blocks += 1
                page_changed = True

        if page_changed:
            page.anomalies = detect_page_anomalies(page, meta)
            if page.status == "parsed":
                page.status = "reviewed"
            project_store.save_page_ir(project_id, page)
            project_store.invalidate_preview(project_id, page.page_index)
            _sync_page_record(db, project_id, page)
            touched_pages.append(page.page_index)

    return {
        "replaced_count": replaced_count,
        "touched_blocks": touched_blocks,
        "touched_pages": len(touched_pages),
        "pages": touched_pages,
    }
