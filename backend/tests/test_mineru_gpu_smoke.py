"""Real GPU smoke test: MinerU 4.5.7 + PyTorch CUDA 12.8 on RTX 5070 -> GB/T Structurer -> Typst Vector PDF."""

from pathlib import Path
import cv2
import numpy as np
import pymupdf as fitz
import pytest
import torch
from PIL import Image, ImageDraw, ImageFont

from app.models.ir import PreprocessOptions, StandardMeta
from app.parsers.mineru_adapter import MinerUAdapter
from app.pipeline.anomaly import detect_page_anomalies
from app.pipeline.gbt_structurer import structure_parsed_page
from app.pipeline.preprocess import preprocess_single_image
from app.renderer.compiler import export_full_vector_pdf


def _render_realistic_gb_scan(out_path: Path) -> None:
    """Create a realistic 200-DPI Chinese GB/T standard page with gray watermark & tilt."""
    img = Image.new("RGB", (1654, 2339), (246, 246, 246))
    draw = ImageDraw.Draw(img)

    simhei = ImageFont.truetype(r"C:\Windows\Fonts\simhei.ttf", 40)
    simsun = ImageFont.truetype(r"C:\Windows\Fonts\simsun.ttc", 30)
    small = ImageFont.truetype(r"C:\Windows\Fonts\simsun.ttc", 24)

    # Diagonal light gray website watermark
    wm = Image.new("RGBA", img.size, (255, 255, 255, 0))
    wm_draw = ImageDraw.Draw(wm)
    wm_font = ImageFont.truetype(r"C:\Windows\Fonts\simhei.ttf", 72)
    wm_draw.text((300, 900), "标准分享网 仅供学习参考", fill=(195, 195, 195, 120), font=wm_font)
    wm = wm.rotate(32, expand=False)
    img = Image.alpha_composite(img.convert("RGBA"), wm).convert("RGB")
    draw = ImageDraw.Draw(img)

    # Running header
    draw.text((1120, 95), "GB/T 1.1—2020", fill=(20, 20, 20), font=small)
    draw.line([(160, 135), (1494, 135)], fill=(30, 30, 30), width=2)

    # Section title & paragraphs
    draw.text((160, 190), "1 范围", fill=(15, 15, 15), font=simhei)
    draw.text(
        (220, 265),
        "本文件确立了标准化文件的结构及其起草的总体原则和要求，规定了",
        fill=(15, 15, 15),
        font=simsun,
    )
    draw.text(
        (160, 315),
        "文件名称、目次、前言、正文条款以及表格和公式的规范编写规则。",
        fill=(15, 15, 15),
        font=simsun,
    )

    draw.text((160, 410), "2 技术要求", fill=(15, 15, 15), font=simhei)
    draw.text(
        (220, 485),
        "材料抗拉强度与断后伸长率应符合表 1 的规定，试验温度为 23 ℃。",
        fill=(15, 15, 15),
        font=simsun,
    )

    # Table caption & crisp table grid
    draw.text((640, 590), "表 1  主要力学性能指标", fill=(15, 15, 15), font=simhei)
    x_cols = [180, 660, 1080, 1460]
    y_rows = [650, 725, 800, 875]
    for y in y_rows:
        draw.line([(x_cols[0], y), (x_cols[-1], y)], fill=(15, 15, 15), width=3 if y in (y_rows[0], y_rows[-1]) else 2)
    for x in x_cols:
        draw.line([(x, y_rows[0]), (x, y_rows[-1])], fill=(15, 15, 15), width=2)

    rows_txt = [
        ["项目", "A 级指标", "B 级指标"],
        ["抗拉强度 / MPa", ">= 450", ">= 380"],
        ["断后伸长率 / %", ">= 18.0", ">= 15.0"],
    ]
    for r_i, row in enumerate(rows_txt):
        for c_i, cell in enumerate(row):
            draw.text((x_cols[c_i] + 30, y_rows[r_i] + 20), cell, fill=(15, 15, 15), font=simsun)

    # Footer page number
    draw.text((1440, 2190), "1", fill=(20, 20, 20), font=small)

    out_path.parent.mkdir(parents=True, exist_ok=True)
    img.save(str(out_path))


@pytest.mark.gpu
def test_mineru_real_gpu_rtx5070_end_to_end(tmp_path: Path):
    assert torch.cuda.is_available(), "CUDA GPU is required for GPU smoke test"

    proj_dir = tmp_path / "gpu_smoke_proj"
    pages_dir = proj_dir / "pages"
    work_dir = proj_dir / "work"
    pages_dir.mkdir(parents=True)

    raw_path = pages_dir / "page_0000_raw.png"
    clean_path = pages_dir / "page_0000_clean.png"
    _render_realistic_gb_scan(raw_path)

    raw_bgr = cv2.imread(str(raw_path))
    clean_bgr, _ = preprocess_single_image(
        raw_bgr,
        PreprocessOptions(deskew=True, crop_black_borders=True, remove_gray_watermark=True),
    )
    cv2.imwrite(str(clean_path), clean_bgr)

    adapter = MinerUAdapter(backend="high", parse_mode="ocr")
    parsed_pages = adapter.parse_pages([clean_path], work_dir=work_dir, page_indices=[0])
    assert len(parsed_pages) == 1
    rp = parsed_pages[0]
    assert len(rp.blocks) >= 2, f"Expected multiple blocks parsed by MinerU, got: {rp.blocks}"

    meta = StandardMeta(standard_code="GB/T 1.1—2020", title_cn="标准化工作导则")
    page_ir, meta = structure_parsed_page(
        raw_page=rp,
        source_pdf_page=0,
        split_side="full",
        raw_image_path=raw_path,
        clean_image_path=clean_path,
        project_dir=proj_dir,
        doc_meta=meta,
    )
    page_ir.anomalies = detect_page_anomalies(page_ir, meta)

    out_pdf = proj_dir / "output" / "gpu_smoke_vector.pdf"
    exp = export_full_vector_pdf([page_ir], meta, proj_dir, out_pdf)
    assert exp.page_lock_verified is True
    assert exp.actual_pages == 1

    with fitz.open(str(out_pdf)) as doc:
        txt = doc[0].get_text()
        assert "范围" in txt or "技术要求" in txt or "抗拉强度" in txt
