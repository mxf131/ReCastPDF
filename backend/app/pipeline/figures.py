"""Figure extraction, transparent-background cleaning, and optional VTracer SVG vectorization.

Never modifies or AI-redraws embedded dimension labels or annotations.
"""

from __future__ import annotations

from pathlib import Path
import cv2
import numpy as np
import vtracer

from app.models.ir import BBox, FigureData


def crop_normalized_bbox(img_bgr: np.ndarray, bbox: BBox, pad_px: int = 4) -> np.ndarray:
    """Crop a normalized [0, 1] bounding box from a BGR image with small safety padding."""
    h, w = img_bgr.shape[:2]
    x0 = max(0, int(round(bbox.x0 * w)) - pad_px)
    y0 = max(0, int(round(bbox.y0 * h)) - pad_px)
    x1 = min(w, int(round(bbox.x1 * w)) + pad_px)
    y1 = min(h, int(round(bbox.y1 * h)) + pad_px)
    if x1 <= x0 + 2 or y1 <= y0 + 2:
        return img_bgr[0 : min(h, 10), 0 : min(w, 10)].copy()
    return img_bgr[y0:y1, x0:x1].copy()


def is_black_white_line_art(crop_bgr: np.ndarray) -> bool:
    """Heuristic check for monochrome engineering line art / schematics / curves."""
    if crop_bgr.size == 0:
        return False
    hsv = cv2.cvtColor(crop_bgr, cv2.COLOR_BGR2HSV)
    colorful_ratio = float(((hsv[:, :, 1] > 45) & (hsv[:, :, 2] > 45)).mean())
    if colorful_ratio > 0.025:
        return False

    gray = cv2.cvtColor(crop_bgr, cv2.COLOR_BGR2GRAY)
    ink_ratio = float((gray < 175).mean())
    # Pure line drawings typically have 0.5%..42% dark ink pixels (unlike dense grayscale photos)
    if not (0.004 <= ink_ratio <= 0.42):
        return False

    # Photos have lots of mid-tone gray pixels; line art is bimodal (white paper + dark strokes)
    mid_gray_ratio = float(((gray >= 95) & (gray <= 195)).mean())
    return mid_gray_ratio < 0.22


def clean_figure_to_transparent_png(crop_bgr: np.ndarray) -> np.ndarray:
    """Enhance figure clarity (de-gray + gentle USM) and convert clean white background to alpha=0."""
    # Gentle unsharp mask to crisp up scanned diagram lines & small dimension digits
    blurred = cv2.GaussianBlur(crop_bgr, (0, 0), 1.0)
    sharpened = cv2.addWeighted(crop_bgr, 1.35, blurred, -0.35, 0)

    hsv = cv2.cvtColor(sharpened, cv2.COLOR_BGR2HSV)
    gray = cv2.cvtColor(sharpened, cv2.COLOR_BGR2GRAY)

    # Near-white low-saturation background becomes fully transparent
    bg_mask = (gray > 236) & (hsv[:, :, 1] < 22)
    alpha = np.where(bg_mask, 0, 255).astype(np.uint8)
    # Feather single-pixel border for smooth anti-aliased blending on PDF
    alpha = cv2.GaussianBlur(alpha, (3, 3), 0.5)
    alpha = np.where(bg_mask, 0, np.maximum(alpha, 200)).astype(np.uint8)

    bgra = cv2.cvtColor(sharpened, cv2.COLOR_BGR2BGRA)
    bgra[:, :, 3] = alpha
    return bgra


def vectorize_line_art_to_svg(clean_bgr: np.ndarray, svg_out_path: Path) -> bool:
    """Vectorize monochrome engineering line art to clean binary SVG via VTracer."""
    gray = cv2.cvtColor(clean_bgr, cv2.COLOR_BGR2GRAY)
    # High-contrast clean binary image (black ink on white background)
    _, binary = cv2.threshold(gray, 185, 255, cv2.THRESH_BINARY)
    # Remove isolated 1-pixel scan dust while keeping fine lines intact
    tmp_png = svg_out_path.with_suffix(".bin.png")
    cv2.imwrite(str(tmp_png), binary)
    try:
        cfg = vtracer.Config(
            clustering="bw",
            mode="spline",
            filter_speckle=1,
            corner_threshold=55,
            length_threshold=3.5,
            splice_threshold=45,
            path_precision=3,
        )
        vtracer.convert_file(str(tmp_png), str(svg_out_path), config=cfg)
        return svg_out_path.exists() and svg_out_path.stat().st_size > 50
    finally:
        tmp_png.unlink(missing_ok=True)


def extract_figure_assets(
    raw_page_bgr: np.ndarray,
    clean_page_bgr: np.ndarray,
    bbox: BBox,
    figures_dir: Path,
    project_dir: Path,
    fig_id: str,
    caption: str = "",
    auto_vectorize: bool = True,
) -> FigureData:
    """Crop, clean, optionally SVG-vectorize a figure region, and return FigureData."""
    figures_dir.mkdir(parents=True, exist_ok=True)

    raw_crop = crop_normalized_bbox(raw_page_bgr, bbox)
    clean_crop = crop_normalized_bbox(clean_page_bgr, bbox)

    raw_path = figures_dir / f"{fig_id}_raw.png"
    clean_path = figures_dir / f"{fig_id}_clean.png"
    svg_path = figures_dir / f"{fig_id}.svg"

    cv2.imwrite(str(raw_path), raw_crop)
    clean_bgra = clean_figure_to_transparent_png(clean_crop)
    cv2.imwrite(str(clean_path), clean_bgra)

    line_art = is_black_white_line_art(clean_crop)
    svg_rel: str | None = None
    render_mode: str = "clean_png"

    if auto_vectorize and line_art:
        if vectorize_line_art_to_svg(clean_crop, svg_path):
            svg_rel = svg_path.resolve().relative_to(project_dir.resolve()).as_posix()
            render_mode = "svg"

    return FigureData(
        image_path=clean_path.resolve().relative_to(project_dir.resolve()).as_posix(),
        raw_image_path=raw_path.resolve().relative_to(project_dir.resolve()).as_posix(),
        svg_path=svg_rel,
        render_mode=render_mode,  # type: ignore[arg-type]
        caption=caption,
        width_ratio=min(0.95, max(0.35, round(bbox.width * 1.05, 2))),
        is_line_art=line_art,
    )
