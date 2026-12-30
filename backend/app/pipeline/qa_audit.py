"""Full-document Quality Audit (QA Dashboard) engine.

Aggregates per-page overlay alignment scores, layout overflow & formula fallback counts,
and cross-page structural consistency checks (clause numbering, figure/table numbering,
logical page number continuity, and standard code consistency).
"""

from __future__ import annotations

import json
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

import cv2

from app.models.ir import BlockType, PageIR, PageLayoutMode, StandardMeta
from app.renderer.compiler import (
    compile_single_page_with_convergence,
    compute_overlay_alignment_score,
    render_pdf_bytes_to_png,
    update_page_overflow_anomalies,
)
from app.services.font_manager import FontSlotMapping
from app.services.project_store import ProjectStore


ROMAN_MAP = {
    "I": 1, "II": 2, "III": 3, "IV": 4, "V": 5, "VI": 6, "VII": 7, "VIII": 8, "IX": 9, "X": 10,
    "XI": 11, "XII": 12, "XIII": 13, "XIV": 14, "XV": 15,
    "Ⅰ": 1, "Ⅱ": 2, "Ⅲ": 3, "Ⅳ": 4, "Ⅴ": 5, "Ⅵ": 6, "Ⅶ": 7, "Ⅷ": 8, "Ⅸ": 9, "Ⅹ": 10,
}

FIG_NUM_RE = re.compile(r"^图\s*(\d+)")
TBL_NUM_RE = re.compile(r"^表\s*(\d+)")


def _check_sequence_gaps(items: list[tuple[int, int, str]], label: str) -> list[dict]:
    """Detect missing integers in an expected ascending 1, 2, 3... sequence."""
    issues: list[dict] = []
    seen: list[tuple[int, int, str]] = []
    for num, p_idx, block_id in items:
        if seen and num == seen[-1][0]:
            continue  # continuation table/figure
        seen.append((num, p_idx, block_id))

    for i in range(1, len(seen)):
        prev_num, _prev_p, _prev_b = seen[i - 1]
        cur_num, cur_p, cur_b = seen[i]
        if cur_num > prev_num + 1:
            missing = ", ".join(str(x) for x in range(prev_num + 1, cur_num))
            issues.append(
                {
                    "code": f"{label}_sequence_gap",
                    "severity": "warning",
                    "page_index": cur_p,
                    "block_id": cur_b,
                    "message": f"{label}编号跳号：从 {prev_num} 直接跳至 {cur_num}（可能漏识别 {missing}）",
                }
            )
    return issues


def run_project_qa_audit(
    project_id: str,
    pages: list[PageIR],
    meta: StandardMeta,
    store: ProjectStore,
    slot_mapping: Optional[FontSlotMapping] = None,
    compute_missing_scores: bool = True,
) -> dict:
    """Run full-document QA audit and save qa_report.json inside the project directory."""
    sorted_pages = sorted(pages, key=lambda p: p.page_index)
    pdir = store.project_dir(project_id)

    page_reports: list[dict] = []
    global_issues: list[dict] = []

    top_clauses: list[tuple[int, int, str]] = []
    sub_clauses: dict[str, list[tuple[int, int, str]]] = {}
    fig_nums: list[tuple[int, int, str]] = []
    tbl_nums: list[tuple[int, int, str]] = []
    arabic_pages: list[tuple[int, int]] = []
    roman_pages: list[tuple[int, int]] = []

    for page in sorted_pages:
        score: Optional[float] = None
        score_path = store.page_preview_score_path(project_id, page.page_index)
        if score_path.exists():
            try:
                score = float(score_path.read_text(encoding="utf-8").strip())
            except ValueError:
                score = None

        if score is None and compute_missing_scores and page.layout_mode != PageLayoutMode.COVER:
            clean_path = store.page_clean_image_path(project_id, page.page_index)
            if clean_path.exists():
                clean_bgr = cv2.imread(str(clean_path))
                if clean_bgr is not None:
                    pdf_path = store.page_preview_pdf_path(project_id, page.page_index)
                    if not pdf_path.exists():
                        res = compile_single_page_with_convergence(page, meta, pdir, slot_mapping=slot_mapping)
                        update_page_overflow_anomalies(page, res)
                        store.save_page_ir(project_id, page)
                        pdf_path.parent.mkdir(parents=True, exist_ok=True)
                        pdf_path.write_bytes(res.pdf_bytes)
                    png_bytes = render_pdf_bytes_to_png(pdf_path.read_bytes(), target_width=1000)
                    score = compute_overlay_alignment_score(clean_bgr, png_bytes)
                    score_path.parent.mkdir(parents=True, exist_ok=True)
                    score_path.write_text(f"{score:.3f}", encoding="utf-8")

        has_overflow = any(a.code == "page_overflow" for a in page.anomalies)
        fallback_formulas = [a for a in page.anomalies if a.code == "formula_compile_fallback"]
        page_issue_msgs = [a.message for a in page.anomalies]
        if score is not None and score < 0.45 and page.layout_mode == PageLayoutMode.FACSIMILE and any(
            b.type != BlockType.HEADER_FOOTER for b in page.blocks
        ):
            page_issue_msgs.append(f"版面叠图重合度偏低 ({int(round(score * 100))}%)，建议打开叠图对比检查漏块或偏移")

        page_reports.append(
            {
                "page_index": page.page_index,
                "display_page_num": page.display_page_num,
                "status": page.status,
                "layout_mode": page.layout_mode.value,
                "alignment_score": score,
                "anomaly_count": len(page.anomalies),
                "has_overflow": has_overflow,
                "fallback_formula_count": len(fallback_formulas),
                "issues": page_issue_msgs,
            }
        )

        # Page number sequence collection
        pnum = (page.display_page_num or "").strip()
        if pnum.isdigit():
            arabic_pages.append((int(pnum), page.page_index))
        elif pnum.upper() in ROMAN_MAP:
            roman_pages.append((ROMAN_MAP[pnum.upper()], page.page_index))

        # Block-level sequence checks
        for blk in sorted(page.blocks, key=lambda b: b.order):
            if blk.type == BlockType.HEADING and blk.clause_number:
                cn = blk.clause_number.strip()
                if cn.isdigit():
                    top_clauses.append((int(cn), page.page_index, blk.id))
                elif re.fullmatch(r"\d+\.\d+", cn):
                    parent, child = cn.split(".")
                    sub_clauses.setdefault(parent, []).append((int(child), page.page_index, blk.id))
            elif blk.type == BlockType.FIGURE and blk.figure and blk.figure.caption:
                m_f = FIG_NUM_RE.match(blk.figure.caption.strip())
                if m_f:
                    fig_nums.append((int(m_f.group(1)), page.page_index, blk.id))
            elif blk.type == BlockType.TABLE and blk.table and blk.table.caption:
                m_t = TBL_NUM_RE.match(blk.table.caption.strip())
                if m_t:
                    tbl_nums.append((int(m_t.group(1)), page.page_index, blk.id))

    global_issues.extend(_check_sequence_gaps(top_clauses, "一级条款"))
    for parent, items in sorted(sub_clauses.items(), key=lambda kv: int(kv[0])):
        global_issues.extend(_check_sequence_gaps(items, f"条款 {parent}.x"))
    global_issues.extend(_check_sequence_gaps(fig_nums, "插图"))
    global_issues.extend(_check_sequence_gaps(tbl_nums, "表格"))

    for seq_label, seq_list in (("正文阿拉伯页码", arabic_pages), ("前置罗马页码", roman_pages)):
        for i in range(1, len(seq_list)):
            prev_n, _ = seq_list[i - 1]
            cur_n, cur_p = seq_list[i]
            if cur_n != prev_n + 1:
                global_issues.append(
                    {
                        "code": "page_num_discontinuity",
                        "severity": "warning",
                        "page_index": cur_p,
                        "block_id": None,
                        "message": f"{seq_label}不连续：由 {prev_n} 变为 {cur_n}（P{cur_p + 1}）",
                    }
                )

    valid_scores = [r["alignment_score"] for r in page_reports if r["alignment_score"] is not None]
    avg_align = round(sum(valid_scores) / len(valid_scores), 3) if valid_scores else None
    overflow_cnt = sum(1 for r in page_reports if r["has_overflow"])
    fallback_cnt = sum(r["fallback_formula_count"] for r in page_reports)
    anomaly_pages_cnt = sum(1 for r in page_reports if r["anomaly_count"] > 0)

    # Overall health score [0..100]
    penalty = overflow_cnt * 4 + fallback_cnt * 5 + len(global_issues) * 3 + anomaly_pages_cnt * 1.5
    if avg_align is not None and avg_align < 0.75:
        penalty += (0.75 - avg_align) * 40.0
    health_score = max(0, min(100, int(round(100.0 - penalty))))

    # Sort worst pages first for rapid triage
    sorted_report_pages = sorted(
        page_reports,
        key=lambda r: (
            -len(r["issues"]),
            r["alignment_score"] if r["alignment_score"] is not None else 1.0,
            r["page_index"],
        ),
    )

    report = {
        "project_id": project_id,
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "total_pages": len(sorted_pages),
        "health_score": health_score,
        "avg_alignment_score": avg_align,
        "overflow_pages": overflow_cnt,
        "fallback_formulas": fallback_cnt,
        "anomaly_pages": anomaly_pages_cnt,
        "global_issues": global_issues,
        "pages": sorted_report_pages,
    }

    report_path = pdir / "qa_report.json"
    report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    return report
