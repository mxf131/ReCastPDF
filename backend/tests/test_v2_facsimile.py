"""Comprehensive V2 tests: font manager, trained PyTorch font classifier, line/table/graphic geometry,
Typst elastic line-locked facsimile, mixed portrait+landscape export, preview.png, and style brush API.
"""

import io
import json
import time
from pathlib import Path
import cv2
import numpy as np
import pymupdf as fitz
from fastapi.testclient import TestClient
from PIL import Image, ImageDraw, ImageFont
from sqlalchemy.orm import sessionmaker

from app.api import deps as api_deps
from app.api import fonts as fonts_api
from app.api import pages as pages_api
from app.api import projects as projects_api
from app.db.database import get_db, init_db, make_engine
from app.main import app
from app.models.ir import (
    BBox,
    BlockIR,
    BlockType,
    FontSlot,
    LineIR,
    PageIR,
    PageLayoutMode,
    StandardMeta,
    TableCell,
    TableData,
    TextStyle,
    VectorGraphicIR,
)
from app.pipeline.graphics_detector import detect_decorative_graphics
from app.pipeline.line_analyzer import analyze_page_lines, split_inline_spans
from app.pipeline.table_geometry import analyze_table_geometry
from app.renderer.compiler import (
    compile_single_page_with_convergence,
    compute_overlay_alignment_score,
    export_full_vector_pdf,
    render_pdf_bytes_to_png,
)
from app.services.font_manager import FontManager, FontSlotMapping
from app.services.project_store import ProjectStore
from app.services.worker import PipelineWorker
from app.vision.font_classifier import PrintedFontClassifier, font_classifier


def _render_text_crop(font_path: str, text: str, px: int = 36, color=(15, 15, 15), italic_shear: float = 0.0) -> np.ndarray:
    img = Image.new("RGB", (680, 90), (255, 255, 255))
    draw = ImageDraw.Draw(img)
    f = ImageFont.truetype(font_path, px)
    draw.text((20, 20), text, fill=color, font=f)
    arr = cv2.cvtColor(np.array(img), cv2.COLOR_RGB2BGR)
    if italic_shear > 0:
        m = np.array([[1.0, -italic_shear, italic_shear * 45.0], [0.0, 1.0, 0.0]], dtype=np.float32)
        arr = cv2.warpAffine(arr, m, (arr.shape[1], arr.shape[0]), borderValue=(255, 255, 255))
    return arr


def test_font_manager_discovery_upload_and_fallback(tmp_path: Path):
    fm = FontManager(custom_fonts_dir=tmp_path / "fonts")
    fams = fm.list_available_families()
    assert "SimSun" in fams and "SimHei" in fams and "Times New Roman" in fams

    # Upload a copy of an existing real TTF to simulate user importing a custom print font
    src_ttf = Path(r"C:\Windows\Fonts\simfang.ttf")
    saved = fm.save_uploaded_font("CustomFangSong_GB2312.ttf", src_ttf.read_bytes())
    assert saved["filename"] == "CustomFangSong_GB2312.ttf"
    assert len(fm.list_custom_font_files()) == 1

    chain_cn = fm.resolve_typst_font_chain(FontSlot.SONGTI, None, FontSlotMapping(songti="SimSun"), is_latin_span=False)
    chain_en = fm.resolve_typst_font_chain(FontSlot.SONGTI, None, FontSlotMapping(songti="SimSun"), is_latin_span=True)
    assert chain_cn[0] == "SimSun"
    assert chain_en[0] == "Times New Roman"

    assert fm.delete_custom_font("CustomFangSong_GB2312.ttf") is True


def test_trained_font_classifier_distinguishes_cjk_families_and_speed():
    status = font_classifier.get_status()
    assert status["trained"] is True, "Expected trained font_classifier.pt in E:\\work\\PDF2R\\.cache\\models"

    crops = [
        _render_text_crop(r"C:\Windows\Fonts\simsun.ttc", "本文件规定了标准化文件的结构要求"),
        _render_text_crop(r"C:\Windows\Fonts\simhei.ttf", "中华人民共和国国家标准技术要求"),
        _render_text_crop(r"C:\Windows\Fonts\simfang.ttf", "注：当采用其他等效测定方法时为准"),
        _render_text_crop(r"C:\Windows\Fonts\simkai.ttf", "附录规范性校准装置试样尺寸公差"),
        _render_text_crop(r"C:\Windows\Fonts\simsun.ttc", "斜体测试标准化文件起草规则", italic_shear=0.22),
    ]
    t0 = time.perf_counter()
    preds = font_classifier.predict_batch(crops)
    elapsed_ms = (time.perf_counter() - t0) * 1000.0

    assert preds[0].used_neural is True
    assert preds[0].font_slot == FontSlot.SONGTI
    assert preds[1].font_slot == FontSlot.HEITI
    assert preds[2].font_slot == FontSlot.FANGSONG
    assert preds[3].font_slot == FontSlot.KAITI
    assert preds[4].italic is True
    assert elapsed_ms < 500.0  # Well under budget even on first GPU warmup


def test_line_table_and_graphics_geometry_analyzers(tmp_path: Path):
    # Create a 200-DPI A4 page (1654 x 2339) with:
    # - Black bold Heiti heading (~14pt)
    # - Multi-line indented SimSun paragraph (~10.5pt)
    # - Red text warning line
    # - Asymmetric 3-column table (50% / 25% / 25%) with gray header shading + diagonal slash header
    # - Prominent non-table horizontal divider line
    W, H = 1654, 2339
    img = Image.new("RGB", (W, H), (255, 255, 255))
    draw = ImageDraw.Draw(img)

    f_hei = ImageFont.truetype(r"C:\Windows\Fonts\simhei.ttf", 38)
    f_sun = ImageFont.truetype(r"C:\Windows\Fonts\simsun.ttc", 28)

    # Heading
    draw.text((160, 220), "1 范围与规范性要求", fill=(15, 15, 15), font=f_hei)
    # 2-line indented paragraph
    draw.text((220, 310), "本文件规定了扫描版国家标准行级复刻的几何精度与字号要求，", fill=(15, 15, 15), font=f_sun)
    draw.text((160, 360), "确保中文宋体与西文数字混排在叠图对比时高度对齐。", fill=(15, 15, 15), font=f_sun)
    # Red warning line
    draw.text((160, 440), "警示：严禁篡改国标工程图尺寸与限值数字！", fill=(210, 20, 20), font=f_hei)
    # Non-table horizontal divider rule
    draw.line([(160, 520), (1490, 520)], fill=(20, 20, 20), width=3)

    # Asymmetric table (x0=160, x1=820, x2=1150, x3=1480 -> widths ~ 50%, 25%, 25%)
    tx = [160, 820, 1150, 1480]
    ty = [600, 690, 770, 850]
    # Gray header background shading (RGB 220, 220, 220)
    draw.rectangle([(tx[0], ty[0]), (tx[-1], ty[1])], fill=(220, 220, 220))
    # Diagonal slash in top-left cell
    draw.line([(tx[0], ty[0]), (tx[1], ty[1])], fill=(15, 15, 15), width=2)
    for y in ty:
        draw.line([(tx[0], y), (tx[-1], y)], fill=(15, 15, 15), width=4 if y in (ty[0], ty[-1]) else 2)
    for x in tx:
        draw.line([(x, ty[0]), (x, ty[-1])], fill=(15, 15, 15), width=2)
    draw.text((tx[0] + 30, ty[0] + 45), "项目", fill=(15, 15, 15), font=f_sun)
    draw.text((tx[1] - 110, ty[0] + 10), "等级", fill=(15, 15, 15), font=f_sun)
    draw.text((tx[1] + 40, ty[0] + 30), "A 级", fill=(15, 15, 15), font=f_sun)
    draw.text((tx[2] + 40, ty[0] + 30), "B 级", fill=(15, 15, 15), font=f_sun)
    draw.text((tx[0] + 30, ty[1] + 25), "抗拉强度 / MPa", fill=(15, 15, 15), font=f_sun)
    draw.text((tx[1] + 40, ty[1] + 25), ">= 450", fill=(15, 15, 15), font=f_sun)
    draw.text((tx[2] + 40, ty[1] + 25), ">= 380", fill=(15, 15, 15), font=f_sun)

    raw_bgr = cv2.cvtColor(np.array(img), cv2.COLOR_RGB2BGR)
    clean_bgr = raw_bgr.copy()

    tbl = TableData(
        caption="表 1  非对称列宽斜线表头测试",
        rows=[
            [TableCell(text="项目/等级", is_header=True), TableCell(text="A 级", is_header=True), TableCell(text="B 级", is_header=True)],
            [TableCell(text="抗拉强度 / MPa"), TableCell(text=">= 450"), TableCell(text=">= 380")],
            [TableCell(text="断后伸长率 / %"), TableCell(text=">= 18.0"), TableCell(text=">= 15.0")],
        ],
    )
    page = PageIR(
        page_index=0,
        source_pdf_page=0,
        width_px=W,
        height_px=H,
        page_width_mm=210.0,
        page_height_mm=297.0,
        layout_mode=PageLayoutMode.FACSIMILE,
        blocks=[
            BlockIR(id="b_h", type=BlockType.HEADING, bbox=BBox(x0=150 / W, y0=205 / H, x1=900 / W, y1=275 / H), order=0, text="1 范围与规范性要求", heading_level=1),
            BlockIR(id="b_p", type=BlockType.PARAGRAPH, bbox=BBox(x0=150 / W, y0=295 / H, x1=1500 / W, y1=405 / H), order=1, text="本文件规定了扫描版国家标准行级复刻的几何精度与字号要求，确保中文宋体与西文数字混排在叠图对比时高度对齐。"),
            BlockIR(id="b_r", type=BlockType.PARAGRAPH, bbox=BBox(x0=150 / W, y0=425 / H, x1=1200 / W, y1=495 / H), order=2, text="警示：严禁篡改国标工程图尺寸与限值数字！"),
            BlockIR(id="b_t", type=BlockType.TABLE, bbox=BBox(x0=155 / W, y0=595 / H, x1=1485 / W, y1=855 / H), order=3, table=tbl),
        ],
    )

    analyze_page_lines(page, clean_bgr=clean_bgr, raw_bgr=raw_bgr)
    # Heading detected as Heiti & ~14pt
    assert len(page.blocks[0].lines) == 1
    assert page.blocks[0].style.font_slot == FontSlot.HEITI
    assert 11.5 <= page.blocks[0].style.font_size_pt <= 16.5

    # Paragraph split into 2 exact visual lines with line 0 indented right of line 1
    assert len(page.blocks[1].lines) == 2
    assert page.blocks[1].lines[0].bbox.x0 > page.blocks[1].lines[1].bbox.x0 + 0.02
    assert page.blocks[1].style.font_slot == FontSlot.SONGTI

    # Red line detected non-black red color
    assert page.blocks[2].lines[0].style.color_hex != "#000000"
    assert page.blocks[2].lines[0].style.color_hex.startswith("#")

    # Table wireframe geometry: asymmetric col_widths ~ [0.50, 0.25, 0.25], gray header shading, diagonal slash
    pdir = tmp_path / "proj"
    (pdir / "figures").mkdir(parents=True)
    analyze_table_geometry(
        tbl, raw_bgr, clean_bgr, page.blocks[3].bbox, 297.0, pdir / "figures", pdir, "b_t", auto_vectorize=True
    )
    assert len(tbl.col_widths) == 3
    assert tbl.col_widths[0] > 0.44 and tbl.col_widths[1] < 0.30
    assert tbl.rows[0][0].bg_color_hex is not None
    assert tbl.rows[0][0].diagonal_slash is True
    assert tbl.rows[0][0].diagonal_bottom_text == "项目" and tbl.rows[0][0].diagonal_top_text == "等级"
    assert tbl.rows[0][0].border_top == "thick"
    assert tbl.fallback_figure is not None

    # Decorative horizontal rule detected
    graphics = detect_decorative_graphics(page, clean_bgr=clean_bgr, raw_bgr=raw_bgr)
    assert any(g.kind == "hline" for g in graphics)


def test_v2_facsimile_elastic_line_and_mixed_portrait_landscape_export(tmp_path: Path):
    proj_dir = tmp_path / "proj_v2"
    proj_dir.mkdir(parents=True)
    meta = StandardMeta(standard_code="GB/T 8888—2026", title_cn="V2 行级高保真测试标准")

    # Page 0: Portrait A4 Facsimile with elastic over-stuffed line + bookmarks + decorative rule + shaded diagonal table
    p0 = PageIR(
        page_index=0,
        source_pdf_page=0,
        page_width_mm=210.0,
        page_height_mm=297.0,
        orientation="portrait",
        display_page_num="1",
        layout_mode=PageLayoutMode.FACSIMILE,
        graphics=[
            VectorGraphicIR(id="g1", kind="hline", bbox=BBox(x0=0.10, y0=0.28, x1=0.90, y1=0.285), stroke_pt=0.8)
        ],
        blocks=[
            BlockIR(
                id="h1",
                type=BlockType.HEADING,
                bbox=BBox(x0=0.10, y0=0.10, x1=0.60, y1=0.14),
                order=0,
                text="1 总则",
                heading_level=1,
                lines=[
                    LineIR(
                        id="h1_l0",
                        bbox=BBox(x0=0.10, y0=0.10, x1=0.45, y1=0.14),
                        text="1 总则",
                        spans=split_inline_spans("1 总则"),
                        style=TextStyle(font_slot=FontSlot.HEITI, font_size_pt=14.0, bold=True),
                    )
                ],
            ),
            BlockIR(
                id="p_elastic",
                type=BlockType.PARAGRAPH,
                bbox=BBox(x0=0.10, y0=0.16, x1=0.65, y1=0.20),
                order=1,
                text="这是一行人工编辑后略微变长的弹性锁定测试文字包含英文 GB/T 8888 与数值 12.5 MPa 绝不串行",
                lines=[
                    LineIR(
                        id="p_el_0",
                        bbox=BBox(x0=0.10, y0=0.16, x1=0.65, y1=0.195),
                        text="这是一行人工编辑后略微变长的弹性锁定测试文字包含英文 GB/T 8888 与数值 12.5 MPa 绝不串行",
                        spans=split_inline_spans("这是一行人工编辑后略微变长的弹性锁定测试文字包含英文 **GB/T 8888** 与数值 12.5 MPa 绝不串行"),
                        style=TextStyle(font_slot=FontSlot.SONGTI, font_size_pt=10.5, align="justify"),
                    )
                ],
            ),
            BlockIR(
                id="t1",
                type=BlockType.TABLE,
                bbox=BBox(x0=0.10, y0=0.34, x1=0.90, y1=0.52),
                order=2,
                table=TableData(
                    caption="表 1 斜线与灰底复刻表",
                    col_widths=[0.50, 0.25, 0.25],
                    row_heights_mm=[10.0, 8.0],
                    rows=[
                        [
                            TableCell(
                                text="项目/等级",
                                is_header=True,
                                bg_color_hex="#e0e0e0",
                                diagonal_slash=True,
                                diagonal_bottom_text="项目",
                                diagonal_top_text="等级",
                                border_top="thick",
                            ),
                            TableCell(text="A 级", is_header=True, align="center", bg_color_hex="#e0e0e0", border_top="thick"),
                            TableCell(text="B 级", is_header=True, align="center", bg_color_hex="#e0e0e0", border_top="thick"),
                        ],
                        [
                            TableCell(text="强度", border_bottom="thick"),
                            TableCell(text="≥ 450", align="center", border_bottom="thick"),
                            TableCell(text="≥ 380", align="center", border_bottom="thick"),
                        ],
                    ],
                ),
            ),
        ],
    )

    # Page 1: Landscape wide-table page (297 x 210 mm) coexisting in the SAME exported PDF
    p1 = PageIR(
        page_index=1,
        source_pdf_page=1,
        page_width_mm=297.0,
        page_height_mm=210.0,
        orientation="landscape",
        display_page_num="2",
        layout_mode=PageLayoutMode.FACSIMILE,
        blocks=[
            BlockIR(
                id="h2",
                type=BlockType.HEADING,
                bbox=BBox(x0=0.08, y0=0.12, x1=0.50, y1=0.17),
                order=0,
                text="附录 A 横版宽表页",
                heading_level=1,
                lines=[
                    LineIR(
                        id="h2_l0",
                        bbox=BBox(x0=0.08, y0=0.12, x1=0.50, y1=0.17),
                        text="附录 A 横版宽表页",
                        spans=split_inline_spans("附录 A 横版宽表页"),
                        style=TextStyle(font_slot=FontSlot.HEITI, font_size_pt=13.0, bold=True),
                    )
                ],
            )
        ],
    )

    # Single-page compile & preview.png check
    c0 = compile_single_page_with_convergence(p0, meta, proj_dir)
    assert c0.page_count == 1
    png_bytes = render_pdf_bytes_to_png(c0.pdf_bytes, target_width=800)
    assert png_bytes.startswith(b"\x89PNG")

    # Full export mixing portrait A4 + landscape wide page with bookmarks
    out_pdf = proj_dir / "output" / "v2_mixed.pdf"
    exp = export_full_vector_pdf([p0, p1], meta, proj_dir, out_pdf)
    assert exp.page_lock_verified is True
    assert exp.actual_pages == 2
    assert exp.bookmark_count >= 2

    with fitz.open(str(out_pdf)) as doc:
        r0, r1 = doc[0].rect, doc[1].rect
        assert r0.height > r0.width  # Portrait A4
        assert r1.width > r1.height  # Landscape preserved!


def test_v2_fonts_preview_png_and_style_brush_api(tmp_path: Path, monkeypatch):
    store = ProjectStore(root=tmp_path / "projects")
    fm = FontManager(custom_fonts_dir=tmp_path / "fonts")
    eng = make_engine(tmp_path / "v2_api.db")
    init_db(eng)
    TestSession = sessionmaker(bind=eng, autoflush=False, autocommit=False, expire_on_commit=False)
    test_worker = PipelineWorker(session_factory=TestSession, store=store, batch_pages=2)

    def _override_db():
        db = TestSession()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = _override_db
    monkeypatch.setattr(projects_api, "project_store", store)
    monkeypatch.setattr(pages_api, "project_store", store)
    monkeypatch.setattr(fonts_api, "project_store", store)
    monkeypatch.setattr(fonts_api, "font_manager", fm)
    monkeypatch.setattr(pages_api, "font_manager", fm)
    monkeypatch.setattr(projects_api, "font_manager", fm)
    monkeypatch.setattr(projects_api, "worker", test_worker)
    monkeypatch.setattr(api_deps, "worker", test_worker)

    try:
        with TestClient(app) as client:
            r_f = client.get("/api/fonts")
            assert r_f.status_code == 200
            assert "SimSun" in r_f.json()["available_families"]

            r_slots = client.put("/api/fonts/slots", json=FontSlotMapping(songti="STSong").model_dump())
            assert r_slots.status_code == 200
            assert r_slots.json()["slot_mapping"]["songti"] == "STSong"

            # Upload 2-page PDF and process with mock adapter
            doc = fitz.open()
            for i in range(2):
                pg = doc.new_page(width=595, height=842)
                pg.insert_text((72, 100), f"Page {i + 1}", fontsize=14)
            pdf_bytes = doc.tobytes()
            doc.close()

            r_up = client.post(
                "/api/projects/batch",
                files=[("files", ("v2_demo.pdf", io.BytesIO(pdf_bytes), "application/pdf"))],
                data={"preprocess_options_json": json.dumps({"dpi": 100}), "parser_name": "mock", "auto_start": "false"},
            )
            pid = r_up.json()["projects"][0]["id"]
            test_worker.process_project_sync(pid)

            # Preview PNG endpoint
            r_png = client.get(f"/api/projects/{pid}/pages/1/preview.png?refresh=true")
            assert r_png.status_code == 200
            assert r_png.content.startswith(b"\x89PNG")

            # Style brush endpoint across document
            r_brush = client.post(
                f"/api/projects/{pid}/apply-style-brush",
                json={
                    "scope": "document",
                    "target_block_type": "heading",
                    "heading_level": 1,
                    "style": TextStyle(font_slot=FontSlot.HEITI, font_size_pt=15.0, bold=True).model_dump(),
                },
            )
            assert r_brush.status_code == 200
            assert r_brush.json()["updated_blocks"] >= 1
    finally:
        app.dependency_overrides.clear()
        test_worker.shutdown()
        eng.dispose()
