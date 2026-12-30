"""Pixel-level visual line segmentation, robust line-band pt measurement, atomic inline math,
red-seal-immune color detection, and batched PyTorch font classification.
"""

from __future__ import annotations

import math
import re
from collections import Counter
from typing import Literal, Optional

import cv2
import numpy as np

from app.models.ir import (
    BBox,
    BlockIR,
    BlockType,
    FontSlot,
    InlineSpanIR,
    LineIR,
    PageIR,
    TextStyle,
)
from app.pipeline.math_cleaner import clean_inline_pseudo_math, sanitize_latex_for_mitex
from app.pipeline.preprocess import remove_red_stamp
from app.vision.font_classifier import FontPrediction, PrintedFontClassifier, font_classifier


TEXT_BEARING_TYPES = {
    BlockType.HEADING,
    BlockType.PARAGRAPH,
    BlockType.TOC_ENTRY,
    BlockType.FOOTNOTE,
    BlockType.CODE,
}

STANDARD_CN_PT_STEPS = [
    6.5, 7.5, 8.0, 8.5, 9.0, 9.5, 10.0, 10.5, 11.0, 12.0,
    13.0, 14.0, 15.0, 16.0, 18.0, 20.0, 22.0, 24.0, 26.0, 28.0,
]

# Atomic inline tokens: genuine $...$ math FIRST so it is NEVER chopped by LATIN_RUN_RE!
INLINE_TAG_RE = re.compile(
    r"(\$[^$\n]{1,160}\$|\*\*[^*\n]+\*\*|\*[^*\n]+\*|<u>[^<\n]+</u>|\^[^\^\s]+\^|~[^~\s]+~)"
)
LATIN_RUN_RE = re.compile(r"([A-Za-z0-9][A-Za-z0-9.,:/+\-_%()\[\]=<>±≥≤°℃×÷· ]*[A-Za-z0-9%°℃)\]]|[A-Za-z0-9]+)")


def snap_pt_size(raw_pt: float) -> float:
    clamped = max(7.0, min(28.0, raw_pt))
    nearest = min(STANDARD_CN_PT_STEPS, key=lambda s: abs(s - clamped))
    if abs(nearest - clamped) <= 0.45:
        return nearest
    return round(clamped * 2.0) / 2.0


def _visual_char_width(ch: str) -> float:
    code = ord(ch)
    if ch.isspace():
        return 0.35
    if 0x2E80 <= code <= 0x9FFF or 0xF900 <= code <= 0xFAFF or 0xFF00 <= code <= 0xFFEF or 0x3000 <= code <= 0x303F:
        return 1.0
    return 0.54


def _visual_str_width(s: str) -> float:
    return sum(_visual_char_width(c) for c in s)


def split_inline_spans(text: str, base_color: Optional[str] = None) -> list[InlineSpanIR]:
    """Parse atomic $...$ math + inline style markers (**bold**, *italic*, <u>u</u>, ^sup^, ~sub~) and CJK/Latin runs."""
    if not text:
        return []

    cleaned = clean_inline_pseudo_math(text)
    raw_tokens = INLINE_TAG_RE.split(cleaned)
    spans: list[InlineSpanIR] = []

    for tok in raw_tokens:
        if not tok:
            continue

        # Atomic inline math span — never split by LATIN_RUN_RE!
        if len(tok) >= 3 and tok.startswith("$") and tok.endswith("$"):
            inner_math = sanitize_latex_for_mitex(tok[1:-1])
            if inner_math:
                spans.append(
                    InlineSpanIR(
                        text=inner_math,
                        color_hex=base_color,
                        is_latin=True,
                        is_math=True,
                    )
                )
            continue

        bold: Optional[bool] = None
        italic: Optional[bool] = None
        underline: Optional[bool] = None
        sup = False
        sub = False
        inner = tok

        if tok.startswith("**") and tok.endswith("**") and len(tok) > 4:
            bold = True
            inner = tok[2:-2]
        elif tok.startswith("*") and tok.endswith("*") and len(tok) > 2:
            italic = True
            inner = tok[1:-1]
        elif tok.startswith("<u>") and tok.endswith("</u>") and len(tok) > 7:
            underline = True
            inner = tok[3:-4]
        elif tok.startswith("^") and tok.endswith("^") and len(tok) > 2:
            sup = True
            inner = tok[1:-1]
        elif tok.startswith("~") and tok.endswith("~") and len(tok) > 2:
            sub = True
            inner = tok[1:-1]

        pos = 0
        for m in LATIN_RUN_RE.finditer(inner):
            if m.start() > pos:
                spans.append(
                    InlineSpanIR(
                        text=inner[pos : m.start()],
                        bold=bold,
                        italic=italic,
                        underline=underline,
                        superscript=sup,
                        subscript=sub,
                        color_hex=base_color,
                        is_latin=False,
                    )
                )
            spans.append(
                InlineSpanIR(
                    text=m.group(0),
                    bold=bold,
                    italic=italic,
                    underline=underline,
                    superscript=sup,
                    subscript=sub,
                    color_hex=base_color,
                    is_latin=True,
                )
            )
            pos = m.end()
        if pos < len(inner):
            spans.append(
                InlineSpanIR(
                    text=inner[pos:],
                    bold=bold,
                    italic=italic,
                    underline=underline,
                    superscript=sup,
                    subscript=sub,
                    color_hex=base_color,
                    is_latin=False,
                )
            )

    return spans


def segment_visual_lines(crop_bgr: np.ndarray) -> list[tuple[int, int, int, int]]:
    """Segment a clean red-seal-free text-block crop into visual lines [(x0, y0, x1, y1), ...]."""
    h, w = crop_bgr.shape[:2]
    if h < 6 or w < 6:
        return [(0, 0, w, h)]

    gray = cv2.cvtColor(crop_bgr, cv2.COLOR_BGR2GRAY) if crop_bgr.ndim == 3 else crop_bgr
    ink = (gray < 185).astype(np.uint8)
    row_counts = ink.sum(axis=1)
    min_row_ink = max(2, int(w * 0.004))
    active = row_counts >= min_row_ink

    raw_bands: list[tuple[int, int]] = []
    in_band = False
    start_y = 0
    for y in range(h):
        if active[y] and not in_band:
            in_band = True
            start_y = y
        elif not active[y] and in_band:
            in_band = False
            if y - start_y >= 2:
                raw_bands.append((start_y, y))
    if in_band and h - start_y >= 2:
        raw_bands.append((start_y, h))

    if not raw_bands:
        return [(0, 0, w, h)]

    heights = [b[1] - b[0] for b in raw_bands if (b[1] - b[0]) >= 8]
    est_line_h = float(np.median(heights)) if heights else max(14.0, h / max(1, len(raw_bands)))
    merge_gap = max(2, int(est_line_h * 0.24))

    merged: list[tuple[int, int]] = [raw_bands[0]]
    for y0, y1 in raw_bands[1:]:
        py0, py1 = merged[-1]
        if (y0 - py1) <= merge_gap and (y1 - py0) <= est_line_h * 1.48:
            merged[-1] = (py0, y1)
        else:
            merged.append((y0, y1))

    valid = [b for b in merged if (b[1] - b[0]) >= max(8, int(est_line_h * 0.38))]
    if not valid:
        valid = merged

    lines_px: list[tuple[int, int, int, int]] = []
    for y0, y1 in valid:
        band_ink = ink[y0:y1, :]
        col_counts = band_ink.sum(axis=0)
        xs = np.where(col_counts >= 1)[0]
        if xs.size < 2:
            continue
        lx0 = max(0, int(xs[0]) - 1)
        lx1 = min(w, int(xs[-1]) + 2)
        lines_px.append((lx0, max(0, y0 - 1), lx1, min(h, y1 + 1)))

    return lines_px or [(0, 0, w, h)]


def measure_line_font_pt(
    line_crop_bgr: np.ndarray,
    page_h_px: int,
    page_height_mm: float,
    line_text: str = "",
) -> float:
    """Measure real typography font size (pt) from full visual line ink-band height.

    Using trimmed vertical ink-row span (instead of single-stroke connected components) prevents
    multi-stroke Chinese characters like '前 言' from collapsing to tiny dot heights (5.5pt).
    """
    h, w = line_crop_bgr.shape[:2]
    if h < 4 or page_h_px <= 0:
        return 10.5

    gray = cv2.cvtColor(line_crop_bgr, cv2.COLOR_BGR2GRAY) if line_crop_bgr.ndim == 3 else line_crop_bgr
    ink = gray < 185
    row_sums = ink.sum(axis=1)
    active_rows = np.where(row_sums >= max(2, int(w * 0.005)))[0]

    if active_rows.size >= 4:
        # Robust vertical ink band span (trims isolated 1-2px dust above/below)
        y_top = float(active_rows[0])
        y_bot = float(active_rows[-1])
        band_h_px = max(6.0, y_bot - y_top + 1.0)
    else:
        band_h_px = float(h) * 0.85

    mm_per_px = page_height_mm / float(page_h_px)
    glyph_pt = (band_h_px * mm_per_px) / 25.4 * 72.0

    # CJK full ink band spans ~0.88 of nominal em size; pure Latin mixed-case spans ~0.82
    has_cjk = bool(re.search(r"[\u4e00-\u9fff]", line_text))
    em_ratio = 0.88 if has_cjk else 0.82
    nominal_pt = glyph_pt / em_ratio
    return snap_pt_size(nominal_pt)


def detect_line_text_color(raw_line_bgr: np.ndarray) -> str:
    """Detect genuinely colored text while ignoring red publisher stamps crossing black text."""
    if raw_line_bgr.size == 0 or raw_line_bgr.ndim != 3:
        return "#000000"
    hsv = cv2.cvtColor(raw_line_bgr, cv2.COLOR_BGR2HSV)
    gray = cv2.cvtColor(raw_line_bgr, cv2.COLOR_BGR2GRAY)
    ink_mask = gray < 195
    total_ink = int(ink_mask.sum())
    if total_ink < 15:
        return "#000000"

    # Neutral dark black ink strokes (low saturation, low brightness)
    black_ink = (hsv[:, :, 1] < 45) & (gray < 125)
    black_ratio = float(black_ink.sum()) / float(total_ink)
    # If significant real black text exists in the line, any red pixels are a crossing red stamp — NOT red text!
    if black_ratio >= 0.25:
        return "#000000"

    colored_mask = ink_mask & (hsv[:, :, 1] > 75) & (hsv[:, :, 2] > 55)
    colored_ratio = float(colored_mask.sum()) / float(total_ink)
    if colored_ratio < 0.55:
        return "#000000"

    med_bgr = np.median(raw_line_bgr[colored_mask], axis=0)
    b, g, r = [int(max(0, min(255, round(v)))) for v in med_bgr]
    return f"#{r:02x}{g:02x}{b:02x}"


def allocate_text_to_visual_lines(text: str, line_widths_px: list[int]) -> list[str]:
    """Distribute block text cleanly across detected visual lines preserving original break ratios."""
    n = len(line_widths_px)
    if n <= 1:
        return [text.strip()]

    explicit = [ln.strip() for ln in text.splitlines() if ln.strip()]
    if len(explicit) == n:
        return explicit

    flat = " ".join(explicit) if explicit else text.strip()
    if not flat:
        return [""] * n

    # Tokenize keeping $...$ inline math expressions atomic so they never split mid-formula across two lines
    atoms: list[str] = []
    for tok in INLINE_TAG_RE.split(flat):
        if not tok:
            continue
        if tok.startswith("$") and tok.endswith("$"):
            atoms.append(tok)
        else:
            atoms.extend(list(tok))

    total_px = float(sum(max(1, w) for w in line_widths_px))
    atom_widths = [max(1.5, len(a) * 0.35) if (a.startswith("$") and a.endswith("$")) else _visual_char_width(a) for a in atoms]
    total_vis_w = sum(atom_widths)
    if total_vis_w <= 0:
        return [flat] + [""] * (n - 1)

    allocated: list[str] = []
    pos = 0
    for idx in range(n):
        if idx == n - 1:
            allocated.append("".join(atoms[pos:]).strip())
            break
        target_w = total_vis_w * (max(1, line_widths_px[idx]) / total_px)
        acc = 0.0
        end = pos
        while end < len(atoms) and acc < target_w:
            acc += atom_widths[end]
            end += 1
        # Avoid splitting mid-ASCII word
        if end < len(atoms) and len(atoms[end - 1]) == 1 and atoms[end - 1].isascii() and atoms[end - 1].isalnum():
            if len(atoms[end]) == 1 and atoms[end].isascii() and atoms[end].isalnum():
                back = end - 1
                while back > pos + 2 and atoms[back] != " ":
                    back -= 1
                if atoms[back] == " ":
                    end = back + 1
        # CJK kinsoku (避头点): never let the next wrapped line start with closing/trailing punctuation
        while end < len(atoms) and atoms[end] in "，。、；：！？）》】」』”’.,;:!?)":
            end += 1
        allocated.append("".join(atoms[pos:end]).strip())
        pos = end
        while pos < len(atoms) and atoms[pos] == " ":
            pos += 1

    return allocated


def _infer_line_alignment(
    lx0: int,
    lx1: int,
    block_w: int,
    is_last_line: bool,
    total_lines: int,
    block_type: BlockType,
) -> Literal["left", "center", "right", "justify"]:
    if block_w <= 0:
        return "left"
    left_gap = lx0 / float(block_w)
    right_gap = max(0, block_w - lx1) / float(block_w)
    width_ratio = (lx1 - lx0) / float(block_w)

    if width_ratio < 0.86 and left_gap > 0.08 and right_gap > 0.08 and abs(left_gap - right_gap) < 0.08:
        return "center"
    if width_ratio < 0.85 and right_gap < 0.05 and left_gap > 0.18:
        return "right"
    if total_lines >= 2 and not is_last_line and block_type == BlockType.PARAGRAPH and width_ratio >= 0.88:
        return "justify"
    return "left"


def _is_mostly_latin(text: str) -> bool:
    clean = re.sub(r"\s+", "", text)
    if not clean:
        return False
    cjk = len(re.findall(r"[\u4e00-\u9fff]", clean))
    latin = len(re.findall(r"[A-Za-z0-9]", clean))
    return latin >= 4 and cjk == 0


def analyze_page_lines(
    page: PageIR,
    clean_bgr: np.ndarray,
    raw_bgr: np.ndarray,
    classifier: Optional[PrintedFontClassifier] = None,
) -> PageIR:
    """Populate exact LineIR geometry, font_size_pt, color, inline spans, and FontSlot for all text blocks."""
    clf = classifier or font_classifier
    h_px, w_px = clean_bgr.shape[:2]
    if h_px <= 0 or w_px <= 0:
        return page

    # ALWAYS suppress red publisher seals before line segmentation & font-size measurement
    # so a crossing red stamp can NEVER bridge lines into 40pt blocks!
    meas_bgr = remove_red_stamp(clean_bgr)

    pending_crops: list[np.ndarray] = []
    block_line_meta: list[tuple[BlockIR, list[dict]]] = []

    for blk in page.blocks:
        if blk.type not in TEXT_BEARING_TYPES or not blk.text.strip():
            continue

        # Normalize MinerU over-tagged unit pseudo-LaTeX before line allocation
        blk.text = clean_inline_pseudo_math(blk.text)

        bx0 = max(0, int(round(blk.bbox.x0 * w_px)))
        by0 = max(0, int(round(blk.bbox.y0 * h_px)))
        bx1 = min(w_px, int(round(blk.bbox.x1 * w_px)))
        by1 = min(h_px, int(round(blk.bbox.y1 * h_px)))
        if bx1 - bx0 < 6 or by1 - by0 < 6:
            continue

        crop_meas = meas_bgr[by0:by1, bx0:bx1]
        crop_color = clean_bgr[by0:by1, bx0:bx1]
        bw = bx1 - bx0

        vis_lines = segment_visual_lines(crop_meas)
        line_widths = [max(1, x1 - x0) for x0, _y0, x1, _y1 in vis_lines]
        line_texts = allocate_text_to_visual_lines(blk.text, line_widths)

        entries: list[dict] = []
        for idx, ((lx0, ly0, lx1, ly1), ltxt) in enumerate(zip(vis_lines, line_texts)):
            if not ltxt:
                continue
            lc_meas = crop_meas[ly0:ly1, lx0:lx1]
            lc_color = crop_color[ly0:ly1, lx0:lx1]
            pt = measure_line_font_pt(lc_meas, h_px, page.page_height_mm, line_text=ltxt)
            # Guard against absurd multi-line merged height inside normal body paragraphs
            if blk.type == BlockType.PARAGRAPH and pt > 16.0:
                pt = 10.5
            color_hex = detect_line_text_color(lc_color)
            align = _infer_line_alignment(lx0, lx1, bw, idx == len(vis_lines) - 1, len(vis_lines), blk.type)

            nx0 = max(0.0, min(1.0, (bx0 + lx0) / float(w_px)))
            ny0 = max(0.0, min(1.0, (by0 + ly0) / float(h_px)))
            nx1 = max(nx0 + 0.004, min(1.0, (bx0 + lx1) / float(w_px)))
            ny1 = max(ny0 + 0.004, min(1.0, (by0 + ly1) / float(h_px)))

            crop_idx = len(pending_crops)
            pending_crops.append(lc_meas)
            entries.append(
                {
                    "idx": idx,
                    "crop_idx": crop_idx,
                    "bbox": BBox(x0=nx0, y0=ny0, x1=nx1, y1=ny1),
                    "text": ltxt,
                    "pt": pt,
                    "color_hex": color_hex,
                    "align": align,
                    "indent_ratio": lx0 / float(max(1, bw)),
                }
            )
        if entries:
            block_line_meta.append((blk, entries))

    preds: list[FontPrediction] = clf.predict_batch(pending_crops) if pending_crops else []

    for blk, entries in block_line_meta:
        pts = [e["pt"] for e in entries]
        block_pt = snap_pt_size(float(np.median(pts))) if pts else 10.5

        slot_votes: Counter[FontSlot] = Counter()
        bold_votes = 0
        italic_votes = 0
        for e in entries:
            pr = preds[e["crop_idx"]]
            slot = pr.font_slot
            if blk.type == BlockType.CODE:
                slot = FontSlot.MONO
            elif _is_mostly_latin(e["text"]):
                slot = FontSlot.SANS_EN if slot in (FontSlot.HEITI, FontSlot.YAHEI) else FontSlot.SERIF_EN
            elif slot == FontSlot.MONO:
                slot = pr.best_cjk_slot
            slot_votes[slot] += 1
            if pr.bold:
                bold_votes += 1
            if pr.italic:
                italic_votes += 1

        dominant_slot = slot_votes.most_common(1)[0][0] if slot_votes else FontSlot.SONGTI
        if dominant_slot in (FontSlot.KAITI, FontSlot.FANGSONG):
            pts = [snap_pt_size(p * (0.88 / 0.80)) for p in pts]
            for e in entries:
                e["pt"] = snap_pt_size(e["pt"] * (0.88 / 0.80))
            block_pt = snap_pt_size(float(np.median(pts))) if pts else block_pt

        dominant_bold = (bold_votes >= math.ceil(len(entries) * 0.5)) or (
            blk.type == BlockType.HEADING and dominant_slot == FontSlot.HEITI
        )
        dominant_italic = italic_votes >= math.ceil(len(entries) * 0.5)

        if len(entries) >= 2:
            y_steps = [
                (entries[i + 1]["bbox"].y0 - entries[i]["bbox"].y0) * page.page_height_mm
                for i in range(len(entries) - 1)
            ]
            avg_step_pt = (float(np.median(y_steps)) / 25.4) * 72.0
            leading_em = max(0.35, min(1.5, round((avg_step_pt - block_pt) / max(6.0, block_pt), 2)))
        else:
            leading_em = 0.65

        built_lines: list[LineIR] = []
        for e in entries:
            pr = preds[e["crop_idx"]]
            line_slot = dominant_slot
            if blk.type == BlockType.CODE:
                line_slot = FontSlot.MONO
            elif _is_mostly_latin(e["text"]):
                line_slot = FontSlot.SANS_EN if dominant_slot in (FontSlot.HEITI, FontSlot.YAHEI) else FontSlot.SERIF_EN

            line_bold = pr.bold if pr.used_neural else dominant_bold
            line_italic = pr.italic if pr.used_neural else dominant_italic

            l_style = TextStyle(
                font_slot=line_slot,
                font_size_pt=block_pt if blk.type == BlockType.PARAGRAPH else e["pt"],
                bold=line_bold,
                italic=line_italic,
                color_hex=e["color_hex"],
                leading_em=leading_em,
                align=e["align"],
            )
            base_col = None if e["color_hex"] == "#000000" else e["color_hex"]
            spans = split_inline_spans(e["text"], base_color=base_col)
            # GB/T unheaded numbered clauses (e.g. "B.2.1 血液。", "B.4.1 将流体加温器..."):
            # ONLY the leading clause number is bold while the clause sentence stays regular Songti.
            if e["idx"] == 0 and blk.type == BlockType.PARAGRAPH:
                m_cnum = re.match(r"^([A-Z]\.\d+(?:\.\d+)*|\d+(?:\.\d+)+)\s+(.+)$", e["text"])
                if m_cnum:
                    lead_num = m_cnum.group(1)
                    rest_txt = e["text"][len(lead_num) :]
                    # If the entire first line is a short heading merged above a body line (e.g. "A.7 对条款 5.7.1 的说明\n见 A.4 的说明。"),
                    # bold the whole heading line; otherwise bold ONLY the clause number ("B.4.1")
                    if len(entries) >= 2 and not e["text"].endswith(("。", "；", ";", "，", ",")) and len(e["text"]) <= 28:
                        spans = [InlineSpanIR(text=e["text"], bold=True, color_hex=base_col, is_latin=False)]
                    else:
                        spans = [
                            InlineSpanIR(text=lead_num, bold=True, color_hex=base_col, is_latin=True),
                            *split_inline_spans(rest_txt, base_color=base_col),
                        ]
            built_lines.append(
                LineIR(
                    id=f"{blk.id}_l{e['idx']:02d}",
                    bbox=e["bbox"],
                    text=e["text"],
                    spans=spans,
                    style=l_style,
                    indent_ratio=round(e["indent_ratio"], 3),
                )
            )

        blk.lines = built_lines
        blk.style = TextStyle(
            font_slot=dominant_slot,
            font_size_pt=block_pt,
            bold=dominant_bold,
            italic=dominant_italic,
            color_hex=entries[0]["color_hex"],
            leading_em=leading_em,
            align=entries[0]["align"],
        )

    return page
