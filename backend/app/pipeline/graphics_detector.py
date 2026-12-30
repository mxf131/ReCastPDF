"""Non-table decorative vector graphics detector (horizontal divider rules, callout boxes, shading rects)."""

from __future__ import annotations

import cv2
import numpy as np

from app.models.ir import BBox, BlockType, PageIR, VectorGraphicIR
from app.pipeline.preprocess import remove_red_stamp


def detect_decorative_graphics(
    page: PageIR,
    clean_bgr: np.ndarray,
    raw_bgr: np.ndarray,
) -> list[VectorGraphicIR]:
    """Detect prominent non-table horizontal rules, bordered boxes, and gray shading rectangles."""
    h, w = clean_bgr.shape[:2]
    if h < 50 or w < 50:
        return []

    meas_bgr = remove_red_stamp(clean_bgr)
    gray = cv2.cvtColor(meas_bgr, cv2.COLOR_BGR2GRAY)
    _, bw_inv = cv2.threshold(gray, 190, 255, cv2.THRESH_BINARY_INV)

    # Mask out tables, figures, and top/bottom header-footer bands (handled cleanly by templates)
    mask = np.ones((h, w), dtype=np.uint8)
    mask[: int(h * 0.08), :] = 0
    mask[int(h * 0.92) :, :] = 0
    for blk in page.blocks:
        if blk.type in (BlockType.TABLE, BlockType.FIGURE, BlockType.HEADER_FOOTER):
            x0 = max(0, int(blk.bbox.x0 * w) - 8)
            y0 = max(0, int(blk.bbox.y0 * h) - 8)
            x1 = min(w, int(blk.bbox.x1 * w) + 8)
            y1 = min(h, int(blk.bbox.y1 * h) + 8)
            mask[y0:y1, x0:x1] = 0

    masked_bw = bw_inv * mask
    graphics: list[VectorGraphicIR] = []
    g_seq = 0

    # 1. Detect prominent horizontal divider lines (> 18% page width, thin height)
    min_line_w = max(60, int(w * 0.18))
    h_kern = cv2.getStructuringElement(cv2.MORPH_RECT, (min_line_w, 1))
    h_only = cv2.morphologyEx(masked_bw, cv2.MORPH_OPEN, h_kern)
    n_lbl, _lbl, stats, _ = cv2.connectedComponentsWithStats(h_only, connectivity=8)

    for i in range(1, n_lbl):
        lx = int(stats[i, cv2.CC_STAT_LEFT])
        ly = int(stats[i, cv2.CC_STAT_TOP])
        lw = int(stats[i, cv2.CC_STAT_WIDTH])
        lh = int(stats[i, cv2.CC_STAT_HEIGHT])
        if lw >= min_line_w and lh <= max(14, int(h * 0.008)) and (lw / float(max(1, lh))) >= 18.0:
            stroke_pt = max(0.45, min(2.5, round((lh / float(h)) * (page.page_height_mm / 25.4) * 72.0, 2)))
            g_seq += 1
            graphics.append(
                VectorGraphicIR(
                    id=f"p{page.page_index:04d}_g{g_seq:02d}",
                    kind="hline",
                    bbox=BBox(
                        x0=max(0.0, lx / float(w)),
                        y0=max(0.0, ly / float(h)),
                        x1=min(1.0, (lx + lw) / float(w)),
                        y1=min(1.0, (ly + max(2, lh)) / float(h)),
                    ),
                    stroke_pt=stroke_pt,
                    stroke_color="#000000",
                )
            )

    # 2. Detect large rectangular callout / code borders outside tables & figures
    contours, _ = cv2.findContours(masked_bw, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    for cnt in contours:
        rx, ry, rw, rh = cv2.boundingRect(cnt)
        if rw < w * 0.25 or rh < h * 0.035 or rh > h * 0.80:
            continue
        peri = cv2.arcLength(cnt, True)
        approx = cv2.approxPolyDP(cnt, 0.02 * peri, True)
        if len(approx) != 4:
            continue
        # Verify it's actually a hollow frame (edges have dark ink, interior mostly open)
        top_cov = (masked_bw[ry : ry + 4, rx : rx + rw] > 0).mean()
        bot_cov = (masked_bw[max(0, ry + rh - 4) : ry + rh, rx : rx + rw] > 0).mean()
        left_cov = (masked_bw[ry : ry + rh, rx : rx + 4] > 0).mean()
        right_cov = (masked_bw[ry : ry + rh, max(0, rx + rw - 4) : rx + rw] > 0).mean()
        if min(top_cov, bot_cov, left_cov, right_cov) < 0.60:
            continue

        # Sample optional light-gray fill inside the rectangle
        fill_hex = None
        if raw_bgr.shape[:2] == (h, w):
            sub_raw = cv2.cvtColor(raw_bgr[ry + 6 : ry + rh - 6, rx + 6 : rx + rw - 6], cv2.COLOR_BGR2GRAY)
            bg_px = sub_raw[sub_raw >= 150]
            if bg_px.size > 50:
                med = float(np.median(bg_px))
                if 185.0 <= med <= 242.0:
                    v = int(round(med))
                    fill_hex = f"#{v:02x}{v:02x}{v:02x}"

        g_seq += 1
        graphics.append(
            VectorGraphicIR(
                id=f"p{page.page_index:04d}_g{g_seq:02d}",
                kind="rect",
                bbox=BBox(
                    x0=max(0.0, rx / float(w)),
                    y0=max(0.0, ry / float(h)),
                    x1=min(1.0, (rx + rw) / float(w)),
                    y1=min(1.0, (ry + rh) / float(h)),
                ),
                stroke_pt=0.6,
                stroke_color="#333333",
                fill_color=fill_hex,
            )
        )

    return graphics
