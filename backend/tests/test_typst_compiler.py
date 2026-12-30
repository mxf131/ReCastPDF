"""Unit & integration tests for Phase 3 Typst GB/T 1.1 vector renderer, overflow lock, and bookmarks."""

from pathlib import Path
import cv2
import numpy as np
import pymupdf as fitz

from app.models.ir import (
    BBox,
    BlockIR,
    BlockType,
    PageIR,
    PageLayoutMode,
    StandardMeta,
    TableCell,
    TableData,
)
from app.pipeline.figures import extract_figure_assets
from app.pipeline.gbt_structurer import convert_ce_to_mitex_latex
from app.renderer.compiler import compile_single_page_with_convergence, export_full_vector_pdf


def _sample_meta() -> StandardMeta:
    return StandardMeta(
        standard_kind="GB/T",
        banner_title="中华人民共和国国家标准",
        standard_code="GB/T 1.1—2020",
        replaces_code="代替 GB/T 1.1—2009",
        ics_code="ICS 01.120",
        ccs_code="CCS A 00",
        title_cn="标准化工作导则 第1部分：标准化文件的结构和起草规则",
        title_en="Directives for standardization — Part 1: Rules for the structure and drafting of standardizing documents",
        issue_date="2020-03-31",
        implement_date="2020-10-01",
        issuing_body="国家市场监督管理总局\n国家标准化管理委员会",
    )


def test_full_domain_vector_pdf_export_1_to_1_page_lock_and_bookmarks(tmp_path: Path):
    proj_dir = tmp_path / "proj"
    fig_dir = proj_dir / "figures"
    proj_dir.mkdir(parents=True)

    # Create a real synthetic engineering diagram and vectorize to SVG + clean PNG
    canvas = np.full((600, 800, 3), 255, dtype=np.uint8)
    cv2.rectangle(canvas, (100, 120), (700, 460), (10, 10, 10), 3)
    cv2.circle(canvas, (400, 290), 85, (10, 10, 10), 2)
    fig_data = extract_figure_assets(
        canvas,
        canvas,
        BBox(x0=0.05, y0=0.05, x1=0.95, y1=0.95),
        fig_dir,
        proj_dir,
        "p0002_fig01",
        caption="图 1 工程试样矢量示意图",
        auto_vectorize=True,
    )

    meta = _sample_meta()

    # Page 0: Cover
    p0 = PageIR(
        page_index=0,
        source_pdf_page=0,
        section_kind="cover",
        show_header_footer=False,
        layout_mode=PageLayoutMode.COVER,
    )

    # Page 1: Front matter TOC (Roman page I)
    p1 = PageIR(
        page_index=1,
        source_pdf_page=1,
        section_kind="front_matter",
        display_page_num="I",
        blocks=[
            BlockIR(id="p1_h", type=BlockType.HEADING, bbox=BBox(x0=0.3, y0=0.1, x1=0.7, y1=0.15), order=0, text="目  次", heading_level=1),
            BlockIR(id="p1_t1", type=BlockType.TOC_ENTRY, bbox=BBox(x0=0.1, y0=0.2, x1=0.9, y1=0.24), order=1, text="1 范围", toc_page_ref="1"),
            BlockIR(id="p1_t2", type=BlockType.TOC_ENTRY, bbox=BBox(x0=0.1, y0=0.25, x1=0.9, y1=0.29), order=2, text="1.1 化学与机械要求", toc_page_ref="1"),
        ],
    )

    # Page 2: Body with headings, math formula, chemical equation, merged table, SVG figure, code block, footnote
    chem_latex = convert_ce_to_mitex_latex(r"\ce{2H2O2 ->[MnO2] 2H2O + O2 ^}")
    p2 = PageIR(
        page_index=2,
        source_pdf_page=2,
        section_kind="body",
        display_page_num="1",
        blocks=[
            BlockIR(id="p2_h1", type=BlockType.HEADING, bbox=BBox(x0=0.1, y0=0.1, x1=0.5, y1=0.14), order=0, text="1 范围", heading_level=1, clause_number="1"),
            BlockIR(id="p2_h2", type=BlockType.HEADING, bbox=BBox(x0=0.1, y0=0.15, x1=0.6, y1=0.19), order=1, text="1.1 化学与机械要求", heading_level=2, clause_number="1.1"),
            BlockIR(id="p2_p1", type=BlockType.PARAGRAPH, bbox=BBox(x0=0.1, y0=0.2, x1=0.9, y1=0.26), order=2, text="本文件适用于工业制造、化学检测及通信协议标准的矢量重排测试，公差满足 $\\pm 0.05$ mm。"),
            BlockIR(id="p2_f1", type=BlockType.FORMULA, bbox=BBox(x0=0.2, y0=0.27, x1=0.8, y1=0.33), order=3, text=r"\sigma = \frac{F}{A_0} \pm 0.05", formula_kind="math", formula_number="(1)"),
            BlockIR(id="p2_f2", type=BlockType.FORMULA, bbox=BBox(x0=0.2, y0=0.34, x1=0.8, y1=0.40), order=4, text=chem_latex, formula_kind="chemical", formula_number="(2)"),
            BlockIR(
                id="p2_tb",
                type=BlockType.TABLE,
                bbox=BBox(x0=0.1, y0=0.42, x1=0.9, y1=0.58),
                order=5,
                table=TableData(
                    caption="表 1 关键力学性能指标",
                    rows=[
                        [TableCell(text="项目", rowspan=2, is_header=True, align="center"), TableCell(text="指标限值", colspan=2, is_header=True, align="center")],
                        [TableCell(text="A级", is_header=True, align="center"), TableCell(text="B级", is_header=True, align="center")],
                        [TableCell(text="抗拉强度 / MPa"), TableCell(text="≥ 450", align="center"), TableCell(text="≥ 380", align="center")],
                    ],
                    notes=["注：室温条件下测试。"],
                ),
            ),
            BlockIR(id="p2_fig", type=BlockType.FIGURE, bbox=BBox(x0=0.2, y0=0.60, x1=0.8, y1=0.74), order=6, figure=fig_data),
            BlockIR(id="p2_code", type=BlockType.CODE, bbox=BBox(x0=0.1, y0=0.76, x1=0.9, y1=0.84), order=7, text="FrameHeader ::= SEQUENCE {\n  version INTEGER (1..255)\n}"),
            BlockIR(id="p2_fn", type=BlockType.FOOTNOTE, bbox=BBox(x0=0.1, y0=0.88, x1=0.7, y1=0.92), order=8, text="1) 依据 GB/T 228.1 执行测定。"),
        ],
    )

    out_pdf = proj_dir / "output" / "gbt_test_vector.pdf"
    export_res = export_full_vector_pdf([p0, p1, p2], meta, proj_dir, out_pdf)

    assert export_res.page_lock_verified is True
    assert export_res.expected_pages == 3
    assert export_res.actual_pages == 3
    assert export_res.bookmark_count >= 3  # 目次, 1 范围, 1.1 化学与机械要求

    with fitz.open(str(out_pdf)) as doc:
        assert len(doc) == 3
        # Verify real selectable vector text exists on cover and body pages
        assert "GB/T 1.1—2020" in doc[0].get_text()
        assert "抗拉强度" in doc[2].get_text()
        assert "FrameHeader" in doc[2].get_text()


def test_overflow_convergence_locks_dense_page_to_single_page(tmp_path: Path):
    proj_dir = tmp_path / "proj_overflow"
    proj_dir.mkdir(parents=True)
    meta = _sample_meta()

    # Deliberately pack 48 substantial paragraphs into 1 logical page to trigger overflow convergence
    blocks = [
        BlockIR(
            id=f"dense_{i}",
            type=BlockType.PARAGRAPH,
            bbox=BBox(x0=0.08, y0=min(0.95, i * 0.018), x1=0.92, y1=min(0.99, (i + 1) * 0.018)),
            order=i,
            text=f"{i + 1}. 本条款规定了复杂高密度老旧扫描国标单页防溢出收敛的测试条文内容，确保在严格 1:1 页码锁定下不发生跨页串号现象。",
        )
        for i in range(42)
    ]
    dense_page = PageIR(page_index=3, source_pdf_page=3, display_page_num="2", blocks=blocks)
    res = compile_single_page_with_convergence(dense_page, meta, proj_dir)

    assert res.page_count == 1
    assert res.convergence_level >= 1


def test_malformed_ocr_formula_graceful_fallback(tmp_path: Path):
    proj_dir = tmp_path / "proj_fb"
    proj_dir.mkdir(parents=True)
    meta = _sample_meta()

    bad_formula_page = PageIR(
        page_index=4,
        source_pdf_page=4,
        display_page_num="3",
        blocks=[
            BlockIR(id="ok_f", type=BlockType.FORMULA, bbox=BBox(x0=0.2, y0=0.2, x1=0.8, y1=0.28), order=0, text=r"a^2 + b^2 = c^2"),
            BlockIR(id="bad_f", type=BlockType.FORMULA, bbox=BBox(x0=0.2, y0=0.35, x1=0.8, y1=0.45), order=1, text=r"\invalidmacro{{{unclosed"),
        ],
    )
    res = compile_single_page_with_convergence(bad_formula_page, meta, proj_dir)
    assert res.page_count == 1
    assert "bad_f" in res.fallback_formula_ids
    assert "ok_f" not in res.fallback_formula_ids
