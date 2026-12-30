"""OpenCV wireframe-level table geometry extraction:
- Exact column widths (col_widths) & row heights (row_heights_mm)
- Per-cell border stroke classification (thick / thin / dashed / none)
- Per-cell gray shading background detection (bg_color_hex)
- Diagonal split header detection (diagonal_slash)
- Automatic clean PNG / SVG fallback figure asset generation
"""

from __future__ import annotations

from collections import Counter
from pathlib import Path
import cv2
import numpy as np

from app.models.ir import BBox, BorderStyle, TableData
from app.pipeline.figures import crop_normalized_bbox, extract_figure_assets
from app.pipeline.math_cleaner import clean_inline_pseudo_math
from app.pipeline.preprocess import remove_red_stamp


def _cluster_peaks(positions: np.ndarray, min_gap: int) -> list[int]:
    if positions.size == 0:
        return []
    sorted_pos = np.sort(positions)
    clusters: list[list[int]] = [[int(sorted_pos[0])]]
    for p in sorted_pos[1:]:
        if int(p) - clusters[-1][-1] <= min_gap:
            clusters[-1].append(int(p))
        else:
            clusters.append([int(p)])
    return [int(round(float(np.mean(c)))) for c in clusters]


def _classify_edge_border(bw_inv: np.ndarray, x0: int, y0: int, x1: int, y1: int, horizontal: bool) -> BorderStyle:
    """Inspect a thin strip along a cell edge and classify as none / dashed / thin / thick."""
    h, w = bw_inv.shape[:2]
    pad = 4
    if horizontal:
        sy0, sy1 = max(0, y0 - pad), min(h, y0 + pad + 1)
        sx0, sx1 = max(0, x0 + 3), min(w, x1 - 3)
        if sy1 <= sy0 or sx1 <= sx0 + 4:
            return "thin"
        strip = bw_inv[sy0:sy1, sx0:sx1] > 0
        # Column coverage along the horizontal line
        col_hit = strip.any(axis=0)
        coverage = float(col_hit.mean())
        if coverage < 0.22:
            return "none"
        # Detect dashed segments (multiple on/off transitions)
        transitions = int(np.abs(np.diff(col_hit.astype(np.int8))).sum())
        if 0.22 <= coverage <= 0.78 and transitions >= 6:
            return "dashed"
        # Estimate stroke thickness (median vertical ink count on hit columns)
        thickness = float(np.median(strip.sum(axis=0)[col_hit])) if col_hit.any() else 1.0
        return "thick" if thickness >= 3.2 else "thin"
    else:
        sx0, sx1 = max(0, x0 - pad), min(w, x0 + pad + 1)
        sy0, sy1 = max(0, y0 + 3), min(h, y1 - 3)
        if sx1 <= sx0 or sy1 <= sy0 + 4:
            return "thin"
        strip = bw_inv[sy0:sy1, sx0:sx1] > 0
        row_hit = strip.any(axis=1)
        coverage = float(row_hit.mean())
        if coverage < 0.22:
            return "none"
        transitions = int(np.abs(np.diff(row_hit.astype(np.int8))).sum())
        if 0.22 <= coverage <= 0.78 and transitions >= 6:
            return "dashed"
        thickness = float(np.median(strip.sum(axis=1)[row_hit])) if row_hit.any() else 1.0
        return "thick" if thickness >= 3.2 else "thin"


def _detect_cell_gray_bg(raw_crop: np.ndarray, cx0: int, cy0: int, cx1: int, cy1: int) -> str | None:
    """Detect uniform light-gray background shading inside a table cell."""
    cw, ch = cx1 - cx0, cy1 - cy0
    if cw < 14 or ch < 12:
        return None
    mx, my = max(3, int(cw * 0.12)), max(3, int(ch * 0.16))
    sub = raw_crop[cy0 + my : cy1 - my, cx0 + mx : cx1 - mx]
    if sub.size == 0:
        return None
    gray = cv2.cvtColor(sub, cv2.COLOR_BGR2GRAY) if sub.ndim == 3 else sub
    # Exclude dark text strokes (< 140)
    bg_pixels = gray[gray >= 145]
    if bg_pixels.size < 20:
        return None
    med = float(np.median(bg_pixels))
    # Distinct gray shading (significantly darker than white paper >= 244, brighter than dark gray)
    if 175.0 <= med <= 238.0:
        v = int(round(med))
        return f"#{v:02x}{v:02x}{v:02x}"
    return None


def _detect_cell_text_align(
    text_only_mask: np.ndarray,
    cx0: int,
    cy0: int,
    cx1: int,
    cy1: int,
    default_align: str = "left",
) -> str:
    """Measure horizontal text-ink balance inside a table cell (with gridlines already stripped)."""
    cw, ch = cx1 - cx0, cy1 - cy0
    if cw < 24 or ch < 12:
        return default_align
    pad_x, pad_y = max(8, int(cw * 0.04)), max(6, int(ch * 0.16))
    sub = text_only_mask[cy0 + pad_y : cy1 - pad_y, cx0 + pad_x : cx1 - pad_x]
    if sub.size == 0:
        return default_align
    _, ink_xs = np.where(sub > 0)
    if ink_xs.size < 8:
        return default_align
    sw = float(sub.shape[1])
    x_lo = float(np.percentile(ink_xs, 5))
    x_hi = float(np.percentile(ink_xs, 95))
    left_gap = x_lo / sw
    right_gap = (sw - 1.0 - x_hi) / sw
    if (x_hi - x_lo) / sw > 0.85:
        return "left"
    if left_gap > 0.12 and right_gap > 0.12 and abs(left_gap - right_gap) < 0.18:
        return "center"
    if right_gap < 0.12 and left_gap > 0.28:
        return "right"
    return "left"


def _detect_diagonal_slash(bw_inv: np.ndarray, cx0: int, cy0: int, cx1: int, cy1: int) -> bool:
    """Detect a top-left to bottom-right diagonal header divider inside a cell."""
    cw, ch = cx1 - cx0, cy1 - cy0
    if cw < 30 or ch < 20:
        return False
    sub = bw_inv[cy0 + 4 : cy1 - 4, cx0 + 4 : cx1 - 4]
    sh, sw = sub.shape[:2]
    if sh < 12 or sw < 16:
        return False

    # Sample along the main diagonal (0,0) -> (sw-1, sh-1) with +/- 3px band
    steps = max(20, min(sw, sh))
    hits = 0
    for i in range(steps):
        t = i / float(steps - 1)
        px = int(round(t * (sw - 1)))
        py = int(round(t * (sh - 1)))
        y_lo, y_hi = max(0, py - 3), min(sh, py + 4)
        x_lo, x_hi = max(0, px - 3), min(sw, px + 4)
        if (sub[y_lo:y_hi, x_lo:x_hi] > 0).any():
            hits += 1
    return (hits / float(steps)) >= 0.72


def analyze_table_geometry(
    table: TableData,
    raw_page_bgr: np.ndarray,
    clean_page_bgr: np.ndarray,
    bbox: BBox,
    page_height_mm: float,
    figures_dir: Path,
    project_dir: Path,
    table_id: str,
    auto_vectorize: bool = True,
) -> TableData:
    """Measure exact table wireframe geometry and generate fallback figure asset."""
    # Always generate clean fallback PNG/SVG for complex/irregular table toggle
    table.fallback_figure = extract_figure_assets(
        raw_page_bgr=raw_page_bgr,
        clean_page_bgr=clean_page_bgr,
        bbox=bbox,
        figures_dir=figures_dir,
        project_dir=project_dir,
        fig_id=f"tbl_{table_id}",
        caption=table.caption,
        auto_vectorize=auto_vectorize,
    )

    if not table.rows:
        return table

    # Clean unit pseudo-LaTeX inside every table cell & note
    for row in table.rows:
        for cell in row:
            cell.text = clean_inline_pseudo_math(cell.text)
    table.notes = [clean_inline_pseudo_math(n) for n in table.notes]

    # Always suppress red publisher seals before wireframe & alignment measurement!
    meas_page = remove_red_stamp(clean_page_bgr)
    page_h_px = meas_page.shape[0]
    crop_clean = crop_normalized_bbox(meas_page, bbox, pad_px=6)
    crop_raw = crop_normalized_bbox(meas_page, bbox, pad_px=6)
    th, tw = crop_clean.shape[:2]
    if th < 20 or tw < 20:
        return table

    gray = cv2.cvtColor(crop_clean, cv2.COLOR_BGR2GRAY)
    _, bw_inv = cv2.threshold(gray, 200, 255, cv2.THRESH_BINARY_INV)

    # Extract horizontal and vertical gridlines via morphological opening
    h_kern = cv2.getStructuringElement(cv2.MORPH_RECT, (max(25, tw // 8), 1))
    v_kern = cv2.getStructuringElement(cv2.MORPH_RECT, (1, max(20, th // 6)))
    h_lines = cv2.morphologyEx(bw_inv, cv2.MORPH_OPEN, h_kern)
    v_lines = cv2.morphologyEx(bw_inv, cv2.MORPH_OPEN, v_kern)

    h_rows_hit = np.where(h_lines.sum(axis=1) > tw * 255 * 0.25)[0]
    v_cols_hit = np.where(v_lines.sum(axis=0) > th * 255 * 0.20)[0]

    ys = _cluster_peaks(h_rows_hit, min_gap=max(6, int(th * 0.02)))
    xs = _cluster_peaks(v_cols_hit, min_gap=max(8, int(tw * 0.02)))

    num_rows = len(table.rows)
    num_cols = max(sum(c.colspan for c in row) for row in table.rows) or 1

    # Remember whether horizontal & vertical gridlines were verified 1:1 against actual table rows/cols.
    # IMPORTANT: Do NOT prepend y=0 above ys[0] because TableBlock.bbox often includes the caption text above the grid!
    h_grid_verified = len(ys) == num_rows + 1
    v_grid_verified = len(xs) == num_cols + 1

    if len(ys) < 2:
        ys = [0, th - 1]
    elif len(ys) < num_rows + 1:
        # Keep detected grid top/bottom without inventing a fake caption row at y=0
        h_grid_verified = False

    if len(xs) >= 2:
        if xs[0] > tw * 0.08:
            xs = [0] + xs
        if (tw - 1 - xs[-1]) > tw * 0.08:
            xs = xs + [tw - 1]
        v_grid_verified = len(xs) == num_cols + 1

    if v_grid_verified:
        total_span = float(max(1, xs[-1] - xs[0]))
        table.col_widths = [round((xs[i + 1] - xs[i]) / total_span, 4) for i in range(num_cols)]
    else:
        col_weights = [1.0] * num_cols
        for row in table.rows:
            c_pos = 0
            for cell in row:
                if cell.colspan == 1 and c_pos < num_cols:
                    col_weights[c_pos] = max(col_weights[c_pos], min(24.0, len(cell.text) + 2.0))
                c_pos += cell.colspan
        w_sum = sum(col_weights) or 1.0
        table.col_widths = [round(w / w_sum, 4) for w in col_weights]
        xs = [0]
        acc = 0.0
        for cw in table.col_widths:
            acc += cw
            xs.append(min(tw - 1, int(round(acc * (tw - 1)))))

    mm_per_px = page_height_mm / float(max(1, page_h_px))
    if h_grid_verified:
        table.row_heights_mm = [round((ys[r + 1] - ys[r]) * mm_per_px, 2) for r in range(num_rows)]
        # Measure exact gap from block top (which may include caption) to the first horizontal gridline
        pad_px = 6
        grid_offset_px = max(0, ys[0] - pad_px)
        table.grid_top_offset_mm = round(grid_offset_px * mm_per_px, 2) if grid_offset_px > 4 else 0.0
    else:
        top_y, bot_y = ys[0], ys[-1]
        ys = [int(round(top_y + (bot_y - top_y) * r / float(num_rows))) for r in range(num_rows + 1)]
        table.row_heights_mm = [round((ys[r + 1] - ys[r]) * mm_per_px, 2) for r in range(num_rows)]
        if len(h_rows_hit) > 0:
            grid_offset_px = max(0, int(ys[0]) - 6)
            table.grid_top_offset_mm = round(grid_offset_px * mm_per_px, 2) if grid_offset_px > 4 else 0.0

    # Check if outer left/right borders are genuinely missing (only when vertical grid is verified!)
    if v_grid_verified:
        left_border_type = _classify_edge_border(bw_inv, xs[0], ys[0], xs[0], ys[-1], horizontal=False)
        right_border_type = _classify_edge_border(bw_inv, xs[-1], ys[0], xs[-1], ys[-1], horizontal=False)
        if left_border_type == "none" and right_border_type == "none":
            table.style = "three_line"

    grid_verified = h_grid_verified and v_grid_verified

    # Strip detected horizontal/vertical gridlines (with small tilt margin) before measuring cell text alignment
    h_strip = cv2.dilate(h_lines, cv2.getStructuringElement(cv2.MORPH_RECT, (1, 9)))
    v_strip = cv2.dilate(v_lines, cv2.getStructuringElement(cv2.MORPH_RECT, (9, 1)))
    text_only_mask = ((gray < 165) & (h_strip == 0) & (v_strip == 0)).astype(np.uint8) * 255

    occupied: set[tuple[int, int]] = set()
    col_align_votes: dict[int, Counter[str]] = {c: Counter() for c in range(num_cols)}
    cell_coords: list[tuple[int, int, object]] = []

    for r_idx, row in enumerate(table.rows):
        c_idx = 0
        for cell in row:
            while (r_idx, c_idx) in occupied:
                c_idx += 1
            for dr in range(cell.rowspan):
                for dc in range(cell.colspan):
                    occupied.add((r_idx + dr, c_idx + dc))

            c_end = min(num_cols, c_idx + cell.colspan)
            r_end = min(num_rows, r_idx + cell.rowspan)
            cx0, cx1 = xs[min(c_idx, len(xs) - 1)], xs[min(c_end, len(xs) - 1)]
            cy0, cy1 = ys[min(r_idx, len(ys) - 1)], ys[min(r_end, len(ys) - 1)]

            if grid_verified and cx1 > cx0 + 4 and cy1 > cy0 + 4:
                cell.border_top = _classify_edge_border(bw_inv, cx0, cy0, cx1, cy0, horizontal=True)
                cell.border_bottom = _classify_edge_border(bw_inv, cx0, cy1, cx1, cy1, horizontal=True)
                cell.border_left = _classify_edge_border(bw_inv, cx0, cy0, cx0, cy1, horizontal=False)
                cell.border_right = _classify_edge_border(bw_inv, cx1, cy0, cx1, cy1, horizontal=False)
            else:
                # Safe crisp GB/T full grid borders — NEVER drop lines on unverified interpolated coords!
                cell.border_top = "thick" if r_idx == 0 else "thin"
                cell.border_bottom = "thick" if r_end >= num_rows else "thin"
                cell.border_left = "none" if table.style == "three_line" else "thin"
                cell.border_right = "none" if table.style == "three_line" else "thin"

            if cx1 > cx0 + 4 and cy1 > cy0 + 4:
                cell.bg_color_hex = _detect_cell_gray_bg(crop_raw, cx0, cy0, cx1, cy1)
                detected_align = _detect_cell_text_align(text_only_mask, cx0, cy0, cx1, cy1, default_align=cell.align)
                cell.align = detected_align  # type: ignore[assignment]
                if cell.colspan == 1 and c_idx < num_cols:
                    col_align_votes[c_idx][detected_align] += 1
                    cell_coords.append((r_idx, c_idx, cell))

                if r_idx == 0 and c_idx == 0 and _detect_diagonal_slash(bw_inv, cx0, cy0, cx1, cy1):
                    cell.diagonal_slash = True
                    parts = [p.strip() for p in cell.text.replace("\n", "/").split("/") if p.strip()]
                    if len(parts) >= 2:
                        cell.diagonal_bottom_text = parts[0]
                        cell.diagonal_top_text = parts[1]
                    else:
                        cell.diagonal_bottom_text = cell.text

            c_idx += cell.colspan

    # Harmonize column alignment so one noisy cell doesn't randomly jump right/left inside a centered column
    for c_idx, votes in col_align_votes.items():
        if not votes:
            continue
        top_align, top_cnt = votes.most_common(1)[0]
        total = sum(votes.values())
        if total >= 3 and top_cnt / float(total) >= 0.55:
            for r_idx, ci, cell in cell_coords:
                if ci == c_idx and not cell.diagonal_slash:  # type: ignore[attr-defined]
                    cell.align = top_align  # type: ignore[attr-defined]

    return table
