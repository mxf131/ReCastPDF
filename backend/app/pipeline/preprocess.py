"""Scan preprocessing pipeline for Chinese National Standard PDFs.

Handles:
1. High-DPI PDF rasterization via PyMuPDF
2. A3 double-page spread detection and gutter auto-splitting into logical A4 pages
3. Projection-profile deskewing
4. Dark scanner border cropping
5. Gray diagonal watermark suppression (preserving black ink and thin table lines)
6. Optional red-channel stamp suppression (preserving overlapped black text)
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Literal

import cv2
import pymupdf as fitz
import numpy as np

from app.models.ir import PreprocessOptions


@dataclass
class PreprocessedPage:
    page_index: int
    source_pdf_page: int
    split_side: Literal["full", "left", "right"]
    skew_angle: float
    raw_bgr: np.ndarray
    clean_bgr: np.ndarray


def rasterize_pdf_page(doc: fitz.Document, page_idx: int, dpi: int = 300) -> np.ndarray:
    """Render a PDF page to an OpenCV BGR uint8 image at target DPI."""
    page = doc.load_page(page_idx)
    scale = dpi / 72.0
    pix = page.get_pixmap(matrix=fitz.Matrix(scale, scale), alpha=False)
    arr = np.frombuffer(pix.samples, dtype=np.uint8).reshape(pix.height, pix.width, pix.n)
    if pix.n == 3:
        return cv2.cvtColor(arr, cv2.COLOR_RGB2BGR)
    if pix.n == 1:
        return cv2.cvtColor(arr, cv2.COLOR_GRAY2BGR)
    return cv2.cvtColor(arr, cv2.COLOR_RGBA2BGR)


def detect_and_split_double_page(
    img_bgr: np.ndarray,
    enabled: bool = True,
    aspect_threshold: float = 1.25,
) -> list[tuple[Literal["full", "left", "right"], np.ndarray]]:
    """Detect landscape A3 two-page spreads and split cleanly along the center gutter."""
    h, w = img_bgr.shape[:2]
    if not enabled or h == 0 or (w / float(h)) < aspect_threshold:
        return [("full", img_bgr)]

    gray = cv2.cvtColor(img_bgr, cv2.COLOR_BGR2GRAY)
    # Downsample for robust column analysis
    target_w = min(w, 1200)
    scale = target_w / float(w)
    small = cv2.resize(gray, (target_w, max(1, int(h * scale))), interpolation=cv2.INTER_AREA)
    sh, sw = small.shape

    # Measure high-frequency text ink activity per column using vertical-local contrast
    # Both a clean white gutter and a smooth dark book-spine shadow have near-zero high-freq edges.
    blurred = cv2.GaussianBlur(small, (15, 15), 0)
    diff = cv2.absdiff(small, blurred)
    ink_mask = (diff > 18).astype(np.float32)

    # Ignore very top/bottom 6% margin noise
    y0, y1 = int(sh * 0.06), int(sh * 0.94)
    col_activity = ink_mask[y0:y1, :].mean(axis=0)
    col_activity = cv2.GaussianBlur(col_activity.reshape(1, -1), (11, 1), 0).ravel()

    left_bound = int(sw * 0.43)
    right_bound = int(sw * 0.57)
    band = col_activity[left_bound:right_bound]
    if band.size == 0:
        return [("full", img_bgr)]

    # Add gentle quadratic bias toward exact center (0.50 * sw)
    xs = np.arange(left_bound, right_bound, dtype=np.float32)
    center = sw * 0.5
    center_penalty = 0.015 * ((xs - center) / (sw * 0.07)) ** 2
    scores = band + center_penalty
    best_offset = int(np.argmin(scores))
    split_x_small = left_bound + best_offset
    split_x = int(round(split_x_small / scale))
    split_x = max(int(w * 0.42), min(int(w * 0.58), split_x))

    # Ensure it's not a single wide engineering diagram crossing the middle heavily
    gutter_ink = float(col_activity[split_x_small])
    if gutter_ink > 0.12:
        return [("full", img_bgr)]

    left_img = img_bgr[:, :split_x].copy()
    right_img = img_bgr[:, split_x:].copy()
    return [("left", left_img), ("right", right_img)]


def estimate_skew_angle(img_bgr: np.ndarray, max_angle: float = 10.0) -> float:
    """Estimate small skew angle in degrees via horizontal projection variance maximization."""
    gray = cv2.cvtColor(img_bgr, cv2.COLOR_BGR2GRAY)
    h, w = gray.shape
    target_w = min(w, 1000)
    scale = target_w / float(w)
    small = cv2.resize(gray, (target_w, max(1, int(h * scale))), interpolation=cv2.INTER_AREA)

    # Suppress light gray watermarks/background before binarizing text lines
    bg = cv2.morphologyEx(small, cv2.MORPH_CLOSE, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (21, 21)))
    norm = np.clip(small.astype(np.float32) * 255.0 / np.maximum(bg.astype(np.float32), 1.0), 0, 255).astype(np.uint8)
    _, binary = cv2.threshold(norm, 0, 255, cv2.THRESH_BINARY_INV + cv2.THRESH_OTSU)

    # Crop outer 6% to avoid scanner borders skewing the projection
    sh, sw = binary.shape
    roi = binary[int(sh * 0.06) : int(sh * 0.94), int(sw * 0.06) : int(sw * 0.94)]
    if roi.size == 0 or float(roi.mean()) < 0.5:
        return 0.0

    rh, rw = roi.shape
    center = (rw * 0.5, rh * 0.5)

    def _score(angle: float) -> float:
        m = cv2.getRotationMatrix2D(center, angle, 1.0)
        rot = cv2.warpAffine(roi, m, (rw, rh), flags=cv2.INTER_NEAREST, borderValue=0)
        proj = rot.sum(axis=1, dtype=np.float64)
        return float(np.var(proj))

    # Coarse search: step 1.0 deg
    coarse_angles = np.arange(-max_angle, max_angle + 0.01, 1.0)
    best_coarse = max(coarse_angles, key=_score)

    # Fine search: +/- 1.0 deg step 0.15 deg
    fine_angles = np.arange(best_coarse - 1.0, best_coarse + 1.01, 0.15)
    best_angle = float(max(fine_angles, key=_score))
    return best_angle


def deskew_image(img_bgr: np.ndarray, max_angle: float = 10.0) -> tuple[np.ndarray, float]:
    """Rotate image to remove small scan tilt while keeping white background."""
    angle = estimate_skew_angle(img_bgr, max_angle=max_angle)
    if abs(angle) < 0.25:
        return img_bgr, 0.0
    h, w = img_bgr.shape[:2]
    m = cv2.getRotationMatrix2D((w * 0.5, h * 0.5), angle, 1.0)
    rotated = cv2.warpAffine(
        img_bgr,
        m,
        (w, h),
        flags=cv2.INTER_CUBIC,
        borderMode=cv2.BORDER_CONSTANT,
        borderValue=(255, 255, 255),
    )
    return rotated, angle


def crop_black_borders(img_bgr: np.ndarray, max_border_ratio: float = 0.08) -> np.ndarray:
    """Remove contiguous dark scanner margins along the outer edges and restore clean white padding."""
    gray = cv2.cvtColor(img_bgr, cv2.COLOR_BGR2GRAY)
    h, w = gray.shape
    max_y = int(h * max_border_ratio)
    max_x = int(w * max_border_ratio)

    # A strip is considered dark border if its median intensity is dark (< 110)
    # or > 55% of its pixels are dark (< 100)
    def _is_dark_strip(strip: np.ndarray) -> bool:
        return bool(np.median(strip) < 110 or (strip < 100).mean() > 0.55)

    top = 0
    while top < max_y and _is_dark_strip(gray[top, :]):
        top += 1

    bottom = h
    while (h - bottom) < max_y and bottom > top + 100 and _is_dark_strip(gray[bottom - 1, :]):
        bottom -= 1

    left = 0
    while left < max_x and _is_dark_strip(gray[:, left]):
        left += 1

    right = w
    while (w - right) < max_x and right > left + 100 and _is_dark_strip(gray[:, right - 1]):
        right -= 1

    if top == 0 and bottom == h and left == 0 and right == w:
        return img_bgr

    cropped = img_bgr[top:bottom, left:right]
    # Restore identical page canvas size with crisp white margins
    out = np.full_like(img_bgr, 255)
    ch, cw = cropped.shape[:2]
    y_off = (h - ch) // 2
    x_off = (w - cw) // 2
    out[y_off : y_off + ch, x_off : x_off + cw] = cropped
    return out


def remove_red_stamp(img_bgr: np.ndarray) -> np.ndarray:
    """Suppress red/orange-red publisher seals & stamps while strictly preserving overlapped black ink.

    Uses the optical Red-channel property: red/orange ink reflects red light (high R channel)
    while black text absorbs all channels (low R, G, B).
    """
    b, g, r = cv2.split(img_bgr)
    hsv = cv2.cvtColor(img_bgr, cv2.COLOR_BGR2HSV)
    h_ch, s_ch, v_ch = cv2.split(hsv)

    # Catch both pure crimson seals and orange-red guilloche publisher watermarks (H in [0..22] or [155..180])
    red_hue = (h_ch <= 22) | (h_ch >= 155)
    r_i16 = r.astype(np.int16)
    g_i16 = g.astype(np.int16)
    b_i16 = b.astype(np.int16)
    red_dominance = ((r_i16 - np.minimum(g_i16, b_i16)) > 26) & ((r_i16 - g_i16) > 16)
    red_mask = red_hue & (s_ch > 35) & (v_ch > 55) & red_dominance

    if not np.any(red_mask):
        return img_bgr

    # Dilate slightly to catch anti-aliased pinkish/salmon edges around seal rings
    kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (3, 3))
    red_mask_u8 = cv2.dilate(red_mask.astype(np.uint8) * 255, kernel, iterations=1) > 0

    out = img_bgr.copy()
    # Replace red-stamp pixels using Red channel luminance lifted smoothly to paper white
    # Pure red ink has R ~ 200-255 -> becomes white (255); black text under red seal has R < 110 -> stays crisp black!
    r_f = r.astype(np.float32)
    r_clean = np.where(r_f >= 165.0, 255.0, np.clip(r_f * 1.12, 0.0, 255.0)).astype(np.uint8)

    keep_black = (r < 90) & (g < 85) & (b < 85)
    apply_mask = red_mask_u8 & (~keep_black)
    out[apply_mask, 0] = r_clean[apply_mask]
    out[apply_mask, 1] = r_clean[apply_mask]
    out[apply_mask, 2] = r_clean[apply_mask]
    return out


def remove_gray_watermark(img_bgr: np.ndarray) -> np.ndarray:
    """Suppress uneven gray scan background and diagonal gray website watermarks.

    Safety rules:
    1. If the page already has a clean white background without gray watermark pixels, return untouched
       (prevents degrading crisp thin dashes '——' or hollowing out thick black logos like 'YY'/'GB').
    2. Dark ink pixels (gray < 105) are strictly protected from morphological background division.
    """
    hsv = cv2.cvtColor(img_bgr, cv2.COLOR_BGR2HSV)
    color_mask = (hsv[:, :, 1] > 48) & (hsv[:, :, 2] > 50)

    gray = cv2.cvtColor(img_bgr, cv2.COLOR_BGR2GRAY)
    # Fast clean-page check: if 90% of page is pure white >= 247 AND gray watermark band [165..232] is tiny (<1.2%)
    p90 = float(np.percentile(gray, 90))
    wm_band_ratio = float(((gray >= 165) & (gray <= 232) & (~color_mask)).mean())
    if p90 >= 247.0 and wm_band_ratio < 0.012:
        return img_bgr

    # Estimate smooth paper illumination via large downsampled closing (avoids hollowing out thick black logos!)
    h, w = gray.shape[:2]
    ds = cv2.resize(gray, (max(32, w // 4), max(32, h // 4)), interpolation=cv2.INTER_AREA)
    # Use a large kernel in downsampled space (~180px effective radius) so thick black emblems stay dark
    k_ds = max(31, (min(ds.shape[:2]) // 10) | 1)
    k_ds = min(k_ds, 91)
    bg_ds = cv2.morphologyEx(ds, cv2.MORPH_CLOSE, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (k_ds, k_ds)))
    bg = cv2.resize(bg_ds, (w, h), interpolation=cv2.INTER_LINEAR)
    bg = np.maximum(bg, 180)  # Never treat a solid dark block/emblem as "paper background"!

    norm = np.clip(gray.astype(np.float32) * 255.0 / bg.astype(np.float32), 0, 255)

    # Lift light gray diagonal watermarks (>= 180) to pure white while protecting dark ink (<= 130) verbatim
    cleaned = np.empty_like(norm)
    dark = norm <= 130.0
    mid = (norm > 130.0) & (norm < 180.0)
    light = norm >= 180.0

    cleaned[dark] = norm[dark]
    cleaned[mid] = 130.0 + (norm[mid] - 130.0) * (125.0 / 50.0)
    cleaned[light] = 255.0

    # Protect thin printed horizontal strokes (em-dashes '——', underlines, fraction bars) whose anti-aliased gray is 110..190
    v_bg = cv2.morphologyEx(gray, cv2.MORPH_CLOSE, cv2.getStructuringElement(cv2.MORPH_RECT, (1, 9)))
    v_contrast = v_bg.astype(np.int16) - gray.astype(np.int16)
    thin_h_cand = ((v_contrast >= 32) & (gray < 195)).astype(np.uint8) * 255
    thin_h_mask = cv2.morphologyEx(thin_h_cand, cv2.MORPH_OPEN, cv2.getStructuringElement(cv2.MORPH_RECT, (10, 1))) > 0

    # Strictly preserve original crisp dark strokes (< 100) and thin horizontal dashes so '——' never washes out
    cleaned = np.where(gray < 100, gray.astype(np.float32), cleaned)
    cleaned = np.where(thin_h_mask, np.minimum(cleaned, gray.astype(np.float32) * 0.88), cleaned)

    cleaned_u8 = np.clip(cleaned, 0, 255).astype(np.uint8)
    out = cv2.cvtColor(cleaned_u8, cv2.COLOR_GRAY2BGR)

    if np.any(color_mask):
        out[color_mask] = img_bgr[color_mask]
    return out


def rotate_image_90(img_bgr: np.ndarray, degrees: int) -> np.ndarray:
    """Rotate image cleanly by 0/90/180/270 degrees clockwise."""
    deg = degrees % 360
    if deg == 90:
        return cv2.rotate(img_bgr, cv2.ROTATE_90_CLOCKWISE)
    if deg == 180:
        return cv2.rotate(img_bgr, cv2.ROTATE_180)
    if deg == 270:
        return cv2.rotate(img_bgr, cv2.ROTATE_90_COUNTERCLOCKWISE)
    return img_bgr


def _order_quad_points(pts: np.ndarray) -> np.ndarray:
    rect = np.zeros((4, 2), dtype=np.float32)
    s = pts.sum(axis=1)
    rect[0] = pts[np.argmin(s)]
    rect[2] = pts[np.argmax(s)]
    diff = np.diff(pts, axis=1)
    rect[1] = pts[np.argmin(diff)]
    rect[3] = pts[np.argmax(diff)]
    return rect


def perspective_rectify(img_bgr: np.ndarray) -> np.ndarray:
    """Auto-detect a tilted 4-corner photographed document sheet and flatten via perspective warp."""
    h, w = img_bgr.shape[:2]
    if h < 120 or w < 120:
        return img_bgr

    scale = min(1.0, 900.0 / float(max(h, w)))
    small = cv2.resize(img_bgr, (max(1, int(w * scale)), max(1, int(h * scale))), interpolation=cv2.INTER_AREA)
    gray = cv2.cvtColor(small, cv2.COLOR_BGR2GRAY)
    blur = cv2.GaussianBlur(gray, (5, 5), 0)
    edges = cv2.Canny(blur, 50, 150)
    edges = cv2.dilate(edges, cv2.getStructuringElement(cv2.MORPH_RECT, (5, 5)), iterations=1)

    contours, _ = cv2.findContours(edges, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    sh, sw = small.shape[:2]
    frame_area = float(sh * sw)
    best_quad = None
    best_area = 0.0

    for cnt in sorted(contours, key=cv2.contourArea, reverse=True)[:8]:
        area = cv2.contourArea(cnt)
        if area < frame_area * 0.35 or area > frame_area * 0.94:
            continue
        peri = cv2.arcLength(cnt, True)
        approx = cv2.approxPolyDP(cnt, 0.025 * peri, True)
        if len(approx) == 4 and cv2.isContourConvex(approx):
            best_quad = approx.reshape(4, 2).astype(np.float32) / scale
            best_area = area
            break

    if best_quad is None or best_area <= 0.0:
        return img_bgr

    rect = _order_quad_points(best_quad)
    tl, tr, br, bl = rect
    # Skip if already nearly axis-aligned full frame
    top_w = float(np.linalg.norm(tr - tl))
    bot_w = float(np.linalg.norm(br - bl))
    left_h = float(np.linalg.norm(bl - tl))
    right_h = float(np.linalg.norm(br - tr))
    dst_w = max(100, int(round(max(top_w, bot_w))))
    dst_h = max(100, int(round(max(left_h, right_h))))
    if dst_w < w * 0.45 or dst_h < h * 0.45:
        return img_bgr

    dst = np.array([[0, 0], [dst_w - 1, 0], [dst_w - 1, dst_h - 1], [0, dst_h - 1]], dtype=np.float32)
    mat = cv2.getPerspectiveTransform(rect, dst)
    return cv2.warpPerspective(img_bgr, mat, (dst_w, dst_h), flags=cv2.INTER_CUBIC, borderValue=(255, 255, 255))


def remove_page_shadow(img_bgr: np.ndarray) -> np.ndarray:
    """Normalize uneven smartphone/book-fold lighting shadows while preserving dark ink & color."""
    lab = cv2.cvtColor(img_bgr, cv2.COLOR_BGR2LAB)
    l_ch, a_ch, b_ch = cv2.split(lab)
    h, w = l_ch.shape[:2]
    ds = cv2.resize(l_ch, (max(32, w // 6), max(32, h // 6)), interpolation=cv2.INTER_AREA)
    k = max(15, (min(ds.shape[:2]) // 8) | 1)
    bg_ds = cv2.morphologyEx(ds, cv2.MORPH_CLOSE, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (k, k)))
    bg_ds = cv2.GaussianBlur(bg_ds, (0, 0), 5.0)
    bg = cv2.resize(bg_ds, (w, h), interpolation=cv2.INTER_LINEAR)
    bg = np.maximum(bg.astype(np.float32), 110.0)
    norm_l = np.clip(l_ch.astype(np.float32) * 255.0 / bg, 0, 255).astype(np.uint8)
    # Protect crisp dark text strokes
    norm_l = np.where(l_ch < 85, l_ch, norm_l)
    merged = cv2.merge([norm_l, a_ch, b_ch])
    return cv2.cvtColor(merged, cv2.COLOR_LAB2BGR)


def preprocess_single_image(
    img_bgr: np.ndarray,
    options: PreprocessOptions,
) -> tuple[np.ndarray, float]:
    """Run optional photo rectify/shadow clean, border crop, deskew, red-stamp & gray-watermark removal."""
    work = img_bgr.copy()
    skew_angle = 0.0

    if options.photo_enhance:
        work = perspective_rectify(work)
        work = remove_page_shadow(work)

    if options.crop_black_borders:
        work = crop_black_borders(work)

    if options.deskew:
        work, skew_angle = deskew_image(work)

    if options.remove_red_stamp:
        work = remove_red_stamp(work)

    if options.remove_gray_watermark:
        work = remove_gray_watermark(work)

    return work, skew_angle


def preprocess_pdf_to_pages(
    pdf_path: Path,
    options: PreprocessOptions,
    progress_cb=None,
) -> list[PreprocessedPage]:
    """Rasterize and preprocess an entire PDF into 1:1 logical single pages."""
    results: list[PreprocessedPage] = []
    logical_idx = 0

    with fitz.open(pdf_path) as doc:
        total_src = len(doc)
        for src_idx in range(total_src):
            raw_full = rasterize_pdf_page(doc, src_idx, dpi=options.dpi)
            halves = detect_and_split_double_page(raw_full, enabled=options.auto_split_double_page)
            for side, raw_half in halves:
                clean_half, skew = preprocess_single_image(raw_half, options)
                results.append(
                    PreprocessedPage(
                        page_index=logical_idx,
                        source_pdf_page=src_idx,
                        split_side=side,
                        skew_angle=skew,
                        raw_bgr=raw_half,
                        clean_bgr=clean_half,
                    )
                )
                logical_idx += 1
            if progress_cb:
                progress_cb(src_idx + 1, total_src)

    return results
