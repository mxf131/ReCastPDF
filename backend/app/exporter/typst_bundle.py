"""Self-contained Typst source bundle (.zip) exporter for expert manual typesetting."""

from __future__ import annotations

import zipfile
from pathlib import Path
from typing import Optional

from app.models.ir import PageIR, StandardMeta
from app.renderer.typst_generator import generate_full_document_source
from app.services.font_manager import FontSlotMapping


def export_typst_source_zip(
    pages: list[PageIR],
    meta: StandardMeta,
    project_dir: Path,
    output_zip_path: Path,
    slot_mapping: Optional[FontSlotMapping] = None,
) -> dict:
    """Bundle main.typ + figures/ + README.txt into an offline-compilable ZIP."""
    sorted_pages = sorted(pages, key=lambda p: p.page_index)
    typ_src = generate_full_document_source(
        pages=sorted_pages,
        meta=meta,
        project_dir=project_dir,
        slot_mapping=slot_mapping,
    )

    readme = (
        "ReCastPDF Typst Source Bundle\n"
        "=============================\n\n"
        "1. Install Typst CLI (https://typst.app) or use the bundled Python `typst` package.\n"
        "2. Compile from this directory:\n"
        "   typst compile --root . main.typ output.pdf\n"
        "3. Note: Formula rendering uses `@preview/mitex:0.2.7`.\n"
    )

    output_zip_path.parent.mkdir(parents=True, exist_ok=True)
    fig_count = 0
    with zipfile.ZipFile(output_zip_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("main.typ", typ_src.encode("utf-8"))
        zf.writestr("README.txt", readme.encode("utf-8"))
        fig_dir = project_dir / "figures"
        if fig_dir.exists():
            for fp in sorted(fig_dir.rglob("*")):
                if fp.is_file():
                    rel = fp.relative_to(project_dir).as_posix()
                    zf.write(fp, rel)
                    fig_count += 1

    return {
        "output_path": str(output_zip_path),
        "pages": len(sorted_pages),
        "figures": fig_count,
    }
