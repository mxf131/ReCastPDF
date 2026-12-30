"""Automatic quality & anomaly detector for flagging pages/blocks that benefit from review or cloud VLM refinement."""

from __future__ import annotations

import re
from app.models.ir import AnomalyFlag, BlockType, PageIR, PageLayoutMode, StandardMeta


GARBLED_RE = re.compile(r"[\uFFFD□▯]{2,}|[^\x00-\x7F\u4E00-\u9FFF\u3000-\u303F\uFF00-\uFFEF\u0370-\u03FF\u2000-\u22FF]{4,}")


def detect_page_anomalies(page: PageIR, meta: StandardMeta) -> list[AnomalyFlag]:
    """Analyze a PageIR and return structured AnomalyFlags for workbench yellow-highlighting."""
    flags: list[AnomalyFlag] = []

    if page.layout_mode == PageLayoutMode.COVER:
        missing = []
        if not meta.standard_code.strip():
            missing.append("标准编号")
        if not meta.title_cn.strip():
            missing.append("中文标准名称")
        if missing:
            flags.append(
                AnomalyFlag(
                    code="cover_incomplete",
                    severity="warning",
                    message=f"封面关键元数据缺失（{'、'.join(missing)}），建议校对或一键云端精修",
                )
            )

    formula_count = 0
    for blk in page.blocks:
        if blk.type == BlockType.HEADER_FOOTER:
            continue

        if blk.confidence < 0.78:
            flags.append(
                AnomalyFlag(
                    code="low_confidence",
                    severity="warning",
                    message=f"文字块置信度偏低 ({blk.confidence:.2f})，建议核对原文或云端重识别",
                    block_id=blk.id,
                )
            )

        if blk.text and GARBLED_RE.search(blk.text):
            flags.append(
                AnomalyFlag(
                    code="garbled_text",
                    severity="warning",
                    message="检测到疑似识别乱码或异常符号，建议局部精修",
                    block_id=blk.id,
                )
            )

        if blk.type == BlockType.TABLE and blk.table:
            rows = blk.table.rows
            has_merge = any(c.rowspan > 1 or c.colspan > 1 for r in rows for c in r)
            if not rows and blk.table.html:
                flags.append(
                    AnomalyFlag(
                        code="complex_table",
                        severity="warning",
                        message="表格 HTML 结构解析为空，建议核对或云端重识别表格",
                        block_id=blk.id,
                    )
                )
            elif has_merge:
                flags.append(
                    AnomalyFlag(
                        code="complex_table",
                        severity="info",
                        message="包含跨行/跨列合并单元格复杂表格，建议重点核对数值",
                        block_id=blk.id,
                    )
                )

        if blk.type == BlockType.FORMULA:
            formula_count += 1
            if blk.formula_kind == "chemical" or len(blk.text) > 75:
                flags.append(
                    AnomalyFlag(
                        code="dense_formula",
                        severity="info",
                        message="包含化学方程式或复杂数学公式，建议对照原图复核上下标与符号",
                        block_id=blk.id,
                    )
                )

    if formula_count >= 4:
        flags.append(
            AnomalyFlag(
                code="dense_formula",
                severity="info",
                message=f"本页包含 {formula_count} 个独立公式块，建议快速对照复核",
            )
        )

    if not any(b.type != BlockType.HEADER_FOOTER for b in page.blocks) and page.layout_mode != PageLayoutMode.COVER:
        flags.append(
            AnomalyFlag(
                code="empty_page",
                severity="warning",
                message="本页未提取到正文块（可能是空白页或整页扫描质量过低）",
            )
        )

    return flags
