"""Unit tests for Phase 1 scan preprocessing (double-page split, deskew, watermark, red stamp)."""

from pathlib import Path
import cv2
import pymupdf as fitz
import numpy as np

from app.models.ir import PreprocessOptions
from app.pipeline.preprocess import (
    crop_black_borders,
    deskew_image,
    detect_and_split_double_page,
    estimate_skew_angle,
    preprocess_pdf_to_pages,
    remove_gray_watermark,
    remove_red_stamp,
)


def _make_synthetic_text_page(w: int = 800, h: int = 1100) -> np.ndarray:
    img = np.full((h, w, 3), 255, dtype=np.uint8)
    for y in range(120, h - 120, 42):
        cv2.line(img, (90, y), (w - 90, y), (15, 15, 15), 4)
        cv2.putText(img, "GB/T 1.1-2020 STANDARD CLAUSE", (95, y - 6), cv2.FONT_HERSHEY_SIMPLEX, 0.7, (10, 10, 10), 2)
    return img


def test_double_page_spread_auto_split():
    left_page = _make_synthetic_text_page(700, 1000)
    right_page = _make_synthetic_text_page(700, 1000)
    # Add a subtle dark book-spine crease in the middle
    spread = np.hstack([left_page, right_page])
    spread[:, 692:708] = (175, 175, 175)

    halves = detect_and_split_double_page(spread, enabled=True)
    assert len(halves) == 2
    assert halves[0][0] == "left"
    assert halves[1][0] == "right"
    assert abs(halves[0][1].shape[1] - 700) < 40
    assert abs(halves[1][1].shape[1] - 700) < 40

    # When disabled, returns full
    single = detect_and_split_double_page(spread, enabled=False)
    assert len(single) == 1
    assert single[0][0] == "full"


def test_deskew_corrects_tilt():
    base = _make_synthetic_text_page(800, 1100)
    h, w = base.shape[:2]
    m = cv2.getRotationMatrix2D((w / 2, h / 2), 3.5, 1.0)
    tilted = cv2.warpAffine(base, m, (w, h), borderValue=(255, 255, 255))

    fixed, angle = deskew_image(tilted)
    residual = estimate_skew_angle(fixed)
    assert abs(angle) > 2.5
    assert abs(residual) < 0.7


def test_crop_black_borders():
    img = _make_synthetic_text_page(600, 800)
    img[:25, :] = 15
    img[-20:, :] = 20
    img[:, :20] = 10
    cleaned = crop_black_borders(img)
    assert cleaned[5, 300].mean() > 240
    assert cleaned[-5, 300].mean() > 240
    assert cleaned[400, 5].mean() > 240


def test_remove_gray_watermark_preserves_black_text():
    img = np.full((600, 600, 3), 248, dtype=np.uint8)
    # Gray diagonal watermark (~200 intensity)
    cv2.putText(img, "WATERMARK", (60, 320), cv2.FONT_HERSHEY_SIMPLEX, 2.5, (205, 205, 205), 8)
    # Crisp black text (~15 intensity)
    cv2.putText(img, "GB/T 1234", (100, 150), cv2.FONT_HERSHEY_SIMPLEX, 1.2, (15, 15, 15), 3)

    cleaned = remove_gray_watermark(img)
    # Watermark region should be lifted to pure white
    wm_patch = cleaned[260:330, 80:450]
    assert wm_patch.mean() > 250.0
    # Black text region must remain dark
    text_patch = cleaned[110:160, 95:320]
    assert text_patch.min() < 40


def test_remove_red_stamp_preserves_overlapped_black_text():
    img = np.full((400, 400, 3), 255, dtype=np.uint8)
    # Red seal (BGR: low B, low G, high R)
    cv2.circle(img, (200, 200), 80, (30, 35, 220), 10)
    # Overlapped black text across the circle
    cv2.line(img, (100, 200), (300, 200), (15, 15, 15), 5)

    cleaned = remove_red_stamp(img)
    # Pure red ring pixel (top of circle at x=200, y=120) should be lifted near white
    top_ring = cleaned[120, 200]
    assert top_ring.mean() > 220
    # Black horizontal line must remain dark
    assert cleaned[200, 200].mean() < 50


def test_preprocess_pdf_end_to_end(tmp_path: Path):
    pdf_path = tmp_path / "sample.pdf"
    doc = fitz.open()
    # Page 1: normal portrait A4
    p1 = doc.new_page(width=595, height=842)
    p1.insert_text((72, 100), "GB/T 1.1-2020", fontsize=16)
    # Page 2: landscape A3 double spread with content on both halves
    p2 = doc.new_page(width=1190, height=842)
    for y in range(100, 750, 40):
        p2.insert_text((70, y), "Left page standard text line", fontsize=12)
        p2.insert_text((660, y), "Right page standard text line", fontsize=12)
    doc.save(pdf_path)
    doc.close()

    pages = preprocess_pdf_to_pages(pdf_path, PreprocessOptions(dpi=150, auto_split_double_page=True))
    assert len(pages) == 3
    assert [p.split_side for p in pages] == ["full", "left", "right"]
    assert [p.page_index for p in pages] == [0, 1, 2]
