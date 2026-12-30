"""Regression tests covering real-world scanned standard bugs discovered on YY/T 1856-2023."""

from __future__ import annotations

from pathlib import Path
import cv2
import numpy as np

from app.models.ir import BBox, BlockIR, BlockType, FontSlot, LineIR, PageIR, PageLayoutMode, StandardMeta, TextStyle
from app.parsers.base import RawBlock, RawParsedPage
from app.pipeline.gbt_structurer import classify_heading, parse_html_table, structure_parsed_page
from app.pipeline.line_analyzer import (
    allocate_text_to_visual_lines,
    detect_line_text_color,
    segment_visual_lines,
    split_inline_spans,
)
from app.pipeline.math_cleaner import clean_inline_pseudo_math
from app.pipeline.preprocess import remove_gray_watermark, remove_red_stamp
from app.pipeline.style_harmonizer import harmonize_document_styles
from app.renderer.typst_generator import _is_logical_odd_page


def test_pseudo_math_unit_cleanup_and_atomic_inline_math():
    assert clean_inline_pseudo_math(r"压力为 $50 \,\text{kPa}$") == "压力为 50 kPa"
    assert clean_inline_pseudo_math(r"温度 $44^{\circ}\mathrm{C}$ 下保持 $200\,\text{mL}$") == "温度 44 ℃ 下保持 200 mL"
    assert clean_inline_pseudo_math("温度/°C") == "温度/℃"
    assert clean_inline_pseudo_math(r"见脚注$^{1)}$") == "见脚注^1)^"

    # Real math expressions stay atomic with is_math=True and are NOT split by LATIN_RUN_RE
    cleaned = clean_inline_pseudo_math(r"系数为 $\frac{A_1}{B_2}$ 即可")
    assert "$" in cleaned
    spans = split_inline_spans(cleaned)
    math_spans = [s for s in spans if s.is_math]
    assert len(math_spans) == 1
    assert r"\frac{A_1}{B_2}" in math_spans[0].text

    # Table cells also normalize °C -> ℃ and strip pseudo-LaTeX
    tdata = parse_html_table("<table><tr><th>温度/°C</th><th>压力/$50\\,\\text{kPa}$</th></tr></table>")
    assert tdata.rows[0][0].text == "温度/℃"
    assert tdata.rows[0][1].text == "压力/50 kPa"


def test_red_seal_immune_cleaning_segmentation_and_color():
    # White page with 3 crisp black text bands crossed by a giant orange-red publisher seal (#f8553e -> BGR 62,85,248)
    img = np.full((300, 600, 3), 255, dtype=np.uint8)
    for y in (60, 130, 200):
        cv2.rectangle(img, (40, y), (520, y + 18), (20, 20, 20), -1)
    # Draw thick orange-red double-ring stamp over all 3 lines
    cv2.circle(img, (300, 140), 110, (62, 85, 248), 10)
    cv2.circle(img, (300, 140), 80, (65, 92, 245), 6)

    cleaned = remove_red_stamp(img)
    lines = segment_visual_lines(cleaned)
    assert len(lines) == 3, f"Expected 3 separate lines after red seal removal, got {len(lines)}"
    # Color detection on both raw stamped line and cleaned line must return black (#000000), never stamp red
    assert detect_line_text_color(img[50:85, 40:520]) == "#000000"
    assert detect_line_text_color(cleaned[50:85, 40:520]) == "#000000"


def test_clean_white_page_thick_black_logo_not_hollowed():
    # Clean white page with a thick solid black 'YY' emblem (e.g., cover top-right logo)
    img = np.full((400, 400, 3), 255, dtype=np.uint8)
    cv2.rectangle(img, (120, 120), (260, 260), (0, 0, 0), -1)

    cleaned = remove_gray_watermark(img)
    center_mean = float(cleaned[160:220, 160:220].mean())
    assert center_mean < 10.0, f"Thick black logo interior was chewed out! mean={center_mean}"


def test_unheaded_clauses_blank_page_and_back_cover(tmp_path: Path):
    # Genuine heading vs unheaded numbered procedural sentence
    assert classify_heading("B.1 目的", is_raw_title=True) == (True, 2, "B.1")
    assert classify_heading("B.4.1 将流体加温器设置到最高点并达到稳态温度。", is_raw_title=False) == (False, None, None)
    assert classify_heading("B.2.1 血液。", is_raw_title=False) == (False, None, None)

    # Blank reverse page must NOT fabricate running header or page number
    blank_img = tmp_path / "blank.png"
    cv2.imwrite(str(blank_img), np.full((400, 300, 3), 255, dtype=np.uint8))
    blank_page, _ = structure_parsed_page(
        raw_page=RawParsedPage(page_index=16, width=300, height=400, blocks=[]),
        source_pdf_page=16,
        split_side="full",
        raw_image_path=blank_img,
        clean_image_path=blank_img,
        project_dir=tmp_path,
        doc_meta=StandardMeta(standard_code="YY/T 1856—2023"),
        auto_vectorize_line_art=False,
    )
    assert blank_page.show_header_footer is False

    # Back cover colophon must keep text visible, convert QR refusal to FigureBlock, and hide running header/footer
    bc_img = np.full((600, 420, 3), 255, dtype=np.uint8)
    cv2.rectangle(bc_img, (170, 500), (210, 540), (0, 0, 0), -1)  # mock QR code
    bc_path = tmp_path / "back_cover.png"
    cv2.imwrite(str(bc_path), bc_img)
    bc_raw = RawParsedPage(
        page_index=17,
        width=420,
        height=600,
        blocks=[
            RawBlock(kind="footer", bbox=BBox(x0=0.55, y0=0.78, x1=0.88, y1=0.82), text="开本 $880 \\times 1230$ 1/16 印张 1.25"),
            RawBlock(kind="footer", bbox=BBox(x0=0.58, y0=0.83, x1=0.87, y1=0.85), text="书号:155066·2-36761 定价 31.00 元"),
            RawBlock(kind="footer", bbox=BBox(x0=0.57, y0=0.87, x1=0.86, y1=0.92), text="如有印装差错 版权专有 侵权必究"),
            RawBlock(kind="footer", bbox=BBox(x0=0.41, y0=0.84, x1=0.50, y1=0.90), text="The image provided is a QR code and does not contain any text"),
        ],
    )
    bc_page, _ = structure_parsed_page(
        raw_page=bc_raw,
        source_pdf_page=17,
        split_side="full",
        raw_image_path=bc_path,
        clean_image_path=bc_path,
        project_dir=tmp_path,
        doc_meta=StandardMeta(standard_code="YY/T 1856—2023"),
        auto_vectorize_line_art=False,
    )
    assert bc_page.show_header_footer is False
    assert any(b.type == BlockType.FIGURE for b in bc_page.blocks)
    assert not any("QR code" in (b.text or "") for b in bc_page.blocks)
    assert any("880 × 1230" in (b.text or "") for b in bc_page.blocks)


def test_odd_even_parity_kinsoku_and_style_harmonizer():
    assert _is_logical_odd_page(PageIR(page_index=1, source_pdf_page=1, display_page_num="Ⅰ")) is True
    assert _is_logical_odd_page(PageIR(page_index=2, source_pdf_page=2, display_page_num="Ⅱ")) is False
    assert _is_logical_odd_page(PageIR(page_index=3, source_pdf_page=3, display_page_num="1")) is True
    assert _is_logical_odd_page(PageIR(page_index=4, source_pdf_page=4, display_page_num="2")) is False

    # CJK kinsoku: line 2 must never start with a comma/period
    wrapped = allocate_text_to_visual_lines("从冰块中取出后，每个冰冻的血袋宜轻轻摇晃均匀。", [200, 300])
    assert len(wrapped) == 2
    assert not wrapped[1].startswith(("，", "。", "、", "；"))

    # Style harmonizer removes random YaHei/KaiTi flickering across long Songti body paragraphs
    p = PageIR(
        page_index=3,
        source_pdf_page=3,
        layout_mode=PageLayoutMode.FACSIMILE,
        blocks=[
            BlockIR(
                id="b1",
                type=BlockType.PARAGRAPH,
                bbox=BBox(x0=0.1, y0=0.2, x1=0.9, y1=0.3),
                text="本文件规定了血液、静脉药液和灌洗液加温器的安全通用要求和试验方法。",
                style=TextStyle(font_slot=FontSlot.SONGTI, font_size_pt=10.5),
                lines=[LineIR(id="b1_l0", bbox=BBox(x0=0.1, y0=0.2, x1=0.9, y1=0.23), text="本文件规定了...", style=TextStyle(font_slot=FontSlot.SONGTI, font_size_pt=10.5))],
            ),
            BlockIR(
                id="b1b",
                type=BlockType.PARAGRAPH,
                bbox=BBox(x0=0.1, y0=0.25, x1=0.9, y1=0.33),
                text="本文件适用于医院手术室、重症监护室等临床环境中使用的液体加温设备及其配套管路组件。",
                style=TextStyle(font_slot=FontSlot.SONGTI, font_size_pt=10.5),
                lines=[LineIR(id="b1b_l0", bbox=BBox(x0=0.1, y0=0.25, x1=0.9, y1=0.28), text="本文件适用于...", style=TextStyle(font_slot=FontSlot.SONGTI, font_size_pt=10.5))],
            ),
            BlockIR(
                id="b2",
                type=BlockType.PARAGRAPH,
                bbox=BBox(x0=0.1, y0=0.35, x1=0.9, y1=0.45),
                text="设备应符合通用安全标准的要求，并按照制造商说明书进行日常维护和定期校验。",
                style=TextStyle(font_slot=FontSlot.YAHEI, font_size_pt=12.0, bold=True),
                lines=[LineIR(id="b2_l0", bbox=BBox(x0=0.1, y0=0.35, x1=0.9, y1=0.38), text="设备应符合...", style=TextStyle(font_slot=FontSlot.YAHEI, font_size_pt=12.0, bold=True))],
            ),
        ],
    )
    harmonized = harmonize_document_styles([p])[0]
    assert harmonized.blocks[2].style.font_slot == FontSlot.SONGTI
    assert harmonized.blocks[2].style.font_size_pt == 10.5
    assert harmonized.blocks[2].style.bold is False
