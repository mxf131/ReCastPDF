"""XY-Cut multi-column reading order sorter for scanned standards, bilingual tables of contents, and papers.

Preserves classic top-to-bottom order for single-column pages while properly ordering
two-column and multi-column bands (left column top-to-bottom, then right column top-to-bottom)
separated by full-width spanning headings, tables, or figures.
"""

from __future__ import annotations

from typing import TypeVar

from app.parsers.base import RawBlock

T = TypeVar("T", bound=RawBlock)


def _is_spanning_block(blk: RawBlock) -> bool:
    """Return True if a block spans across the horizontal center wide enough to act as a band separator."""
    w = blk.bbox.width
    if w >= 0.60:
        return True
    if w >= 0.44 and blk.bbox.x0 < 0.42 and blk.bbox.x1 > 0.58:
        return True
    return False


def _find_vertical_gutter(blocks: list[RawBlock]) -> float | None:
    """Detect a clean horizontal split coordinate in [0.30, 0.70] separating parallel columns."""
    if len(blocks) < 2:
        return None

    bins = 100
    occ = [0] * bins
    for b in blocks:
        i0 = max(0, min(bins - 1, int(b.bbox.x0 * bins)))
        i1 = max(i0 + 1, min(bins, int(b.bbox.x1 * bins) + 1))
        for k in range(i0, i1):
            occ[k] += 1

    # Search central zone [30..70] for widest contiguous empty gutter
    best_span: tuple[int, int] | None = None
    cur_start: int | None = None
    for k in range(30, 71):
        if occ[k] == 0:
            if cur_start is None:
                cur_start = k
        else:
            if cur_start is not None:
                if best_span is None or (k - cur_start) > (best_span[1] - best_span[0]):
                    best_span = (cur_start, k)
                cur_start = None
    if cur_start is not None:
        if best_span is None or (71 - cur_start) > (best_span[1] - best_span[0]):
            best_span = (cur_start, 71)

    if best_span is None or (best_span[1] - best_span[0]) < 2:
        return None

    split_x = ((best_span[0] + best_span[1]) / 2.0) / float(bins)
    left = [b for b in blocks if b.bbox.x1 <= split_x + 0.015]
    right = [b for b in blocks if b.bbox.x0 >= split_x - 0.015]
    if not left or not right or (len(left) + len(right)) != len(blocks):
        return None

    # Verify the two columns actually share vertical overlap (parallel columns, not single-col staggered lines)
    left_y0, left_y1 = min(b.bbox.y0 for b in left), max(b.bbox.y1 for b in left)
    right_y0, right_y1 = min(b.bbox.y0 for b in right), max(b.bbox.y1 for b in right)
    v_overlap = min(left_y1, right_y1) - max(left_y0, right_y0)
    if v_overlap <= 0.01 and not (len(left) >= 2 and len(right) >= 2):
        return None

    return split_x


def _sort_band(blocks: list[RawBlock], depth: int = 0) -> list[RawBlock]:
    if len(blocks) <= 1 or depth > 4:
        return sorted(blocks, key=lambda b: (round(b.bbox.y0, 3), round(b.bbox.x0, 3)))

    gutter = _find_vertical_gutter(blocks)
    if gutter is None:
        return sorted(blocks, key=lambda b: (round(b.bbox.y0, 3), round(b.bbox.x0, 3)))

    left = [b for b in blocks if b.bbox.x1 <= gutter + 0.015]
    right = [b for b in blocks if b.bbox.x0 >= gutter - 0.015]
    return _sort_band(left, depth + 1) + _sort_band(right, depth + 1)


def sort_blocks_reading_order(blocks: list[RawBlock]) -> list[RawBlock]:
    """Order blocks cleanly respecting headers, spanning dividers, multi-column zones, and footers."""
    if len(blocks) <= 1:
        return list(blocks)

    headers = sorted(
        [b for b in blocks if b.kind == "header"],
        key=lambda b: (round(b.bbox.y0, 3), round(b.bbox.x0, 3)),
    )
    footers = sorted(
        [b for b in blocks if b.kind in ("footer", "page_number")],
        key=lambda b: (round(b.bbox.y0, 3), round(b.bbox.x0, 3)),
    )
    body = [b for b in blocks if b.kind not in ("header", "footer", "page_number")]

    if len(body) <= 1:
        return headers + body + footers

    # Split body into horizontal bands around wide spanning elements
    spanning = sorted(
        [b for b in body if _is_spanning_block(b)],
        key=lambda b: (round(b.bbox.y0, 3), round(b.bbox.x0, 3)),
    )
    narrow = [b for b in body if not _is_spanning_block(b)]

    if not narrow:
        return headers + spanning + footers

    if not spanning:
        return headers + _sort_band(narrow) + footers

    ordered_body: list[RawBlock] = []
    remaining_narrow = list(narrow)

    for sp in spanning:
        sp_mid_y = (sp.bbox.y0 + sp.bbox.y1) * 0.5
        above = [b for b in remaining_narrow if (b.bbox.y0 + b.bbox.y1) * 0.5 < sp_mid_y]
        remaining_narrow = [b for b in remaining_narrow if (b.bbox.y0 + b.bbox.y1) * 0.5 >= sp_mid_y]
        if above:
            ordered_body.extend(_sort_band(above))
        ordered_body.append(sp)

    if remaining_narrow:
        ordered_body.extend(_sort_band(remaining_narrow))

    return headers + ordered_body + footers
