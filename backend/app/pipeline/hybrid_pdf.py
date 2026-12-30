"""Hybrid PDF native text layer detection and OCR cross-checking utilities.

When an input PDF already embeds a clean Unicode text layer (e.g. watermarked vector PDFs or
searchable hybrid PDFs), this module extracts normalized native text blocks and cross-checks
critical numeric values, units, and standard codes against OCR output.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Literal

import pymupdf as fitz

from app.models.ir import AnomalyFlag, BBox, BlockType, PageIR


NUM_UNIT_RE = re.compile(
    r"\d+(?:\.\d+)?(?:\s*(?:mm|cm|m|km|kPa|MPa|Pa|℃|°C|%|mL|L|kg|g|mg|Hz|kHz|MHz|V|mV|A|mA|W|Ω))?"
)


def _bbox_iou(a: BBox, b: BBox) -> float:
    ix0 = max(a.x0, b.x0)
    iy0 = max(a.y0, b.y0)
    ix1 = min(a.x1, b.x1)
    iy1 = min(a.y1, b.y1)
    inter = max(0.0, ix1 - ix0) * max(0.0, iy1 - iy0)
    if inter <= 0.0:
        return 0.0
    area_a = max(1e-6, a.width * a.height)
    area_b = max(1e-6, b.width * b.height)
    return inter / max(1e-6, area_a + area_b - inter)


def extract_native_text_blocks(
    pdf_path: Path,
    source_pdf_page: int,
    split_side: Literal["full", "left", "right"] = "full",
) -> list[dict]:
    """Extract reliable normalized native text blocks from a PDF page (returns [] for pure scans)."""
    if not pdf_path.exists():
        return []
    try:
        with fitz.open(str(pdf_path)) as doc:
            if source_pdf_page < 0 or source_pdf_page >= len(doc):
                return []
            page = doc.load_page(source_pdf_page)
            pw, ph = float(page.rect.width), float(page.rect.height)
            if pw <= 1.0 or ph <= 1.0:
                return []
            raw_blocks = page.get_text("blocks")
    except Exception:
        return []

    out: list[dict] = []
    valid_chars = 0
    bad_chars = 0

    for item in raw_blocks:
        if len(item) < 7:
            continue
        x0, y0, x1, y1, text, _bno, btype = item[:7]
        if btype != 0:  # 0 = text block
            continue
        cleaned = re.sub(r"\s+", " ", str(text or "")).strip()
        if not cleaned:
            continue

        nx0, ny0 = max(0.0, min(1.0, float(x0) / pw)), max(0.0, min(1.0, float(y0) / ph))
        nx1, ny1 = max(0.0, min(1.0, float(x1) / pw)), max(0.0, min(1.0, float(y1) / ph))

        if split_side == "left":
            if nx0 >= 0.50:
                continue
            nx0 = max(0.0, min(1.0, nx0 * 2.0))
            nx1 = max(nx0 + 0.005, min(1.0, min(0.50, nx1) * 2.0))
        elif split_side == "right":
            if nx1 <= 0.50:
                continue
            nx0 = max(0.0, min(1.0, (max(0.50, nx0) - 0.50) * 2.0))
            nx1 = max(nx0 + 0.005, min(1.0, (nx1 - 0.50) * 2.0))

        for ch in cleaned:
            if ch == "\ufffd" or ord(ch) < 32:
                bad_chars += 1
            elif ch.isalnum() or "\u4e00" <= ch <= "\u9fff":
                valid_chars += 1

        out.append({"bbox": [round(nx0, 4), round(ny0, 4), round(nx1, 4), round(ny1, 4)], "text": cleaned})

    total = valid_chars + bad_chars
    if valid_chars < 12 or total == 0 or (bad_chars / float(total)) > 0.12:
        return []
    return out


def _extract_numeric_signature(text: str) -> list[str]:
    norm = text.replace("°C", "℃").replace(" ", "")
    return [m.group(0) for m in NUM_UNIT_RE.finditer(norm) if any(c.isdigit() for c in m.group(0))]


def cross_check_page_with_native_text(page_ir: PageIR, native_blocks: list[dict]) -> list[AnomalyFlag]:
    """Compare OCR text blocks against native PDF text blocks and flag critical numeric/symbol discrepancies."""
    if not native_blocks:
        return []

    parsed_native = [
        (BBox(x0=nb["bbox"][0], y0=nb["bbox"][1], x1=nb["bbox"][2], y1=nb["bbox"][3]), str(nb["text"]))
        for nb in native_blocks
        if len(nb.get("bbox", [])) == 4 and nb.get("text")
    ]
    if not parsed_native:
        return []

    flags: list[AnomalyFlag] = []
    for blk in page_ir.blocks:
        if blk.type not in (BlockType.PARAGRAPH, BlockType.HEADING, BlockType.FOOTNOTE) or not blk.text.strip():
            continue

        best_iou = 0.0
        best_native = ""
        for nbb, ntxt in parsed_native:
            iou = _bbox_iou(blk.bbox, nbb)
            if iou > best_iou:
                best_iou = iou
                best_native = ntxt

        if best_iou < 0.35 or not best_native:
            continue

        ocr_nums = _extract_numeric_signature(blk.text)
        nat_nums = _extract_numeric_signature(best_native)
        if ocr_nums and nat_nums and ocr_nums != nat_nums:
            flags.append(
                AnomalyFlag(
                    code="text_layer_mismatch",
                    severity="warning",
                    message=(
                        f"原生文本层与 OCR 数值存在差异（OCR: {', '.join(ocr_nums[:4])} vs "
                        f"原层: {', '.join(nat_nums[:4])}），建议重点核对小数点与单位"
                    ),
                    block_id=blk.id,
                )
            )
    return flags
