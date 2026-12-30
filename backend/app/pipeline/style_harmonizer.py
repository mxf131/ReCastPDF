"""Document-level typography & pixel-faithful original layout harmonizer.

Core Philosophy ("以矢量之精，复原文之真"):
- NEVER fabricate or insert characters that were not recognized from the original document.
- Anchor every line strictly to its true original scan coordinates (zero aggressive synthetic shifting):
  - When a line's text starts with a dash ('——'), place at the original dash slot so characters land on glyph_x0.
  - When OCR omitted a faint dash while the raw scan had one before glyph_x0, anchor the text directly at glyph_x0
    so every character sits 1:1 on top of the original document's text without inventing extra dashes!
- Eliminate random CNN font flickering (KaiTi/FangSong on Songti body), false single-line right/center alignment,
  and missed standalone/asterisk clause headings (* 3.3, 3.4).
"""

from __future__ import annotations

from collections import Counter
from pathlib import Path
import re
from statistics import median
from typing import Optional

import cv2
import numpy as np

from app.models.ir import BlockIR, BlockType, FontSlot, PageIR, PageLayoutMode
from app.pipeline.line_analyzer import (
    _measure_dash_and_glyph_x0,
    _restore_wide_visual_gaps,
    _visual_str_width,
    split_inline_spans,
)
from app.pipeline.math_cleaner import clean_inline_pseudo_math
from app.pipeline.preprocess import remove_red_stamp


CENTER_L1_TITLES = {"前言", "目次", "目录", "引言", "参考文献", "索引"}
NOTE_PREFIX_RE = re.compile(r"^(?:注\s*\d*[:：]|示例\s*\d*[:：])")
REF_ITEM_RE = re.compile(r"^\[\d+\]")
STANDALONE_CLAUSE_RE = re.compile(r"^(?:[*＊]\s*)?(\d+\.\d+(?:\.\d+){0,2})$")
DASH_PREFIX_RE = re.compile(r"^(——|—|–|-)\s*")


def _ensure_min_line_width(ln, page_width_mm: float) -> None:
    if ln.style.align != "left" or not ln.text.strip():
        return
    em_mm = (ln.style.font_size_pt / 72.0) * 25.4
    est_w_mm = _visual_str_width(ln.text.strip()) * em_mm * 1.04
    est_ratio = est_w_mm / max(50.0, page_width_mm)
    needed_x1 = min(0.94, ln.bbox.x0 + est_ratio)
    if needed_x1 > ln.bbox.x1:
        ln.bbox.x1 = round(needed_x1, 4)


def _fix_single_line_alignment(blk: BlockIR) -> None:
    """Eliminate false right/center alignment caused by tight crop padding on single-line blocks."""
    if not blk.lines:
        return
    if len(blk.lines) == 1:
        ln = blk.lines[0]
        stripped = ln.text.strip()
        if stripped.startswith(("——", "—", "-", "–", "•", "·")):
            ln.style.align = "left"
            blk.style.align = "left"
            return
        mid_x = (ln.bbox.x0 + ln.bbox.x1) * 0.5
        if ln.style.align == "center" and not (ln.bbox.x0 >= 0.22 and ln.bbox.x1 <= 0.78 and abs(mid_x - 0.5) <= 0.045):
            ln.style.align = "left"
            blk.style.align = "left"
        elif ln.style.align == "right" and not (ln.bbox.x0 >= 0.52 and ln.bbox.x1 >= 0.80):
            ln.style.align = "left"
            blk.style.align = "left"


def _anchor_lines_to_raw_pixels(page: PageIR, raw_bgr: Optional[np.ndarray]) -> None:
    """Anchor every line strictly to its true pixel position in the original scan (never fabricating text)."""
    has_img = raw_bgr is not None and raw_bgr.size > 0
    if has_img:
        assert raw_bgr is not None
        meas_bgr = remove_red_stamp(raw_bgr)
        h_px, w_px = meas_bgr.shape[:2]
    else:
        meas_bgr = None
        h_px = w_px = 0

    for blk in page.blocks:
        if blk.type in (BlockType.HEADER_FOOTER, BlockType.TABLE, BlockType.FIGURE, BlockType.FORMULA):
            continue
        if not blk.lines:
            continue

        ln0 = blk.lines[0]
        stripped = ln0.text.lstrip()
        em_ratio = ((ln0.style.font_size_pt / 72.0) * 25.4) / max(50.0, page.page_width_mm)

        if has_img and meas_bgr is not None and w_px > 0 and h_px > 0:
            bx0 = max(0, int(round(blk.bbox.x0 * w_px)))
            bx1 = min(w_px, int(round(blk.bbox.x1 * w_px)))
            ly0 = max(0, int(round(ln0.bbox.y0 * h_px)))
            ly1 = min(h_px, int(round(ln0.bbox.y1 * h_px)))
            if bx1 > bx0 + 8 and ly1 > ly0 + 4:
                band = meas_bgr[ly0:ly1, bx0:bx1]
                any_x0, glyph_x0 = _measure_dash_and_glyph_x0(band, bx0, 0, w_px)
                if (glyph_x0 - any_x0) >= max(0.015, em_ratio * 0.85):
                    # True faint/printed horizontal dash exists before characters in the original scan!
                    if stripped.startswith("——"):
                        ln0.bbox.x0 = round(any_x0, 4)
                    elif stripped.startswith(("—", "–", "-")):
                        # Single dash recognized in front of a 2-em gap -> anchor dash directly before glyph_x0
                        ln0.bbox.x0 = round(max(any_x0, glyph_x0 - em_ratio), 4)
                    else:
                        # OCR did NOT emit a dash -> anchor characters directly at glyph_x0 (exact 1:1 original position!)
                        ln0.bbox.x0 = round(glyph_x0, 4)
                    ln0.bbox.x1 = max(ln0.bbox.x1, blk.bbox.x1)
                    if len(blk.lines) == 1:
                        ln0.style.align = "left"
                        blk.style.align = "left"
                        _ensure_min_line_width(ln0, page.page_width_mm)

                # Also restore authentic wide intra-line gaps (e.g. 'GB/T 1002　家用...', '流体通路　fluid path')
                if len(blk.lines) == 1 and blk.type in (BlockType.PARAGRAPH, BlockType.HEADING) and "\u3000" not in ln0.text:
                    widened = _restore_wide_visual_gaps(band, ln0.text)
                    if widened != ln0.text:
                        ln0.text = widened
                        blk.text = widened
                        base_col = None if ln0.style.color_hex == "#000000" else ln0.style.color_hex
                        ln0.spans = split_inline_spans(ln0.text, base_color=base_col)
                        _ensure_min_line_width(ln0, page.page_width_mm)
        else:
            # Image-free fallback (unit tests / headless IR): still prevent dash double-indent!
            if stripped.startswith(("——", "—", "–", "-", "•")) and (ln0.bbox.x0 - blk.bbox.x0) >= 0.015:
                ln0.bbox.x0 = round(max(0.0, min(ln0.bbox.x1 - 0.01, blk.bbox.x0 + 0.0045)), 4)
                ln0.bbox.x1 = max(ln0.bbox.x1, blk.bbox.x1)
                if len(blk.lines) == 1:
                    ln0.style.align = "left"
                    blk.style.align = "left"
                    _ensure_min_line_width(ln0, page.page_width_mm)


def _smooth_subpixel_jitter(page: PageIR, left_tol: float = 0.0025, right_tol: float = 0.003) -> None:
    """Smooth only tiny sub-millimeter (~0.5mm) scan/binarization noise while keeping true original positions intact."""
    candidates = []
    justify_lines = []

    for blk in page.blocks:
        if blk.type in (BlockType.HEADER_FOOTER, BlockType.TABLE, BlockType.FIGURE, BlockType.FORMULA):
            continue
        for ln in blk.lines:
            if ln.style.align in ("center", "right"):
                continue
            candidates.append(ln)
            if ln.style.align == "justify" and ln.bbox.x1 >= 0.75:
                justify_lines.append(ln)

    if len(candidates) >= 2:
        sorted_cands = sorted(candidates, key=lambda l: l.bbox.x0)
        clusters: list[list] = [[sorted_cands[0]]]
        for ln in sorted_cands[1:]:
            if abs(ln.bbox.x0 - clusters[-1][-1].bbox.x0) <= left_tol and (ln.bbox.x0 - clusters[-1][0].bbox.x0) <= left_tol * 1.5:
                clusters[-1].append(ln)
            else:
                clusters.append([ln])
        for cl in clusters:
            if len(cl) < 2:
                continue
            rail_x0 = round(median(l.bbox.x0 for l in cl), 4)
            for l in cl:
                l.bbox.x0 = rail_x0

    if len(justify_lines) >= 2:
        sorted_r = sorted(justify_lines, key=lambda l: l.bbox.x1)
        r_clusters: list[list] = [[sorted_r[0]]]
        for ln in sorted_r[1:]:
            if abs(ln.bbox.x1 - r_clusters[-1][-1].bbox.x1) <= right_tol:
                r_clusters[-1].append(ln)
            else:
                r_clusters.append([ln])
        for cl in r_clusters:
            if len(cl) < 2:
                continue
            rail_x1 = round(median(l.bbox.x1 for l in cl), 4)
            for l in cl:
                l.bbox.x1 = max(l.bbox.x0 + 0.05, rail_x1)


def harmonize_page_alignment(page: PageIR, raw_bgr: Optional[np.ndarray] = None) -> PageIR:
    """Run pixel-faithful original alignment & CJK punctuation spacing cleanup on a single facsimile page."""
    if page.layout_mode != PageLayoutMode.FACSIMILE:
        return page
    if page.section_kind == "back_matter" and not page.show_header_footer:
        return page

    for blk in page.blocks:
        if blk.type in (BlockType.HEADER_FOOTER, BlockType.TABLE, BlockType.FIGURE, BlockType.FORMULA):
            continue
        _fix_single_line_alignment(blk)
        if blk.lines:
            changed = False
            for ln in blk.lines:
                cleaned = clean_inline_pseudo_math(ln.text)
                if cleaned != ln.text:
                    ln.text = cleaned
                    base_col = None if ln.style.color_hex == "#000000" else ln.style.color_hex
                    ln.spans = split_inline_spans(ln.text, base_color=base_col)
                    changed = True
            if changed:
                blk.text = clean_inline_pseudo_math(blk.text)

    _anchor_lines_to_raw_pixels(page, raw_bgr=raw_bgr)
    _smooth_subpixel_jitter(page)
    return page


def harmonize_document_styles(pages: list[PageIR], project_dir: Optional[Path] = None) -> list[PageIR]:
    """Enforce consistent document-wide typography and 1:1 original-faithful layout alignment."""
    body_slot_votes: Counter[FontSlot] = Counter()
    body_pt_votes: Counter[float] = Counter()
    heading_level_pts: dict[int, list[float]] = {1: [], 2: [], 3: [], 4: []}

    for page in pages:
        if page.layout_mode == PageLayoutMode.COVER:
            continue
        for blk in page.blocks:
            if blk.type == BlockType.PARAGRAPH and blk.text.strip():
                txt = blk.text.strip()
                if NOTE_PREFIX_RE.match(txt) or REF_ITEM_RE.match(txt):
                    continue
                if len(txt) >= 12:
                    body_slot_votes[blk.style.font_slot] += len(txt)
                    if 8.5 <= blk.style.font_size_pt <= 13.0:
                        body_pt_votes[blk.style.font_size_pt] += len(txt)
            elif blk.type == BlockType.HEADING and blk.heading_level:
                if 9.0 <= blk.style.font_size_pt <= 20.0:
                    heading_level_pts.setdefault(blk.heading_level, []).append(blk.style.font_size_pt)

    if body_slot_votes:
        top_slot, top_w = body_slot_votes.most_common(1)[0]
        song_w = body_slot_votes.get(FontSlot.SONGTI, 0)
        body_slot = FontSlot.SONGTI if song_w >= top_w * 0.45 else top_slot
    else:
        body_slot = FontSlot.SONGTI

    body_pt = body_pt_votes.most_common(1)[0][0] if body_pt_votes else 10.5
    body_pt = max(9.0, min(12.0, body_pt))

    level_pt: dict[int, float] = {1: max(body_pt, 10.5), 2: body_pt, 3: body_pt, 4: body_pt}
    for lvl, pts in heading_level_pts.items():
        if pts:
            med = sorted(pts)[len(pts) // 2]
            level_pt[lvl] = max(body_pt, min(16.0, med))

    for page in pages:
        if page.layout_mode == PageLayoutMode.COVER:
            continue
        if page.section_kind == "back_matter" and not page.show_header_footer:
            continue

        is_ref_page = any(
            b.type == BlockType.HEADING and b.text.replace(" ", "") == "参考文献" for b in page.blocks
        )

        for blk in page.blocks:
            if blk.type in (BlockType.HEADER_FOOTER, BlockType.TABLE, BlockType.FIGURE, BlockType.FORMULA):
                continue

            txt = blk.text.strip()
            compact = txt.replace(" ", "")

            if blk.type == BlockType.PARAGRAPH and len(blk.lines) <= 1:
                m_sc = STANDALONE_CLAUSE_RE.match(txt)
                if m_sc and blk.bbox.x0 < 0.22:
                    cno = m_sc.group(1)
                    blk.type = BlockType.HEADING
                    blk.clause_number = cno
                    blk.heading_level = min(4, cno.count(".") + 1)

            if blk.type == BlockType.HEADING and (
                compact in CENTER_L1_TITLES or compact.startswith("附录")
            ):
                target_pt = max(12.0, min(16.0, blk.style.font_size_pt if blk.style.font_size_pt >= 11.5 else 13.5))
                if compact in CENTER_L1_TITLES:
                    target_pt = max(13.0, target_pt)
                blk.style.font_slot = FontSlot.HEITI
                blk.style.bold = True
                blk.style.italic = False
                blk.style.font_size_pt = target_pt
                for ln in blk.lines:
                    ln.style.font_slot = FontSlot.HEITI
                    ln.style.bold = True
                    ln.style.italic = False
                    ln.style.font_size_pt = target_pt
                    ln.style.align = "center"
                continue

            if blk.type == BlockType.HEADING:
                lvl = blk.heading_level or 1
                is_big_doc_title = (
                    page.page_index <= 4
                    and blk.bbox.y0 < 0.24
                    and not blk.clause_number
                    and blk.style.font_size_pt >= body_pt + 2.0
                )
                if is_big_doc_title:
                    target_pt = max(13.5, min(18.0, blk.style.font_size_pt))
                else:
                    target_pt = level_pt.get(lvl, body_pt)
                    if blk.clause_number:
                        target_pt = max(body_pt, min(body_pt + 1.5, target_pt))

                blk.style.font_slot = FontSlot.HEITI
                blk.style.bold = True
                blk.style.italic = False
                blk.style.font_size_pt = target_pt
                for ln in blk.lines:
                    ln.style.font_slot = FontSlot.HEITI
                    ln.style.bold = True
                    ln.style.italic = False
                    ln.style.font_size_pt = target_pt
                continue

            if is_ref_page or REF_ITEM_RE.match(txt):
                ref_pt = max(8.5, min(10.0, body_pt - 1.0))
                blk.style.font_slot = FontSlot.SONGTI
                blk.style.bold = False
                blk.style.italic = False
                blk.style.font_size_pt = ref_pt
                for ln in blk.lines:
                    ln.style.font_slot = FontSlot.SONGTI
                    ln.style.bold = False
                    ln.style.italic = False
                    ln.style.font_size_pt = ref_pt
                continue

            if blk.type == BlockType.FOOTNOTE:
                fn_pt = max(8.0, min(9.5, body_pt - 1.5))
                blk.style.font_slot = FontSlot.SONGTI
                blk.style.bold = False
                blk.style.italic = False
                blk.style.font_size_pt = fn_pt
                for ln in blk.lines:
                    ln.style.font_slot = FontSlot.SONGTI
                    ln.style.bold = False
                    ln.style.italic = False
                    ln.style.font_size_pt = fn_pt
                continue

            if blk.type == BlockType.CODE:
                blk.style.font_slot = FontSlot.MONO
                blk.style.font_size_pt = max(8.0, min(10.0, body_pt - 1.0))
                for ln in blk.lines:
                    ln.style.font_slot = FontSlot.MONO
                    ln.style.font_size_pt = blk.style.font_size_pt
                continue

            if blk.type == BlockType.PARAGRAPH:
                is_note = bool(NOTE_PREFIX_RE.match(txt))
                is_colored = blk.style.color_hex != "#000000"
                is_term_title = (
                    len(blk.lines) == 1
                    and len(txt) <= 45
                    and not txt.endswith(("。", "；", ";", "：", ":"))
                    and not DASH_PREFIX_RE.match(txt)
                    and bool(re.search(r"[\u4e00-\u9fff][\s\u3000]+[A-Za-z]{2,}", txt))
                )
                if is_term_title:
                    blk.style.font_slot = FontSlot.HEITI
                    blk.style.bold = True
                    blk.style.font_size_pt = body_pt
                elif is_colored:
                    blk.style.font_size_pt = max(body_pt, min(16.0, blk.style.font_size_pt))
                elif is_note and blk.style.font_slot in (FontSlot.FANGSONG, FontSlot.KAITI):
                    blk.style.font_size_pt = max(8.5, min(body_pt, blk.style.font_size_pt))
                    blk.style.bold = False
                else:
                    blk.style.font_slot = body_slot
                    blk.style.bold = False
                    blk.style.italic = False
                    blk.style.font_size_pt = body_pt

                for ln in blk.lines:
                    ln.style.font_slot = blk.style.font_slot
                    ln.style.bold = blk.style.bold
                    ln.style.italic = blk.style.italic
                    ln.style.font_size_pt = blk.style.font_size_pt
                    ln.style.color_hex = blk.style.color_hex

        raw_bgr = None
        if project_dir is not None and page.raw_image_rel:
            raw_path = project_dir / page.raw_image_rel
            if raw_path.exists():
                raw_bgr = cv2.imread(str(raw_path))
        harmonize_page_alignment(page, raw_bgr=raw_bgr)

    return pages
