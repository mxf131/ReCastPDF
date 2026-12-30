"""Unit tests for Phase 1 figure cleaning and VTracer SVG vectorization."""

from pathlib import Path
import cv2
import numpy as np

from app.models.ir import BBox
from app.pipeline.figures import extract_figure_assets, is_black_white_line_art


def test_engineering_line_art_cleaned_and_vectorized(tmp_path: Path):
    proj_dir = tmp_path / "proj"
    fig_dir = proj_dir / "figures"
    proj_dir.mkdir(parents=True)

    # Create a clean synthetic engineering diagram (rectangle + dimension lines + labels)
    page = np.full((1000, 800, 3), 252, dtype=np.uint8)
    cv2.rectangle(page, (150, 200), (650, 500), (15, 15, 15), 3)
    cv2.circle(page, (400, 350), 75, (15, 15, 15), 2)
    cv2.line(page, (150, 350), (650, 350), (20, 20, 20), 1)
    cv2.putText(page, "D=150mm", (330, 540), cv2.FONT_HERSHEY_SIMPLEX, 0.9, (15, 15, 15), 2)

    bbox = BBox(x0=0.12, y0=0.15, x1=0.88, y1=0.60)
    assert is_black_white_line_art(page[150:600, 100:700])

    fig = extract_figure_assets(
        raw_page_bgr=page,
        clean_page_bgr=page,
        bbox=bbox,
        figures_dir=fig_dir,
        project_dir=proj_dir,
        fig_id="fig_001",
        caption="图 1 试样尺寸示意图",
        auto_vectorize=True,
    )

    assert fig.is_line_art is True
    assert fig.render_mode == "svg"
    assert fig.svg_path is not None
    svg_file = proj_dir / fig.svg_path
    assert svg_file.exists()
    svg_text = svg_file.read_text(encoding="utf-8")
    assert "<svg" in svg_text and "<path" in svg_text

    # Transparent PNG also exists and has 4 channels (BGRA)
    clean_png = cv2.imread(str(proj_dir / fig.image_path), cv2.IMREAD_UNCHANGED)
    assert clean_png is not None and clean_png.shape[2] == 4
    # Corner background pixel must be transparent (alpha == 0)
    assert clean_png[2, 2, 3] == 0
